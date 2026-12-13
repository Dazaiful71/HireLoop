"""The candidate-facing side: a public apply page per job and a private status page.

Nobody logs in here, so everything is treated as coming from the open internet:
  * rate limits per address on every endpoint;
  * PDF only, checked by content, not just by name, and capped in size;
  * the public job view shows what a candidate needs (title, description, skills, criteria) and
    nothing internal: no candidates, scores, feedback or notes;
  * the status page is reached only through a long random link and shows four plain stages,
    never scores, eligibility flags, feedback or rejection reasons.
"""

import re
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, EmailStr, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..ingest import Applicant, IngestError, find_duplicate, ingest, replace_resume
from ..models import Candidate, Job
from ..ratelimit import client_ip, enforce
from ..schemas import Requirements

router = APIRouter(prefix="/api/public", tags=["public"])

STEPS = ["Received", "Under review", "Interview", "Decision made"]
STAGE_TO_STEP = {"applied": 1, "screening": 2, "interview": 3, "offer": 4, "hired": 4, "rejected": 4}


class PublicJob(BaseModel):
    id: int
    title: str
    department: str
    location: str
    description: str
    required_skills: list[str]
    requirements: Requirements | None
    accepting: bool


class ApplicationForm(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: str = Field(default="", max_length=40)
    cgpa: float | None = Field(default=None, gt=0, le=10)
    graduation_year: int | None = Field(default=None, ge=1950, le=2100)
    must_haves: list[str] = []

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Enter your name")
        return v

    @field_validator("phone")
    @classmethod
    def plausible_phone(cls, v: str) -> str:
        v = v.strip()
        if v and len(re.sub(r"\D", "", v)) < 10:
            raise ValueError("Enter a phone number with at least 10 digits")
        return v


class ApplicationReceived(BaseModel):
    reference: str
    job_title: str
    status_token: str
    replaced: bool = False
    warnings: list[str] = []


class ApplicationStatus(BaseModel):
    reference: str
    job_title: str
    applied_at: datetime
    step: int
    steps: list[str] = STEPS


def _accepting(job: Job) -> bool:
    return job.status == "open" and bool(job.accepting_applications)


@router.get("/jobs/{job_id}", response_model=PublicJob)
def public_job(job_id: int, request: Request, db: Session = Depends(get_db)):
    enforce(f"public-job:{client_ip(request)}", limit=120, window=60)
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="This job doesn't exist")
    return PublicJob(
        id=job.id,
        title=job.title,
        department=job.department or "",
        location=job.location or "",
        description=job.description or "",
        required_skills=list(job.required_skills or []),
        requirements=job.requirements,
        accepting=_accepting(job),
    )


def _blank_to_none(value: str | None) -> str | None:
    return value.strip() if value and value.strip() else None


def eligibility_warnings(job: Job, form: ApplicationForm) -> list[str]:
    """Tell the applicant, before and after applying, which criteria their answers miss.
    They can still apply: HireLoop flags, it never rejects automatically."""
    req = job.requirements or {}
    warnings = []
    min_cgpa = req.get("min_cgpa")
    if min_cgpa is not None and form.cgpa is not None and form.cgpa < min_cgpa:
        warnings.append(f"This role asks for a CGPA of at least {min_cgpa:g}; you entered {form.cgpa:g}.")
    years = req.get("graduation_years") or []
    if years and form.graduation_year is not None and form.graduation_year not in years:
        allowed = ", ".join(str(y) for y in years)
        warnings.append(f"This role is for the {allowed} batch; you entered {form.graduation_year}.")
    ticked = {m.lower() for m in form.must_haves}
    for item in req.get("must_have") or []:
        if item.lower() not in ticked:
            warnings.append(f"This role asks for: {item}.")
    return warnings


def _reviewed(cand: Candidate) -> bool:
    """Has the team started on this application? Then the applicant can no longer replace it."""
    return cand.stage != "applied" or bool(cand.feedback) or bool(cand.interviewers)


