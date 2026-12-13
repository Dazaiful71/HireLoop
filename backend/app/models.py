from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, Table, Text, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

ROLES = ("admin", "recruiter", "interviewer")
STAGES = ("applied", "screening", "interview", "offer", "hired", "rejected")
# A fixed list (not free text) so analytics can answer "why do we lose candidates?".
REJECTION_REASONS = (
    "skills gap",
    "not enough experience",
    "failed interview",
    "communication",
    "salary expectations",
    "candidate withdrew",
    "position filled",
    "doesn't meet requirements",
    "other",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(20), default="recruiter")
    # Deactivated users can't log in and their existing tokens stop working immediately.
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    department: Mapped[str] = mapped_column(String(80), default="")
    location: Mapped[str] = mapped_column(String(80), default="")
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    required_skills: Mapped[list] = mapped_column(JSON, default=list)
    # The public apply page takes applications only while this is on (and the job is open).
    accepting_applications: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Eligibility rules (see requirements.py): min_cgpa, min_years, graduation_years, must_have.
    # They flag candidates for the recruiter; they never reject anyone automatically.
    requirements: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    candidates: Mapped[list["Candidate"]] = relationship(back_populates="job", cascade="all, delete-orphan")


# Who is expected to interview (and leave feedback on) each candidate.
candidate_interviewers = Table(
    "candidate_interviewers",
    Base.metadata,
    Column("candidate_id", ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    name: Mapped[str] = mapped_column(String(120), default="Unknown")
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    skills: Mapped[list] = mapped_column(JSON, default=list)
    years_experience: Mapped[float | None] = mapped_column(Float, nullable=True)
    cgpa: Mapped[float | None] = mapped_column(Float, nullable=True)  # parsed from the resume, 10-point scale only
    graduation_year: Mapped[int | None] = mapped_column(Integer, nullable=True)  # parsed from the resume
    # What the candidate typed on the apply page (or the import sheet said). Clean but unverified:
    # eligibility uses these first, and a disagreement with the resume is flagged for a person.
    typed_cgpa: Mapped[float | None] = mapped_column(Float, nullable=True)
    typed_graduation_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    typed_must_haves: Mapped[list | None] = mapped_column(JSON, nullable=True)  # items the candidate ticked
    # Long random secret for the candidate's private status page (portal applications only).
    status_token: Mapped[str | None] = mapped_column(String(64), unique=True, index=True, nullable=True)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Imported rows can point at a resume link (a public Google Drive file) to download and parse.
    resume_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # Codes for things a person should look at, e.g. "instructions_in_resume", "resume_download_failed".
    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    match_score: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str] = mapped_column(String(20), default="applied", index=True)
    parsed_by: Mapped[str] = mapped_column(String(20), default="rules")
    resume_file: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resume_text: Mapped[str] = mapped_column(Text, default="")
    # Where the resume came from: "upload" (dragged onto the board) or "email" (email intake).
    source: Mapped[str] = mapped_column(String(20), default="upload", server_default="upload")
    # "pending" while a background worker parses the file, then "done" or "failed".
    parse_status: Mapped[str] = mapped_column(String(20), default="done", server_default="done")
    parse_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Embedding-based score next to the keyword score: does the resume *describe* each required
    # skill, even in other words? None when Gemini isn't configured or the call failed.
    semantic_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    semantic_matches: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # AI brief for interviewers, generated on demand and cached.
    ai_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_questions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    __table_args__ = (
        # The database is the final referee for duplicates: two workers parsing the same person at
        # the same moment can both pass the duplicate check in code, but only one row gets in.
        # (NULL emails don't collide, so candidates without an email are unaffected.)
        Index("uq_candidates_job_email", "job_id", "email", unique=True),
    )

    job: Mapped[Job] = relationship(back_populates="candidates")
    feedback: Mapped[list["Feedback"]] = relationship(back_populates="candidate", cascade="all, delete-orphan")
    events: Mapped[list["StageEvent"]] = relationship(back_populates="candidate", cascade="all, delete-orphan")
    interviewers: Mapped[list[User]] = relationship(secondary=candidate_interviewers, order_by=User.name)

    @property
    def has_resume_file(self) -> bool:
        return bool(self.resume_file)

    @property
    def has_brief(self) -> bool:
        return bool(self.ai_summary)

    @property
    def fit_score(self) -> int:
        """What the board ranks by: the AI fit score when there is one, else the keyword score.
        AI fit already includes skills listed by name, so blending the two would count those twice."""
        return self.semantic_score if self.semantic_score is not None else self.match_score

    @property
    def fit_source(self) -> str:
        return "ai" if self.semantic_score is not None else "keyword"

    @property
    def alerts(self) -> list[dict]:
        from .alerts import candidate_alerts

        return candidate_alerts(self)

    @property
    def reference(self) -> str:
        return f"HL-{self.job_id}-{self.id:04d}"

    @property
    def eligibility(self) -> dict:
        from .requirements import evaluate

        return evaluate(self.job.requirements if self.job else None, self)

    @property
    def feedback_author_ids(self) -> list[int]:
        return sorted({f.author_id for f in self.feedback})


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), index=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="feedback")
    author: Mapped[User] = relationship()


class StageEvent(Base):
    """Every stage change is logged, so the funnel and time-in-stage can be measured from day one."""

    __tablename__ = "stage_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("candidates.id"), index=True)
    from_stage: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_stage: Mapped[str] = mapped_column(String(20))
    changed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(40), nullable=True)  # set when to_stage == "rejected"
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    candidate: Mapped[Candidate] = relationship(back_populates="events")


class InboundEmail(Base):
    """One row per email received by the intake webhook. The unique message id makes the
    webhook idempotent: Mailgun retries on errors, and a retried email must not add candidates twice."""

    __tablename__ = "inbound_emails"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_id: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    sender: Mapped[str] = mapped_column(String(255), default="")
    subject: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(40), default="received")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
