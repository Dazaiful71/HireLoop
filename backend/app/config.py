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
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.0-flash"
    cors_origins: str = "http://localhost:5173"


settings = Settings()
