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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import events
from .config import settings
from .downloads import DownloadError, download_resume
from .models import Candidate, Job, StageEvent, User
from .parsing import ExtractionError, ParsedResume, canonical_skills, extract_text, file_kind, parse_resume, score_match
from .parsing.injection import find_instructions
from .parsing.semantic import semantic_match
from .schemas import CandidateOut

log = logging.getLogger(__name__)

QUEUE_NAME = "parsing"
EMAIL_INTAKE = "Email intake"
APPLY_PAGE = "Apply page"
# Sources where the candidate (or the sheet) typed their own name, email and phone. Those typed
# values are kept; the resume only fills the gaps.
TYPED_SOURCES = ("portal", "import")


@dataclass
class Applicant:
    """Details typed on the apply page or read from an import sheet, as opposed to parsed."""

    name: str | None = None
    email: str | None = None
    phone: str | None = None
    cgpa: float | None = None
    graduation_year: int | None = None
    must_haves: list[str] | None = None
    skills: list[str] | None = None
    consent_at: datetime | None = None
    status_token: str | None = None


class IngestError(Exception):
    """A resume that can't be accepted, with the HTTP status that explains why."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def candidate_event(kind: str, cand: Candidate, by: str) -> dict:
    return {"type": kind, "candidate": CandidateOut.model_validate(cand).model_dump(mode="json"), "by": by}


def normalize_email(email: str | None) -> str | None:
    email = (email or "").strip().lower()
    return email or None


def phone_key(phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else None  # ignore country code / formatting


def find_duplicate(
    db: Session, job_id: int, email: str | None, phone: str | None, text: str, exclude_id: int | None = None
) -> tuple[Candidate, str] | None:
    """The same person often arrives twice (re-sent resume, two sources, dragged in twice)."""
    email = normalize_email(email) or ""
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
    typed = cand.source in TYPED_SOURCES
    if not (typed and cand.name and cand.name != "Unknown"):
        cand.name = parsed.name
    if not (typed and cand.email):
        cand.email = normalize_email(parsed.email)
    if not (typed and cand.phone):
        cand.phone = parsed.phone
    cand.skills = parsed.skills
    cand.years_experience = parsed.years_experience
    cand.cgpa = parsed.cgpa
    cand.graduation_year = parsed.graduation_year
    cand.parsed_by = parsed.parsed_by
    cand.resume_text = text
    cand.match_score = score_match(parsed.skills, job.required_skills)
    cand.semantic_score, cand.semantic_matches = semantic_match(text, parsed.skills, job.required_skills)
    warnings = set(cand.warnings or []) - {"instructions_in_resume", "resume_download_failed"}
    if find_instructions(text):
        warnings.add("instructions_in_resume")
    cand.warnings = sorted(warnings)
    cand.parse_status = "done"
    cand.parse_error = None


def apply_applicant(cand: Candidate, applicant: Applicant | None) -> None:
    if applicant is None:
        return
    cand.name = (applicant.name or "").strip()[:120] or cand.name
    cand.email = normalize_email(applicant.email) or cand.email
    cand.phone = (applicant.phone or "").strip()[:40] or cand.phone
    cand.typed_cgpa = applicant.cgpa
    cand.typed_graduation_year = applicant.graduation_year
    cand.typed_must_haves = applicant.must_haves
    if applicant.skills:
        cand.skills = canonical_skills(applicant.skills)  # replaced by the resume's skills if one is parsed
    cand.consent_at = applicant.consent_at
    cand.status_token = applicant.status_token


def mark_without_resume(cand: Candidate, job: Job, warning: str | None = None) -> None:
    """A candidate that only has typed details (an imported row with no usable resume)."""
    cand.parse_status = "done"
    cand.parse_error = None
    cand.parsed_by = "import"
    cand.resume_text = ""
    cand.match_score = score_match(cand.skills or [], job.required_skills)
    if warning:
        cand.warnings = sorted(set(cand.warnings or []) | {warning})


def check_acceptable(job: Job, data: bytes | None, filename: str, content_type: str) -> None:
    if job.status != "open":
        raise IngestError(400, "This job is closed")
    if data is None:
        return
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise IngestError(413, f"File is larger than {settings.max_upload_mb} MB")
    try:
        file_kind(content_type, filename)
    except ExtractionError as exc:
        raise IngestError(422, str(exc))


def _by(actor: User | None, source: str) -> str:
    if actor:
        return actor.name
    return APPLY_PAGE if source == "portal" else EMAIL_INTAKE


def _commit_new(db: Session, cand: Candidate, actor_id: int | None) -> None:
    """Insert the candidate and its first stage event. The unique (job, email) index can still
    refuse it if the same person arrived at the same moment through another path."""
    db.add(cand)
    try:
        db.flush()
        db.add(StageEvent(candidate_id=cand.id, from_stage=None, to_stage="applied", changed_by=actor_id))
        db.commit()
    except IntegrityError:
        db.rollback()
        delete_file(cand.resume_file)
        raise IngestError(409, "This person is already on this board (same email).")
    db.refresh(cand)


async def ingest(
    db: Session,
    job: Job,
    data: bytes | None,
    filename: str,
    content_type: str,
    actor: User | None,
    source: str = "upload",
    parse_fn: Callable[[str], ParsedResume] = parse_resume,
    applicant: Applicant | None = None,
    resume_url: str | None = None,
) -> tuple[Candidate, bool]:
    """Create a candidate from a resume file (or, for imports, a resume link or typed details only).
    Returns (candidate, queued). Raises IngestError for anything that can't be accepted."""
    check_acceptable(job, data, filename, content_type)
    by = _by(actor, source)
    actor_id = actor.id if actor else None

    # Typed email/phone let duplicates be caught before anything is accepted, instead of after
    # parsing, when the applicant would already have been told "received".
    if applicant is not None:
        duplicate = find_duplicate(db, job.id, applicant.email, applicant.phone, "")
        if duplicate:
            raise IngestError(409, duplicate_message(*duplicate))

    cand = Candidate(job_id=job.id, source=source, resume_url=resume_url)
    apply_applicant(cand, applicant)

    if settings.redis_url and (data is not None or resume_url):
        return await _ingest_queued(db, job, cand, data, filename, actor_id, by), True

    if data is None and resume_url:
        try:
            data, filename, content_type = await run_in_threadpool(download_resume, resume_url)
            file_kind(content_type, filename)
        except (DownloadError, ExtractionError) as exc:
            log.info("Resume link for %s not usable: %s", cand.name, exc)
            data = None
            mark_without_resume(cand, job, "resume_download_failed")
    elif data is None:
        mark_without_resume(cand, job)

    if data is not None:
        # OCR, the LLM call and embeddings are slow, blocking work (up to ~30 s). Run them in a
        # worker thread: done inline they froze the whole server, so every live board stopped updating.
        try:
            text = await run_in_threadpool(extract_text, data, content_type, filename)
        except ExtractionError as exc:
            raise IngestError(422, str(exc))
        parsed = await run_in_threadpool(parse_fn, text)

        duplicate = find_duplicate(db, job.id, parsed.email, parsed.phone, text)
        if duplicate:
            raise IngestError(409, duplicate_message(*duplicate))
        cand.resume_file = store_file(data, filename)
        await run_in_threadpool(apply_parse, cand, job, parsed, text)

    _commit_new(db, cand, actor_id)
    await events.publish(job.id, candidate_event("candidate_added", cand, by))
    return cand, False


