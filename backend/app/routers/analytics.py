from collections import defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import REJECTION_REASONS, STAGES, Candidate, Job, StageEvent, User
from ..security import get_current_user

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

FUNNEL = ["applied", "screening", "interview", "offer", "hired"]


def _aware(dt: datetime) -> datetime:
    # SQLite drops timezone info; treat stored values as UTC.
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def job_metrics(db: Session, job_id: int) -> dict:
    candidates = db.scalars(select(Candidate).where(Candidate.job_id == job_id)).all()
    ids = [c.id for c in candidates]
    events = db.scalars(
        select(StageEvent).where(StageEvent.candidate_id.in_(ids)).order_by(StageEvent.candidate_id, StageEvent.at)
    ).all() if ids else []

    current = {stage: 0 for stage in STAGES}
    for c in candidates:
        current[c.stage] += 1

    # The funnel counts every candidate who got at least as far as each stage, even if later
    # rejected. Recruiters often skip stages (applied -> interview), so reaching a later stage
    # counts as passing all earlier ones; otherwise the funnel shows 0 screening, 1 interview.
    furthest: dict[int, int] = {}
    per_candidate: dict[int, list[StageEvent]] = defaultdict(list)
    for e in events:
        per_candidate[e.candidate_id].append(e)
        if e.to_stage in FUNNEL:
            idx = FUNNEL.index(e.to_stage)
            furthest[e.candidate_id] = max(furthest.get(e.candidate_id, 0), idx)
    funnel = [{"stage": s, "count": sum(1 for f in furthest.values() if f >= i)} for i, s in enumerate(FUNNEL)]

    # Average days spent in each stage, from consecutive stage events.
    now = datetime.now(timezone.utc)
    stage_days: dict[str, list[float]] = defaultdict(list)
    hire_days: list[float] = []
    for cid, evs in per_candidate.items():
        for i, e in enumerate(evs):
            end = _aware(evs[i + 1].at) if i + 1 < len(evs) else now
            if e.to_stage not in ("hired", "rejected"):
                stage_days[e.to_stage].append((end - _aware(e.at)).total_seconds() / 86400)
        hired = next((e for e in evs if e.to_stage == "hired"), None)
        if hired:
            hire_days.append((_aware(hired.at) - _aware(evs[0].at)).total_seconds() / 86400)

    # Why and where candidates are lost: the latest rejection of everyone currently rejected.
    reasons = {r: 0 for r in REJECTION_REASONS}
    rejected_from: dict[str, int] = defaultdict(int)
    for c in candidates:
        if c.stage != "rejected":
            continue
        last = next((e for e in reversed(per_candidate[c.id]) if e.to_stage == "rejected"), None)
        key = last.reason if last and last.reason else "not recorded"
        reasons[key] = reasons.get(key, 0) + 1
        if last and last.from_stage:
            rejected_from[last.from_stage] += 1

    # Eligibility against the job's requirements (only meaningful when the job has some).
    eligibility: dict[str, int] = defaultdict(int)
    if (db.get(Job, job_id).requirements or {}):
        for c in candidates:
            eligibility[c.eligibility["status"]] += 1

    applied = funnel[0]["count"]
    hired_count = funnel[-1]["count"]
    return {
        "job_id": job_id,
        "total_candidates": len(candidates),
        "current_by_stage": current,
        "funnel": funnel,
        "avg_days_in_stage": {s: round(sum(v) / len(v), 2) for s, v in stage_days.items() if v},
        "avg_days_to_hire": round(sum(hire_days) / len(hire_days), 2) if hire_days else None,
        "conversion_rate": round(100 * hired_count / applied, 1) if applied else 0.0,
        "rejection_reasons": {r: n for r, n in reasons.items() if n},
        "rejected_from_stage": dict(rejected_from),
        "eligibility": dict(eligibility),
    }


@router.get("/jobs/{job_id}")
def job_analytics(job_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    if not db.get(Job, job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return job_metrics(db, job_id)


@router.get("/overview")
def overview(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    jobs = db.scalars(select(Job)).all()
    candidates = db.scalars(select(Candidate)).all()
    by_source = defaultdict(int)
    for c in candidates:
        by_source[c.parsed_by] += 1
    return {
        "open_jobs": sum(1 for j in jobs if j.status == "open"),
        "total_jobs": len(jobs),
        "total_candidates": len(candidates),
        "hired": sum(1 for c in candidates if c.stage == "hired"),
        "in_interview": sum(1 for c in candidates if c.stage == "interview"),
        "parsed_by": dict(by_source),
        # PRD metric: candidates should have feedback before a decision. Assigned but not yet given:
        "feedback_pending": sum(
            1
            for c in candidates
            if c.stage not in ("hired", "rejected")
            for u in c.interviewers
            if u.id not in c.feedback_author_ids
        ),
    }
