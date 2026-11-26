from .conftest import auth_header


def test_first_user_becomes_admin_and_signup_then_closes(client):
    assert client.get("/api/auth/setup").json() == {"needs_setup": True}
    resp = client.post("/api/auth/register", json={"email": "a@acme.io", "name": "A", "password": "secret123"})
    assert resp.status_code == 201 and resp.json()["role"] == "admin"

    again = client.post("/api/auth/register", json={"email": "b@acme.io", "name": "B", "password": "secret123"})
    assert again.status_code == 403
    assert client.get("/api/auth/setup").json() == {"needs_setup": False}


def test_passwords_are_hashed_and_checked(client, admin):
    from app.db import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        stored = db.query(User).one().password_hash
    assert stored.startswith("$2") and "secret123" not in stored

    bad = client.post("/api/auth/login", data={"username": "admin@acme.io", "password": "wrong-pass"})
    assert bad.status_code == 401


def test_requests_without_token_are_rejected(client):
    assert client.get("/api/jobs").status_code == 401
    assert client.get("/api/jobs", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_me_returns_current_user(client, admin):
    assert client.get("/api/auth/me", headers=admin).json()["email"] == "admin@acme.io"


def test_interviewer_cannot_create_jobs_or_invite(client, interviewer):
    assert client.post("/api/jobs", headers=interviewer, json={"title": "X"}).status_code == 403
    invite = {"email": "z@acme.io", "name": "Z", "password": "secret123", "role": "admin"}
    assert client.post("/api/users", headers=interviewer, json=invite).status_code == 403


def test_duplicate_email_rejected(client, admin):
    body = {"email": "admin@acme.io", "name": "Dup", "password": "secret123", "role": "recruiter"}
    assert client.post("/api/users", headers=admin, json=body).status_code == 409


def test_invited_user_can_log_in(client, admin):
    body = {"email": "rita@acme.io", "name": "Rita", "password": "secret123", "role": "recruiter"}
    assert client.post("/api/users", headers=admin, json=body).status_code == 201
    headers = auth_header(client, "rita@acme.io", "secret123")
    assert client.get("/api/auth/me", headers=headers).json()["role"] == "recruiter"
