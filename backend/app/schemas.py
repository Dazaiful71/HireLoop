from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from .models import REJECTION_REASONS, ROLES, STAGES


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserCreate(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: str = "recruiter"

    @field_validator("role")
    @classmethod
    def valid_role(cls, v: str) -> str:
        if v not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        return v


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    role: str
    active: bool = True


class UserUpdate(BaseModel):
    role: str | None = None
    active: bool | None = None

    @field_validator("role")
    @classmethod
    def valid_role(cls, v: str | None) -> str | None:
        if v is not None and v not in ROLES:
            raise ValueError(f"role must be one of {ROLES}")
        return v


class UserBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class Requirements(BaseModel):
    """Eligibility rules for a job. Candidates who miss one are flagged, never auto-rejected."""

    min_cgpa: float | None = Field(default=None, gt=0, le=10)
    min_years: float | None = Field(default=None, ge=0, le=50)
    graduation_years: list[int] = []
    must_have: list[str] = []

    @field_validator("graduation_years")
    @classmethod
    def valid_years(cls, v: list[int]) -> list[int]:
        if any(not 1950 <= y <= 2100 for y in v):
            raise ValueError("graduation years must be between 1950 and 2100")
        return sorted(set(v))

    @field_validator("must_have")
    @classmethod
    def clean_items(cls, v: list[str]) -> list[str]:
        items = list(dict.fromkeys(" ".join(i.split()) for i in v if i and i.strip()))
        if len(items) > 10:
            raise ValueError("at most 10 must-have items")
        if any(len(i) > 60 for i in items):
            raise ValueError("must-have items must be 60 characters or fewer")
        return items


class Alert(BaseModel):
    code: str
    message: str


class EligibilityCheck(BaseModel):
    requirement: str
    result: str  # pass | fail | unknown
    detail: str


class Eligibility(BaseModel):
    status: str  # none | eligible | needs_review | not_eligible
    checks: list[EligibilityCheck] = []


class JobCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    department: str = ""
    location: str = ""
    description: str = Field(default="", max_length=5000)
    required_skills: list[str] = []
    requirements: Requirements | None = None
    accepting_applications: bool = True


class JobUpdate(BaseModel):
    """Fields a recruiter can change after creating a job (rules have their own endpoint)."""

    title: str | None = Field(default=None, min_length=1, max_length=160)
    department: str | None = None
    location: str | None = None
    description: str | None = Field(default=None, max_length=5000)
    accepting_applications: bool | None = None


class JobOut(JobCreate):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    created_at: datetime
    candidate_count: int = 0


class FeedbackCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = ""


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rating: int
    comment: str
    author_name: str
    created_at: datetime


class SkillEvidence(BaseModel):
    """Why the semantic score counted (or didn't count) one required skill."""

    skill: str
    matched: bool
    similarity: float
    evidence: str = ""


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int
    name: str
    email: str | None
    phone: str | None
    skills: list[str]
    years_experience: float | None
    cgpa: float | None = None
    graduation_year: int | None = None
    typed_cgpa: float | None = None
    typed_graduation_year: int | None = None
    typed_must_haves: list[str] | None = None
    eligibility: Eligibility | None = None
    alerts: list[Alert] = []
    fit_score: int = 0
    fit_source: str = "keyword"
    reference: str = ""
    match_score: int
    stage: str
    parsed_by: str
    source: str = "upload"
    parse_status: str = "done"
    parse_error: str | None = None
    semantic_score: int | None = None
    semantic_matches: list[SkillEvidence] | None = None
    has_brief: bool = False
    has_resume_file: bool = False
    interviewers: list[UserBrief] = []
    feedback_author_ids: list[int] = []
    created_at: datetime
    updated_at: datetime


class CandidateDetail(CandidateOut):
    resume_text: str
    feedback: list[FeedbackOut] = []
    # Feedback is blind: until you've left your own, other people's ratings are hidden.
    feedback_hidden: int = 0
    rejection_reason: str | None = None
    ai_summary: str | None = None
    ai_questions: list[str] | None = None


class CandidateBrief(BaseModel):
    summary: str
    questions: list[str]


class InterviewerAssign(BaseModel):
    user_ids: list[int]


class MyInterview(BaseModel):
    candidate: CandidateOut
    job_title: str


class CandidateUpdate(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    skills: list[str] | None = None
    years_experience: float | None = None
    cgpa: float | None = Field(default=None, gt=0, le=10)
    graduation_year: int | None = Field(default=None, ge=1950, le=2100)


class StageMove(BaseModel):
    stage: str
    reason: str | None = None

    @field_validator("stage")
    @classmethod
    def valid_stage(cls, v: str) -> str:
        if v not in STAGES:
            raise ValueError(f"stage must be one of {STAGES}")
        return v

    @model_validator(mode="after")
    def reason_when_rejecting(self) -> "StageMove":
        if self.stage == "rejected":
            if self.reason not in REJECTION_REASONS:
                raise ValueError(f"a rejection reason is required, one of {REJECTION_REASONS}")
        else:
            self.reason = None
        return self


class DemoLogin(BaseModel):
    role: str
