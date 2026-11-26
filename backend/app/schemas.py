from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from .models import ROLES, STAGES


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


class JobCreate(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    department: str = ""
    location: str = ""
    required_skills: list[str] = []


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


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int
    name: str
    email: str | None
    phone: str | None
    skills: list[str]
    years_experience: float | None
    match_score: int
    stage: str
    parsed_by: str
    created_at: datetime
    updated_at: datetime


class CandidateDetail(CandidateOut):
    resume_text: str
    feedback: list[FeedbackOut] = []


class CandidateUpdate(BaseModel):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    skills: list[str] | None = None
    years_experience: float | None = None


class StageMove(BaseModel):
    stage: str

    @field_validator("stage")
    @classmethod
    def valid_stage(cls, v: str) -> str:
        if v not in STAGES:
            raise ValueError(f"stage must be one of {STAGES}")
        return v