@router.post("/jobs/{job_id}/apply", response_model=ApplicationReceived, status_code=201)
async def apply(
    job_id: int,
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    phone: str = Form(""),
    cgpa: str | None = Form(None),
    graduation_year: str | None = Form(None),
    must_haves: list[str] = Form(default=[]),
    consent: bool = Form(False),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    # Students on campus Wi-Fi share one public address, so the per-address limit is generous (it
    # only stops scripted floods); the per-email limit below stops one person spamming the form.
    enforce(
        f"apply-ip:{client_ip(request)}",
        limit=settings.apply_limit_per_ip,
        window=600,
        message="Too many applications from this connection. Please try again in a few minutes.",
    )
    enforce(
        f"apply-email:{email.strip().lower()}",
        limit=5,
        window=3600,
        message="Too many attempts with this email. Please try again later.",
    )
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="This job doesn't exist")
    if not _accepting(job):
        raise HTTPException(status_code=409, detail="This role is no longer accepting applications")
    if not consent:
        raise HTTPException(status_code=422, detail="Please agree to how your application will be processed")

    try:
        form = ApplicationForm(
            name=name,
            email=email,
            phone=phone,
            cgpa=_blank_to_none(cgpa),
            graduation_year=_blank_to_none(graduation_year),
            must_haves=[m for m in must_haves if m],
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors()))
    allowed_items = {i.lower(): i for i in (job.requirements or {}).get("must_have") or []}
    form.must_haves = [allowed_items[m.lower()] for m in form.must_haves if m.lower() in allowed_items]

    data = await file.read()
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"Your resume must be under {settings.max_upload_mb} MB")
    # Checked by content: a renamed .exe or .docx doesn't start with the PDF signature.
    if not data.startswith(b"%PDF"):
        raise HTTPException(status_code=422, detail="Please upload your resume as a PDF")

    applicant = Applicant(
        name=form.name,
        email=form.email,
        phone=form.phone or None,
        cgpa=form.cgpa,
        graduation_year=form.graduation_year,
        must_haves=form.must_haves,
        consent_at=datetime.now(timezone.utc),
        status_token=secrets.token_urlsafe(24),
    )
    warnings = eligibility_warnings(job, form)

    existing = find_duplicate(db, job.id, form.email, form.phone, "")
    if existing:
        other, _why = existing
        if other.source == "portal" and not _reviewed(other):
            # Uploaded the wrong file? Re-applying before anyone has looked replaces the application.
            try:
                await replace_resume(db, other, data, "resume.pdf", "application/pdf", applicant)
            except IngestError as exc:
                raise HTTPException(status_code=exc.status_code, detail=exc.detail)
            return ApplicationReceived(
                reference=other.reference,
                job_title=job.title,
                status_token=other.status_token,
                replaced=True,
                warnings=warnings,
            )
        raise HTTPException(
            status_code=409,
            detail="You've already applied to this role. To change your application, contact the recruiter.",
        )

    try:
        cand, _queued = await ingest(
            db, job, data, "resume.pdf", "application/pdf", actor=None, source="portal", applicant=applicant
        )
    except IngestError as exc:
        if exc.status_code == 409:
            raise HTTPException(status_code=409, detail="You've already applied to this role.")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    return ApplicationReceived(
        reference=cand.reference, job_title=job.title, status_token=cand.status_token, warnings=warnings
    )


@router.get("/status/{token}", response_model=ApplicationStatus)
def application_status(token: str, request: Request, db: Session = Depends(get_db)):
    enforce(f"status-ip:{client_ip(request)}", limit=60, window=60)
    cand = db.scalar(select(Candidate).where(Candidate.status_token == token)) if len(token) >= 20 else None
    if cand is None:
        raise HTTPException(status_code=404, detail="We couldn't find this application")
    return ApplicationStatus(
        reference=cand.reference,
        job_title=cand.job.title,
        applied_at=cand.created_at,
        step=STAGE_TO_STEP.get(cand.stage, 1),
    )