async def _ingest_queued(
    db: Session, job: Job, cand: Candidate, data: bytes | None, filename: str, actor_id: int | None, by: str
) -> Candidate:
    if cand.source not in TYPED_SOURCES or not cand.name or cand.name == "Unknown":
        cand.name = (Path(filename or "").stem or "New resume")[:120]
    cand.parse_status = "pending"
    cand.parsed_by = "pending"
    cand.resume_text = ""
    if data is not None:
        cand.resume_file = store_file(data, filename)
    _commit_new(db, cand, actor_id)
    await events.publish(job.id, candidate_event("candidate_added", cand, by))
    await _queue_or_fail(db, cand, by)
    return cand


async def _queue_or_fail(db: Session, cand: Candidate, by: str) -> None:
    try:
        enqueue_parsing(cand.id)
    except Exception as exc:  # Redis down: say so on the card instead of leaving it "parsing" forever
        log.error("Could not queue candidate %s for parsing: %s", cand.id, exc)
        cand.parse_status = "failed"
        cand.parse_error = "The parsing queue is unavailable. Delete this card and upload the file again."
        db.commit()
        db.refresh(cand)
        await events.publish(cand.job_id, candidate_event("candidate_updated", cand, by))


async def replace_resume(
    db: Session,
    cand: Candidate,
    data: bytes,
    filename: str,
    content_type: str,
    applicant: Applicant,
    parse_fn: Callable[[str], ParsedResume] = parse_resume,
) -> bool:
    """An applicant re-applies before anyone has reviewed them: swap in the new resume and details.
    Returns True if the work was queued."""
    job = cand.job
    check_acceptable(job, data, filename, content_type)
    old_file = cand.resume_file
    token = cand.status_token
    apply_applicant(cand, applicant)
    cand.status_token = token  # keep the status link the applicant already has
    cand.semantic_score = cand.semantic_matches = cand.ai_summary = cand.ai_questions = None

    if settings.redis_url:
        cand.resume_file = store_file(data, filename)
        cand.parse_status, cand.parsed_by, cand.resume_text = "pending", "pending", ""
        db.commit()
        delete_file(old_file)
        db.refresh(cand)
        await events.publish(cand.job_id, candidate_event("candidate_updated", cand, APPLY_PAGE))
        await _queue_or_fail(db, cand, APPLY_PAGE)
        return True

    try:
        text = await run_in_threadpool(extract_text, data, content_type, filename)
    except ExtractionError as exc:
        db.rollback()
        raise IngestError(422, str(exc))
    parsed = await run_in_threadpool(parse_fn, text)
    cand.resume_file = store_file(data, filename)
    await run_in_threadpool(apply_parse, cand, job, parsed, text)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise IngestError(409, "This person is already on this board (same email).")
    delete_file(old_file)
    db.refresh(cand)
    await events.publish(cand.job_id, candidate_event("candidate_updated", cand, APPLY_PAGE))
    return False


def enqueue_parsing(candidate_id: int) -> None:
    from redis import Redis
    from rq import Queue, Retry

    queue = Queue(QUEUE_NAME, connection=Redis.from_url(settings.redis_url))
    # Retries cover a crashed worker; the task itself is idempotent (it skips finished candidates).
    queue.enqueue("app.tasks.process_candidate", candidate_id, job_timeout=180, retry=Retry(max=2, interval=10))
