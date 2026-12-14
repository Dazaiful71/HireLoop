from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings, read from environment variables (or a local .env file)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./hireloop.db"
    jwt_secret: str = "change-me-in-production"
    jwt_expire_minutes: int = 60 * 12
    upload_dir: str = "./uploads"
    max_upload_mb: int = 5
    # Optional: when set, resumes are parsed by Gemini; otherwise the rule-based parser is used.
    # The same key turns on the semantic match score and the AI candidate brief.
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.0-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    # Cosine similarity a resume line needs to count as evidence for a required skill.
    # Tune it with backend/eval before trusting the semantic score.
    semantic_threshold: float = 0.75
    cors_origins: str = "http://localhost:5173"

    # Optional: with Redis, parsing runs in a background worker (RQ) and live board events are
    # shared between API instances through pub/sub. Without it, everything runs in one process.
    redis_url: str | None = None

    # Optional: Mailgun "webhook signing key". Turns on email intake (jobs+<job id>@your-domain).
    mailgun_signing_key: str | None = None

    # Login cookie. Secure=True means browsers only send it over HTTPS (and to http://localhost,
    # which browsers treat as secure), never over plain HTTP to other hosts.
    cookie_secure: bool = True
    # A card still "Reading resume..." after this long most likely means no worker is running.
    worker_stuck_minutes: int = 5
    # Public demo: one-click demo accounts and sample data that is WIPED and re-created daily.
    # Only for a throwaway demo deployment, never a real workspace.
    demo_mode: bool = False
    # Applications per visitor address per 10 minutes. Generous: a whole campus can share one address.
    apply_limit_per_ip: int = 60

    # Optional: folder holding the built React app. Set in the single-image deploy (Dockerfile at
    # the repo root) so one service serves both the API and the frontend.
    static_dir: str | None = None

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, v: str) -> str:
        # Hosting providers (Render, Railway, Heroku) hand out "postgres://..." URLs; SQLAlchemy
        # needs the driver named explicitly to use psycopg 3.
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("gemini_api_key", "redis_url", "mailgun_signing_key", "static_dir")
    @classmethod
    def blank_means_unset(cls, v: str | None) -> str | None:
        # docker-compose passes unset variables as empty strings.
        return v or None


settings = Settings()
