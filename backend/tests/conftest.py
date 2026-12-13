import os
import sys
import tempfile
from pathlib import Path

# Configure an isolated SQLite DB and upload dir *before* the app is imported.
_tmp = tempfile.mkdtemp(prefix="hireloop-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp) / 'test.db'}"
os.environ["UPLOAD_DIR"] = str(Path(_tmp) / "uploads")
os.environ["JWT_SECRET"] = "test-secret"
os.environ.pop("GEMINI_API_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import ratelimit  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

SAMPLE_RESUME = """﻿PRIYA SHARMA\r
priya.sharma@example.com | +91 98765 43210\r
Backend developer with 3 years of professional experience.\r
Skills: Python, FastAPI, PostgreSQL, Docker, React, Git\r
Good communicator, enjoys mentoring.\r
"""


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    ratelimit.reset()
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def auth_header(client: TestClient, email: str, password: str) -> dict:
    resp = client.post("/api/auth/login", data={"username": email, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


@pytest.fixture
def admin(client):
    client.post("/api/auth/register", json={"email": "admin@acme.io", "name": "Ada Admin", "password": "secret123"})
    return auth_header(client, "admin@acme.io", "secret123")


@pytest.fixture
def interviewer(client, admin):
    client.post(
        "/api/users",
        headers=admin,
        json={"email": "ivan@acme.io", "name": "Ivan", "password": "secret123", "role": "interviewer"},
    )
    return auth_header(client, "ivan@acme.io", "secret123")


@pytest.fixture
def job(client, admin):
    resp = client.post(
        "/api/jobs",
        headers=admin,
        json={"title": "Backend Engineer", "required_skills": ["Python", "FastAPI", "Kubernetes", "PostgreSQL"]},
    )
    assert resp.status_code == 201
    return resp.json()


def upload(client, headers, job_id, text=SAMPLE_RESUME, name="priya.txt"):
    return client.post(
        f"/api/jobs/{job_id}/candidates",
        headers=headers,
        files={"file": (name, text.encode("utf-8"), "text/plain")},
    )
