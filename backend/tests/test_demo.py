"""Public demo mode: sample workspace, one-click sign-in, protections, daily reset."""

from datetime import datetime, timedelta, timezone

import pytest

from app import demo
from app.config import settings
from app.db import SessionLocal
from app.models import Candidate, Job, User


@pytest.fixture
def demo_on(monkeypatch):
    monkeypatch.setattr(settings, "demo_mode", True)
    monkeypatch.setattr(demo, "start_background_resets", lambda: None)  # tests seed by hand
    with SessionLocal() as db:
        demo.seed(db)


def sign_in(client, role):
    resp = client.post("/api/auth/demo", json={"role": role}, headers={"X-HireLoop": "1"})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def by_name(client, headers, job_id):
    return {c["name"]: c for c in client.get(f"/api/jobs/{job_id}/candidates", headers=headers).json()}


def test_seed_builds_a_realistic_workspace(demo_on, client):
    with SessionLocal() as db:
        assert db.query(User).count() == 4
        assert db.query(Job).count() == 2
        assert db.query(Candidate).count() == len(demo.BACKEND) + len(demo.ANALYST) + len(demo.IMPORTED)

    rec = sign_in(client, "recruiter")
    jobs = {j["title"]: j for j in client.get("/api/jobs", headers=rec).json()}
    backend = jobs["Backend Engineer Intern"]
    cands = by_name(client, rec, backend["id"])

    stages = {c["stage"] for c in cands.values()}
    assert stages == {"applied", "screening", "interview", "offer", "hired", "rejected"}
    alerts = {name: [a["code"] for a in c["alerts"]] for name, c in cands.items()}
    assert "cgpa_mismatch" in alerts["Arjun Nair"]
    assert "instructions_in_resume" in alerts["Meera Iyer"]
    assert "no_resume" in alerts["Sneha Patil"]
    assert "resume_download_failed" in alerts["Farhan Shaikh"]
    assert cands["Kabir Singh"]["eligibility"]["status"] == "not_eligible"
    assert cands["Devansh Gupta"]["eligibility"]["status"] == "not_eligible"
    assert cands["Aditi Kulkarni"]["eligibility"]["status"] == "eligible"
    assert {"portal", "upload", "email", "import"} <= {c["source"] for c in cands.values()}

    stats = client.get(f"/api/analytics/jobs/{backend['id']}", headers=rec).json()
    assert stats["rejection_reasons"]  # history exists, so analytics aren't empty


def test_one_click_sign_in_for_each_role(demo_on, client):
    for role, (name, _email) in demo.ACCOUNTS.items():
        me = client.get("/api/auth/me", headers=sign_in(client, role)).json()
        assert me["role"] == role and me["name"] == name


def test_demo_info_points_candidates_at_an_open_job(demo_on, client):
    info = client.get("/api/demo").json()
    assert info["enabled"] and set(info["roles"]) == {"admin", "recruiter", "interviewer"}
    job = client.get(f"/api/public/jobs/{info['apply_job_id']}").json()
    assert job["accepting"]
    status = client.get(f"/api/public/status/{info['sample_status_token']}").json()
    assert status["job_title"] == "Backend Engineer Intern" and status["step"] == 3


def test_interviewer_has_interviews_waiting_for_feedback(demo_on, client):
    names = [i["candidate"]["name"] for i in client.get("/api/me/interviews", headers=sign_in(client, "interviewer")).json()]
    assert "Aditi Kulkarni" in names and "Priya Raman" not in names  # already gave Priya feedback


def test_demo_accounts_cannot_be_changed_but_new_teammates_can(demo_on, client):
    admin = sign_in(client, "admin")
    users = {u["email"]: u for u in client.get("/api/users", headers=admin).json()}
    rec_id = users[demo.ACCOUNTS["recruiter"][1]]["id"]
    assert client.patch(f"/api/users/{rec_id}", headers=admin, json={"active": False}).status_code == 403

    new = client.post("/api/users", headers=admin,
                      json={"email": "visitor@example.com", "name": "Visitor", "password": "secret123", "role": "interviewer"})
    assert new.status_code == 201
    assert client.patch(f"/api/users/{new.json()['id']}", headers=admin, json={"role": "recruiter"}).status_code == 200


def test_no_open_sign_up_in_demo(demo_on, client):
    resp = client.post("/api/auth/register", json={"email": "x@y.com", "name": "X", "password": "secret123"})
    assert resp.status_code == 403


def test_demo_resets_when_a_day_old(demo_on, client):
    with SessionLocal() as db:
        assert not demo.needs_reset(db)
        admin = db.query(User).filter(User.email == demo.ACCOUNTS["admin"][1]).one()
        admin.created_at = datetime.now(timezone.utc) - timedelta(hours=25)
        db.query(Candidate).filter(Candidate.name == "Zoya Khan").delete()  # a visitor deleted someone
        db.commit()
        assert demo.needs_reset(db)
    assert demo.reset_if_due() is True
    with SessionLocal() as db:
        assert db.query(Candidate).filter(Candidate.name == "Zoya Khan").count() == 1
        assert not demo.needs_reset(db)


def test_demo_endpoints_do_not_exist_outside_demo_mode(client):
    assert client.get("/api/demo").json() == {"enabled": False}
    assert client.post("/api/auth/demo", json={"role": "admin"}, headers={"X-HireLoop": "1"}).status_code == 404
