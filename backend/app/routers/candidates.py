import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import events
from ..config import settings
from ..db import get_db
from ..ingest import IngestError, candidate_event, delete_file, ingest
from ..models import Candidate, Feedback, Job, StageEvent, User
from ..parsing import canonical_skills, parse_resume, score_match
from ..parsing.insights import generate_brief
from ..parsing.semantic import semantic_match
from ..schemas import (
    CandidateBrief,
    CandidateDetail,
    CandidateOut,
    CandidateUpdate,
    FeedbackCreate,
    FeedbackOut,
    InterviewerAssign,
    MyInterview,
    StageMove,
)
from ..ratelimit import demo_limit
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


def _event(kind: str, cand: Candidate, by: User) -> dict:
    return candidate_event(kind, cand, by.name)


def rank_key(cand: Candidate) -> tuple:
    """Board order inside each column:
    1. candidates with a usable score, best Fit score first (AI fit when available, else keyword);
       ties go to the higher keyword score (exact name matches are the surest evidence), then to
       whoever applied first;
    2. "AI fit unavailable" candidates, so a failed AI call doesn't bury them among AI-scored people;
    3. resumes still being read, or that couldn't be read."""
    if cand.parse_status != "done":
        group = 2
    elif any(a["code"] == "ai_fit_unavailable" for a in cand.alerts):
        group = 1
    else:
        group = 0
    return (group, -cand.fit_score, -cand.match_score, cand.created_at)


@router.get("/jobs/{job_id}/candidates", response_model=list[CandidateOut])
def list_candidates(job_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return sorted(db.scalars(select(Candidate).where(Candidate.job_id == job_id)), key=rank_key)


@router.post("/jobs/{job_id}/candidates", response_model=CandidateOut, status_code=201)
async def upload_resume(
    job_id: int,
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    """201 with the parsed candidate, or 202 with a "pending" card when parsing is queued
    (REDIS_URL set); the board then updates live when the worker finishes."""
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    demo_limit(request, "upload", limit=15)
    data = await file.read()
    try:
        cand, queued = await ingest(
            db, job, data, file.filename or "", file.content_type or "", user, parse_fn=parse_resume
        )
    except IngestError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    if queued:
        response.status_code = 202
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
        **base,
        resume_text=cand.resume_text,
        feedback=feedback,
        feedback_hidden=hidden,
        rejection_reason=reason,
        ai_summary=cand.ai_summary,
        ai_questions=cand.ai_questions,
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
    await events.publish(cand.job_id, _event("candidate_updated", cand, user))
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
    await events.publish(cand.job_id, _event("candidate_updated", cand, user))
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
    await events.publish(cand.job_id, _event("candidate_moved", cand, user))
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
    await events.publish(cand.job_id, _event("feedback_added", cand, user))
    return FeedbackOut(id=fb.id, rating=fb.rating, comment=fb.comment, author_name=user.name, created_at=fb.created_at)


@router.delete("/candidates/{candidate_id}", status_code=204)
async def delete_candidate(
    candidate_id: int, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))
):
    cand = _get_candidate(db, candidate_id)
    job_id = cand.job_id
    stored = cand.resume_file
    db.delete(cand)
    db.commit()
    delete_file(stored)
    await events.publish(job_id, {"type": "candidate_deleted", "candidate_id": candidate_id, "by": user.name})


@router.post("/candidates/{candidate_id}/brief", response_model=CandidateBrief)
async def candidate_brief(
    candidate_id: int,
    request: Request,
    refresh: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """AI summary + interview questions aimed at the candidate's skill gaps. Generated on first
    request and cached, so the team only pays for briefs someone opens. ?refresh=true regenerates."""
    cand = _get_candidate(db, candidate_id)
    if cand.ai_summary and cand.ai_questions and not refresh:
        return CandidateBrief(summary=cand.ai_summary, questions=cand.ai_questions)
    if not settings.gemini_api_key:
        raise HTTPException(status_code=503, detail="AI briefs need GEMINI_API_KEY to be set on the server")
    if cand.parse_status != "done":
        raise HTTPException(status_code=409, detail="This resume hasn't been read yet")
    demo_limit(request, "brief", limit=10)

    required = list(cand.job.required_skills or [])
    have = set(canonical_skills(cand.skills))
    missing = [s for s in canonical_skills(required) if s not in have]
    try:
        brief = await run_in_threadpool(
            generate_brief, cand.job.title, required, missing, cand.years_experience, cand.resume_text
        )
    except Exception:
        # Nothing to fall back to here (a made-up brief would be worse than none); the rest of the
        # workflow is unaffected, so just say so and let them retry.
        raise HTTPException(status_code=502, detail="The AI brief couldn't be generated right now. Try again.")

    cand.ai_summary, cand.ai_questions = brief.summary, brief.questions
    db.commit()
    db.refresh(cand)
    await events.publish(cand.job_id, _event("candidate_updated", cand, user))
    return brief


@router.post("/candidates/{candidate_id}/rescore", response_model=CandidateOut)
async def rescore(
    candidate_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_role("admin", "recruiter")),
):
    """Retry the AI fit score after it failed (Gemini down, quota hit) so the candidate is ranked
    with everyone else instead of by keyword score."""
    cand = _get_candidate(db, candidate_id)
    if not settings.gemini_api_key:
        raise HTTPException(status_code=503, detail="AI scoring needs GEMINI_API_KEY to be set on the server")
    demo_limit(request, "rescore", limit=10)
    if cand.parse_status != "done" or not cand.resume_text:
        raise HTTPException(status_code=409, detail="This resume hasn't been read yet")
    score, matches = await run_in_threadpool(semantic_match, cand.resume_text, cand.skills, cand.job.required_skills)
    if score is None:
        raise HTTPException(status_code=502, detail="AI scoring is still unavailable. Try again in a few minutes.")
    cand.semantic_score, cand.semantic_matches = score, matches
    db.commit()
    db.refresh(cand)
    await events.publish(cand.job_id, _event("candidate_updated", cand, user))
    return cand
