"""Turning an incoming resume file into a candidate on a job's board.

Used by both entry points: a recruiter uploading on the board, and the email intake webhook.

Two modes, chosen by configuration:
  * Inline (no REDIS_URL): text extraction, parsing and scoring run in a worker thread during the
    request, and the request returns the finished candidate. Simple; fine for one small team.
  * Queued (REDIS_URL set): the request only validates the file, stores it and creates a
    "pending" card, then hands the slow work (OCR, LLM, embeddings) to a background worker through
    an RQ queue and returns at once. The worker fills the card in and the board updates live.
"""

import logging
import re
import uuid
from collections.abc import Callable
from pathlib import Path

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import events
from .config import settings
from .models import Candidate, Job, StageEvent, User
from .parsing import ExtractionError, ParsedResume, extract_text, file_kind, parse_resume, score_match
from .parsing.semantic import semantic_match
from .schemas import CandidateOut

log = logging.getLogger(__name__)

QUEUE_NAME = "parsing"
EMAIL_INTAKE = "Email intake"


class IngestError(Exception):
    """A resume that can't be accepted, with the HTTP status that explains why."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def candidate_event(kind: str, cand: Candidate, by: str) -> dict:
    return {"type": kind, "candidate": CandidateOut.model_validate(cand).model_dump(mode="json"), "by": by}


def phone_key(phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else None  # ignore country code / formatting


def find_duplicate(
    db: Session, job_id: int, email: str | None, phone: str | None, text: str, exclude_id: int | None = None
) -> tuple[Candidate, str] | None:
    """The same person often arrives twice (re-sent resume, two sources, dragged in twice)."""
    email = (email or "").strip().lower()
    phone = phone_key(phone)
    for other in db.scalars(select(Candidate).where(Candidate.job_id == job_id)):
        if other.id == exclude_id:
            continue
        if email and (other.email or "").strip().lower() == email:
            return other, "same email"
        if phone and phone_key(other.phone) == phone:
            return other, "same phone number"
        if text and other.resume_text == text:
            return other, "identical resume"
    return None


def duplicate_message(other: Candidate, why: str) -> str:
    return f"{other.name} is already on this board ({why}). Open their card to update it instead."


def store_file(data: bytes, filename: str) -> str:
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{Path(filename or '').suffix.lower()}"
    (upload_dir / stored_name).write_bytes(data)
    return stored_name


def delete_file(stored_name: str | None) -> None:
    if stored_name:
        (Path(settings.upload_dir) / stored_name).unlink(missing_ok=True)


def apply_parse(cand: Candidate, job: Job, parsed: ParsedResume, text: str) -> None:
    """Fill a candidate from a parsed resume, with both scores. Slow when Gemini is configured
    (embeddings call), so callers run it off the event loop."""
    cand.name = parsed.name
    cand.email = parsed.email
    cand.phone = parsed.phone
    cand.skills = parsed.skills
    cand.years_experience = parsed.years_experience
    cand.cgpa = parsed.cgpa
    cand.graduation_year = parsed.graduation_year
    cand.parsed_by = parsed.parsed_by
    cand.resume_text = text
    cand.match_score = score_match(parsed.skills, job.required_skills)
    cand.semantic_score, cand.semantic_matches = semantic_match(text, parsed.skills, job.required_skills)
    cand.parse_status = "done"
    cand.parse_error = None


def check_acceptable(job: Job, data: bytes, filename: str, content_type: str) -> None:
    if job.status != "open":
        raise IngestError(400, "This job is closed")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise IngestError(413, f"File is larger than {settings.max_upload_mb} MB")
    try:
        file_kind(content_type, filename)
    except ExtractionError as exc:
        raise IngestError(422, str(exc))


async def ingest(
    db: Session,
    job: Job,
    data: bytes,
    filename: str,
    content_type: str,
    actor: User | None,
    source: str = "upload",
    parse_fn: Callable[[str], ParsedResume] = parse_resume,
) -> tuple[Candidate, bool]:
    """Create a candidate from a resume file. Returns (candidate, queued).
    Raises IngestError for files that can't be accepted."""
    check_acceptable(job, data, filename, content_type)
    by = actor.name if actor else EMAIL_INTAKE
    actor_id = actor.id if actor else None

    if settings.redis_url:
        return await _ingest_queued(db, job, data, filename, actor_id, by, source), True

    # OCR, the LLM call and embeddings are slow, blocking work (up to ~30 s). Run them in a worker
    # thread: done inline they froze the whole server, so every live board stopped updating.
    try:
        text = await run_in_threadpool(extract_text, data, content_type, filename)
    except ExtractionError as exc:
        raise IngestError(422, str(exc))
    parsed = await run_in_threadpool(parse_fn, text)

    duplicate = find_duplicate(db, job.id, parsed.email, parsed.phone, text)
    if duplicate:
        raise IngestError(409, duplicate_message(*duplicate))

    cand = Candidate(job_id=job.id, source=source, resume_file=store_file(data, filename))
    await run_in_threadpool(apply_parse, cand, job, parsed, text)
    db.add(cand)
    db.flush()
    db.add(StageEvent(candidate_id=cand.id, from_stage=None, to_stage="applied", changed_by=actor_id))
    db.commit()
    db.refresh(cand)
    await events.publish(job.id, candidate_event("candidate_added", cand, by))
    return cand, False


async def _ingest_queued(
    db: Session, job: Job, data: bytes, filename: str, actor_id: int | None, by: str, source: str
) -> Candidate:
    placeholder = (Path(filename or "").stem or "New resume")[:120]
    cand = Candidate(
        job_id=job.id,
        name=placeholder,
        source=source,
        parse_status="pending",
        parsed_by="pending",
        resume_file=store_file(data, filename),
        resume_text="",
    )
    db.add(cand)
    db.flush()
    db.add(StageEvent(candidate_id=cand.id, from_stage=None, to_stage="applied", changed_by=actor_id))
    db.commit()
    db.refresh(cand)
    await events.publish(job.id, candidate_event("candidate_added", cand, by))

    try:
        enqueue_parsing(cand.id)
    except Exception as exc:  # Redis down: say so on the card instead of leaving it "parsing" forever
        log.error("Could not queue candidate %s for parsing: %s", cand.id, exc)
        cand.parse_status = "failed"
        cand.parse_error = "The parsing queue is unavailable. Delete this card and upload the file again."
        db.commit()
        db.refresh(cand)
        await events.publish(job.id, candidate_event("candidate_updated", cand, by))
    return cand


def enqueue_parsing(candidate_id: int) -> None:
    from redis import Redis
    from rq import Queue, Retry

    queue = Queue(QUEUE_NAME, connection=Redis.from_url(settings.redis_url))
    # Retries cover a crashed worker; the task itself is idempotent (it skips finished candidates).
    queue.enqueue("app.tasks.process_candidate", candidate_id, job_timeout=180, retry=Retry(max=2, interval=10))
