from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columns added after v1. `create_all` only creates missing *tables*, so an existing database
# would crash on the new columns; add them in place. (Small enough not to need Alembic yet.)
_ADDED_COLUMNS = {
    "users": {"active": "BOOLEAN NOT NULL DEFAULT TRUE"},
    "stage_events": {"reason": "VARCHAR(40)"},
    "candidates": {
        "source": "VARCHAR(20) NOT NULL DEFAULT 'upload'",
        "parse_status": "VARCHAR(20) NOT NULL DEFAULT 'done'",
        "parse_error": "TEXT",
        "semantic_score": "INTEGER",
        "semantic_matches": "JSON",
        "ai_summary": "TEXT",
        "ai_questions": "JSON",
        "cgpa": "FLOAT",
        "graduation_year": "INTEGER",
        "typed_cgpa": "FLOAT",
        "typed_graduation_year": "INTEGER",
        "typed_must_haves": "JSON",
        "status_token": "VARCHAR(64)",
        "consent_at": "TIMESTAMP",
        "resume_url": "VARCHAR(500)",
        "warnings": "JSON",
    },
    "jobs": {
        "requirements": "JSON",
        "description": "TEXT NOT NULL DEFAULT ''",
        "accepting_applications": "BOOLEAN NOT NULL DEFAULT TRUE",
    },
}

# Indexes added after a table already existed. Created only if missing; if old data breaks a unique
# index (two candidates with the same email on one job), startup logs it instead of failing.
_ADDED_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_candidates_job_email ON candidates (job_id, email)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_candidates_status_token ON candidates (status_token)",
]


def upgrade_schema() -> None:
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    with engine.begin() as conn:
        for table, columns in _ADDED_COLUMNS.items():
            if not inspector.has_table(table):
                continue
            existing = {c["name"] for c in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
    for statement in _ADDED_INDEXES:
        try:
            with engine.begin() as conn:
                conn.execute(text(statement))
        except Exception as exc:  # e.g. existing duplicates block a unique index
            import logging

            logging.getLogger(__name__).warning("Could not create index (%s): %s", statement, exc)
