import re
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Candidate, Feedback, Job, StageEvent, User
from ..parsing import ExtractionError, canonical_skills, extract_text, parse_resume, score_match
from ..realtime import hub
from ..schemas import (
    CandidateDetail,
    CandidateOut,
    CandidateUpdate,
    FeedbackCreate,
    FeedbackOut,
    InterviewerAssign,
    MyInterview,
    StageMove,
)
from ..security import get_current_user, require_role

router = APIRouter(prefix="/api", tags=["candidates"])

RESUME_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".txt": "text/plain; charset=utf-8",
}


def _get_candidate(db: Session, candidate_id: int) -> Candidate:
    cand = db.get(Candidate, candidate_id)
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return cand


def _phone_key(phone: str | None) -> str | None:
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 10 else None  # ignore country code / formatting


def _find_duplicate(db: Session, job_id: int, email: str | None, phone: str | None, text: str) -> tuple[Candidate, str] | None:
    """The same person often arrives twice (re-sent resume, two sources, dragged in twice)."""
    email = (email or "").strip().lower()
    phone = _phone_key(phone)
    for other in db.scalars(select(Candidate).where(Candidate.job_id == job_id)):
        if email and (other.email or "").strip().lower() == email:
            return other, "same email"
        if phone and _phone_key(other.phone) == phone:
            return other, "same phone number"
        if text and other.resume_text == text:
            return other, "identical resume"
    return None


def _event(kind: str, cand: Candidate, by: User) -> dict:
    return {"type": kind, "candidate": CandidateOut.model_validate(cand).model_dump(mode="json"), "by": by.name}


