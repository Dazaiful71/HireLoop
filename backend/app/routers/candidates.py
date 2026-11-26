import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import Candidate, Feedback, Job, StageEvent, User
from ..parsing import ExtractionError, extract_text, parse_resume, score_match
from ..realtime import hub
from ..schemas import CandidateDetail, CandidateOut, CandidateUpdate, FeedbackCreate, FeedbackOut, StageMove
from ..security import get_current_user, require_role

router = APIRouter(prefix="/api", tags=["candidates"])


def _get_candidate(db: Session, candidate_id: int) -> Candidate:
    cand = db.get(Candidate, candidate_id)
    if not cand:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return cand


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
    try:
        text = extract_text(data, file.content_type or "", file.filename or "")
    except ExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    parsed = parse_resume(text)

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


@router.get("/candidates/{candidate_id}", response_model=CandidateDetail)
def get_candidate(candidate_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    cand = _get_candidate(db, candidate_id)
    # Build feedback by hand: the ORM rows have an `author` relationship, not the flat `author_name` field.
    feedback = [
        FeedbackOut(id=f.id, rating=f.rating, comment=f.comment, author_name=f.author.name, created_at=f.created_at)
        for f in sorted(cand.feedback, key=lambda f: f.created_at, reverse=True)
    ]
    base = CandidateOut.model_validate(cand).model_dump()
    return CandidateDetail(**base, resume_text=cand.resume_text, feedback=feedback)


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
        cand.skills = [s.strip().lower() for s in cand.skills if s.strip()]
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
    db.add(StageEvent(candidate_id=cand.id, from_stage=cand.stage, to_stage=move.stage, changed_by=user.id))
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
    await hub.broadcast(cand.job_id, {"type": "feedback_added", "candidate_id": cand.id, "by": user.name})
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
