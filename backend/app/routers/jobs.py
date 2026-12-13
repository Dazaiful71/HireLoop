from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import events
from ..db import get_db
from ..models import Candidate, Job, User
from ..parsing import canonical_skills
from ..schemas import JobCreate, JobOut, JobUpdate, Requirements
from ..security import get_current_user, require_role

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _stored(req: Requirements | None) -> dict | None:
    if req is None:
        return None
    data = req.model_dump()
    return data if any(data.values()) else None  # all empty = no requirements


def _to_out(job: Job, count: int) -> JobOut:
    out = JobOut.model_validate(job)
    out.candidate_count = count
    return out


@router.get("", response_model=list[JobOut])
def list_jobs(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    counts = dict(db.execute(select(Candidate.job_id, func.count(Candidate.id)).group_by(Candidate.job_id)).all())
    jobs = db.scalars(select(Job).order_by(Job.created_at.desc())).all()
    return [_to_out(j, counts.get(j.id, 0)) for j in jobs]


@router.post("", response_model=JobOut, status_code=201)
def create_job(data: JobCreate, db: Session = Depends(get_db), user: User = Depends(require_role("admin", "recruiter"))):
    job = Job(
        title=data.title,
        department=data.department,
        location=data.location,
        description=data.description,
        required_skills=canonical_skills(data.required_skills),
        requirements=_stored(data.requirements),
        accepting_applications=data.accepting_applications,
        created_by=user.id,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return _to_out(job, 0)


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    count = db.scalar(select(func.count(Candidate.id)).where(Candidate.job_id == job_id)) or 0
    return _to_out(job, count)


@router.patch("/{job_id}", response_model=JobOut)
async def update_job(
    job_id: int, data: JobUpdate, db: Session = Depends(get_db), user: User = Depends(require_role("admin", "recruiter"))
):
    """Edit the details shown on the apply page, or open/close the page for applications."""
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    for field, value in data.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(job, field, value)
    db.commit()
    db.refresh(job)
    await events.publish(job.id, {"type": "job_updated", "by": user.name})
    count = db.scalar(select(func.count(Candidate.id)).where(Candidate.job_id == job_id)) or 0
    return _to_out(job, count)


@router.post("/{job_id}/close", response_model=JobOut)
def close_job(job_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("admin", "recruiter"))):
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.status = "closed"
    db.commit()
    count = db.scalar(select(func.count(Candidate.id)).where(Candidate.job_id == job_id)) or 0
    return _to_out(job, count)


@router.put("/{job_id}/requirements", response_model=JobOut)
async def set_requirements(
    job_id: int, data: Requirements, db: Session = Depends(get_db), user: User = Depends(require_role("admin", "recruiter"))
):
    """Change a job's eligibility rules. Eligibility is computed when candidates are read, so every
    card updates at once; open boards are told to refresh."""
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.requirements = _stored(data)
    db.commit()
    db.refresh(job)
    await events.publish(job.id, {"type": "requirements_changed", "by": user.name})
    count = db.scalar(select(func.count(Candidate.id)).where(Candidate.job_id == job_id)) or 0
    return _to_out(job, count)