@router.get("/jobs/{job_id}/candidates", response_model=list[CandidateOut])
def list_candidates(job_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    stmt = select(Candidate).where(Candidate.job_id == job_id).order_by(Candidate.match_score.desc())
    return db.scalars(stmt).all()


@router.post("/jobs/{job_id}/candidates", response_model=CandidateOut, status_code=201)
async def upload_resume(
    job_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.status != "open":
        raise HTTPException(status_code=400, detail="This job is closed")

    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File is larger than {settings.max_upload_mb} MB")
    # OCR and the LLM call are slow, blocking work (up to ~30 s). Run them in a worker thread:
    # done inline they froze the whole server, so every live board stopped updating during uploads.
    try:
        text = await run_in_threadpool(extract_text, data, file.content_type or "", file.filename or "")
    except ExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    parsed = await run_in_threadpool(parse_resume, text)

    duplicate = _find_duplicate(db, job_id, parsed.email, parsed.phone, text)
    if duplicate:
        other, why = duplicate
        raise HTTPException(
            status_code=409,
            detail=f"{other.name} is already on this board ({why}). Open their card to update it instead.",
        )

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{Path(file.filename or '').suffix.lower()}"
    (upload_dir / stored_name).write_bytes(data)

    cand = Candidate(
        job_id=job_id,
        name=parsed.name,
        email=parsed.email,
        phone=parsed.phone,
        skills=parsed.skills,
        years_experience=parsed.years_experience,
        match_score=score_match(parsed.skills, job.required_skills),
        parsed_by=parsed.parsed_by,
        resume_file=stored_name,
        resume_text=text,
    )
    db.add(cand)
    db.flush()
    db.add(StageEvent(candidate_id=cand.id, from_stage=None, to_stage="applied", changed_by=user.id))
    db.commit()
    db.refresh(cand)
    await hub.broadcast(job_id, _event("candidate_added", cand, user))
    return cand


def _must_give_feedback_first(cand: Candidate, user: User) -> bool:
    """Blind feedback: interviewers (and anyone assigned to interview this candidate) don't see
    other people's ratings until they've left their own, so the first opinion doesn't anchor the rest."""
    if user.id in cand.feedback_author_ids:
        return False
    return user.role == "interviewer" or any(u.id == user.id for u in cand.interviewers)


@router.get("/candidates/{candidate_id}", response_model=CandidateDetail)
def get_candidate(candidate_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cand = _get_candidate(db, candidate_id)
    rows = sorted(cand.feedback, key=lambda f: f.created_at, reverse=True)
    hidden = 0
    if _must_give_feedback_first(cand, user):
        hidden, rows = len(rows), []
    # Build feedback by hand: the ORM rows have an `author` relationship, not the flat `author_name` field.
    feedback = [
        FeedbackOut(id=f.id, rating=f.rating, comment=f.comment, author_name=f.author.name, created_at=f.created_at)
        for f in rows
    ]
    reason = None
    if cand.stage == "rejected":
        last = max((e for e in cand.events if e.to_stage == "rejected"), key=lambda e: e.at, default=None)
        reason = last.reason if last else None
    base = CandidateOut.model_validate(cand).model_dump()
    return CandidateDetail(
        **base, resume_text=cand.resume_text, feedback=feedback, feedback_hidden=hidden, rejection_reason=reason
    )


@router.get("/candidates/{candidate_id}/resume")
def download_resume(candidate_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """The original file: extracted text loses layout and can be garbled for scanned resumes."""
    cand = _get_candidate(db, candidate_id)
    path = Path(settings.upload_dir) / (cand.resume_file or "")
    if not cand.resume_file or not path.is_file():
        raise HTTPException(status_code=404, detail="The original file is not available")
    suffix = path.suffix.lower()
    media = RESUME_MEDIA_TYPES.get(suffix, "application/octet-stream")
    safe_name = re.sub(r"[^\w.-]+", "_", cand.name).strip("_") or "resume"
    return FileResponse(path, media_type=media, filename=f"{safe_name}{suffix}", content_disposition_type="inline")


@router.put("/candidates/{candidate_id}/interviewers", response_model=CandidateOut)
async def assign_interviewers(
    candidate_id: int,
    data: InterviewerAssign,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    cand = _get_candidate(db, candidate_id)
    ids = set(data.user_ids)
    people = db.scalars(select(User).where(User.id.in_(ids), User.active.is_(True))).all() if ids else []
    if len(people) != len(ids):
        raise HTTPException(status_code=400, detail="Some of those teammates don't exist or are deactivated")
    cand.interviewers = list(people)
    db.commit()
    db.refresh(cand)
    await hub.broadcast(cand.job_id, _event("candidate_updated", cand, user))
    return cand


@router.get("/me/interviews", response_model=list[MyInterview])
def my_interviews(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Candidates you're assigned to who are still waiting for your feedback."""
    stmt = (
        select(Candidate)
        .join(Candidate.interviewers)
        .where(User.id == user.id, Candidate.stage.not_in(("hired", "rejected")))
        .order_by(Candidate.updated_at.desc())
    )
    pending = [c for c in db.scalars(stmt).all() if user.id not in c.feedback_author_ids]
    return [MyInterview(candidate=CandidateOut.model_validate(c), job_title=c.job.title) for c in pending]


@router.patch("/candidates/{candidate_id}", response_model=CandidateOut)
async def update_candidate(
    candidate_id: int,
    data: CandidateUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    """Recruiters correct anything the parser got wrong."""
    cand = _get_candidate(db, candidate_id)
    changes = data.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(cand, field, value)
    if "skills" in changes:
        cand.skills = canonical_skills(cand.skills)
        cand.match_score = score_match(cand.skills, cand.job.required_skills)
    db.commit()
    db.refresh(cand)
    await hub.broadcast(cand.job_id, _event("candidate_updated", cand, user))
    return cand


@router.post("/candidates/{candidate_id}/stage", response_model=CandidateOut)
async def move_stage(
    candidate_id: int,
    move: StageMove,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    cand = _get_candidate(db, candidate_id)
    if cand.stage == move.stage:
        return cand
    db.add(
        StageEvent(
            candidate_id=cand.id, from_stage=cand.stage, to_stage=move.stage, changed_by=user.id, reason=move.reason
        )
    )
    cand.stage = move.stage
    db.commit()
    db.refresh(cand)
    await hub.broadcast(cand.job_id, _event("candidate_moved", cand, user))
    return cand


@router.post("/candidates/{candidate_id}/feedback", response_model=FeedbackOut, status_code=201)
async def add_feedback(
    candidate_id: int,
    data: FeedbackCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cand = _get_candidate(db, candidate_id)
    fb = Feedback(candidate_id=cand.id, author_id=user.id, rating=data.rating, comment=data.comment)
    db.add(fb)
    db.commit()
    db.refresh(fb)
    db.refresh(cand)
    await hub.broadcast(cand.job_id, _event("feedback_added", cand, user))
    return FeedbackOut(id=fb.id, rating=fb.rating, comment=fb.comment, author_name=user.name, created_at=fb.created_at)


@router.delete("/candidates/{candidate_id}", status_code=204)
async def delete_candidate(
    candidate_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))
):
    cand = _get_candidate(db, candidate_id)
    job_id = cand.job_id
    if cand.resume_file:
        (Path(settings.upload_dir) / cand.resume_file).unlink(missing_ok=True)
    db.delete(cand)
    db.commit()
    await hub.broadcast(job_id, {"type": "candidate_deleted", "candidate_id": candidate_id, "by": user.name})
