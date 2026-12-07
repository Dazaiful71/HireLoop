"""Duplicate detection, skill aliases, original resume files, rejection reasons, interviewer
assignment with blind feedback, team management, and non-blocking uploads."""

import asyncio

import pytest
from starlette.websockets import WebSocketDisconnect

from .conftest import auth_header, upload

RAHUL = "Rahul Verma\nrahul@example.com\n+91 91234 56789\nJava developer"


def make_user(client, admin, email, role, name=None):
    body = {"email": email, "name": name or email.split("@")[0].title(), "password": "secret123", "role": role}
    resp = client.post("/api/users", headers=admin, json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


# --- uploads -------------------------------------------------------------------------------


def test_parsing_runs_off_the_event_loop(client, admin, job, monkeypatch):
    """Slow OCR/LLM work used to run on the event loop and freeze every live board."""
    import app.routers.candidates as candidates

    real_parse = candidates.parse_resume
    seen = {}

    def spy(text):
        try:
            asyncio.get_running_loop()
            seen["on_loop"] = True
        except RuntimeError:
            seen["on_loop"] = False
        return real_parse(text)

    monkeypatch.setattr(candidates, "parse_resume", spy)
    assert upload(client, admin, job["id"]).status_code == 201
    assert seen == {"on_loop": False}


def test_duplicate_candidate_rejected_by_email(client, admin, job):
    assert upload(client, admin, job["id"]).status_code == 201
    again = upload(client, admin, job["id"], name="priya-v2.txt")
    assert again.status_code == 409
    assert "Priya Sharma is already on this board" in again.json()["detail"]
    assert len(client.get(f"/api/jobs/{job['id']}/candidates", headers=admin).json()) == 1


def test_duplicate_detected_by_phone_despite_formatting(client, admin, job):
    assert upload(client, admin, job["id"], text=RAHUL).status_code == 201
    other_email = "Rahul V.\nrahul.v@gmail.com\n09123456789\nJava, Spring Boot"
    resp = upload(client, admin, job["id"], text=other_email)
    assert resp.status_code == 409 and "same phone number" in resp.json()["detail"]


def test_same_person_can_apply_to_different_jobs(client, admin, job):
    other = client.post("/api/jobs", headers=admin, json={"title": "Data Engineer"}).json()
    assert upload(client, admin, job["id"]).status_code == 201
    assert upload(client, admin, other["id"]).status_code == 201


# --- skill aliases -------------------------------------------------------------------------


def test_skill_aliases_count_towards_the_match(client, admin):
    job = client.post(
        "/api/jobs", headers=admin, json={"title": "Full stack", "required_skills": ["PostgreSQL", "Kubernetes", "ReactJS"]}
    ).json()
    assert job["required_skills"] == ["postgresql", "kubernetes", "react"]
    text = "Meera Nair\nmeera@example.com\nBuilt services on Postgres, deployed with K8s, UI in React.js"
    cand = upload(client, admin, job["id"], text=text).json()
    assert {"postgresql", "kubernetes", "react"} <= set(cand["skills"])
    assert cand["match_score"] == 100


def test_edited_skills_are_normalised(client, admin, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    resp = client.patch(f"/api/candidates/{cid}", headers=admin, json={"skills": ["Postgres", "k8s", "py"]})
    assert resp.json()["skills"] == ["postgresql", "kubernetes", "py"]


def test_short_aliases_are_not_guessed_from_free_text():
    from app.parsing.parser import parse_with_rules

    skills = parse_with_rules("Asha Rao\nasha@x.io\nI rest on weekends and the node is ready").skills
    assert "rest api" not in skills and "node.js" not in skills


# --- original resume file ------------------------------------------------------------------


def test_original_resume_can_be_opened_by_signed_in_users(client, admin, interviewer, job):
    cand = upload(client, admin, job["id"]).json()
    assert cand["has_resume_file"] is True
    resp = client.get(f"/api/candidates/{cand['id']}/resume", headers=interviewer)
    assert resp.status_code == 200
    assert "PRIYA SHARMA" in resp.content.decode("utf-8")
    assert resp.headers["content-disposition"].startswith("inline")
    assert client.get(f"/api/candidates/{cand['id']}/resume").status_code == 401


# --- rejection reasons ---------------------------------------------------------------------


def test_rejecting_requires_a_reason_and_feeds_analytics(client, admin, job):
    a = upload(client, admin, job["id"]).json()["id"]
    b = upload(client, admin, job["id"], text=RAHUL).json()["id"]

    assert client.post(f"/api/candidates/{a}/stage", headers=admin, json={"stage": "rejected"}).status_code == 422
    bad = client.post(f"/api/candidates/{a}/stage", headers=admin, json={"stage": "rejected", "reason": "vibes"})
    assert bad.status_code == 422

    client.post(f"/api/candidates/{a}/stage", headers=admin, json={"stage": "interview"})
    client.post(f"/api/candidates/{a}/stage", headers=admin, json={"stage": "rejected", "reason": "failed interview"})
    client.post(f"/api/candidates/{b}/stage", headers=admin, json={"stage": "rejected", "reason": "skills gap"})

    assert client.get(f"/api/candidates/{a}", headers=admin).json()["rejection_reason"] == "failed interview"
    stats = client.get(f"/api/analytics/jobs/{job['id']}", headers=admin).json()
    assert stats["rejection_reasons"] == {"failed interview": 1, "skills gap": 1}
    assert stats["rejected_from_stage"] == {"interview": 1, "applied": 1}


def test_reason_is_ignored_for_other_stages(client, admin, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    resp = client.post(f"/api/candidates/{cid}/stage", headers=admin, json={"stage": "screening", "reason": "other"})
    assert resp.status_code == 200


# --- interviewer assignment and blind feedback ---------------------------------------------


def test_assigned_interviewer_sees_pending_interviews_and_blind_feedback(client, admin, job):
    ivan = make_user(client, admin, "ivan@acme.io", "interviewer", "Ivan")
    ivan_h = auth_header(client, "ivan@acme.io", "secret123")
    cid = upload(client, admin, job["id"]).json()["id"]

    resp = client.put(f"/api/candidates/{cid}/interviewers", headers=admin, json={"user_ids": [ivan["id"]]})
    assert resp.status_code == 200 and resp.json()["interviewers"] == [{"id": ivan["id"], "name": "Ivan"}]

    mine = client.get("/api/me/interviews", headers=ivan_h).json()
    assert [m["candidate"]["id"] for m in mine] == [cid] and mine[0]["job_title"] == "Backend Engineer"

    client.post(f"/api/candidates/{cid}/feedback", headers=admin, json={"rating": 2, "comment": "Weak on SQL"})
    hidden = client.get(f"/api/candidates/{cid}", headers=ivan_h).json()
    assert hidden["feedback"] == [] and hidden["feedback_hidden"] == 1
    # Recruiters/admins who aren't assigned still see everything: they make the decision.
    assert len(client.get(f"/api/candidates/{cid}", headers=admin).json()["feedback"]) == 1

    assert client.get("/api/analytics/overview", headers=admin).json()["feedback_pending"] == 1
    client.post(f"/api/candidates/{cid}/feedback", headers=ivan_h, json={"rating": 4, "comment": "Strong"})
    shown = client.get(f"/api/candidates/{cid}", headers=ivan_h).json()
    assert len(shown["feedback"]) == 2 and shown["feedback_hidden"] == 0
    assert client.get("/api/me/interviews", headers=ivan_h).json() == []
    assert client.get("/api/analytics/overview", headers=admin).json()["feedback_pending"] == 0


def test_cannot_assign_missing_or_deactivated_users(client, admin, job):
    gone = make_user(client, admin, "gone@acme.io", "interviewer")
    client.patch(f"/api/users/{gone['id']}", headers=admin, json={"active": False})
    cid = upload(client, admin, job["id"]).json()["id"]
    for ids in ([gone["id"]], [999]):
        assert client.put(f"/api/candidates/{cid}/interviewers", headers=admin, json={"user_ids": ids}).status_code == 400


def test_interviewer_cannot_assign(client, admin, interviewer, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    assert client.put(f"/api/candidates/{cid}/interviewers", headers=interviewer, json={"user_ids": []}).status_code == 403


# --- team management -----------------------------------------------------------------------


def test_deactivated_user_is_locked_out_immediately(client, admin, job):
    rita = make_user(client, admin, "rita@acme.io", "recruiter")
    rita_h = auth_header(client, "rita@acme.io", "secret123")
    assert client.get("/api/jobs", headers=rita_h).status_code == 200

    resp = client.patch(f"/api/users/{rita['id']}", headers=admin, json={"active": False})
    assert resp.status_code == 200 and resp.json()["active"] is False
    assert client.get("/api/jobs", headers=rita_h).status_code == 401  # existing token stops working
    login = client.post("/api/auth/login", data={"username": "rita@acme.io", "password": "secret123"})
    assert login.status_code == 403

    client.patch(f"/api/users/{rita['id']}", headers=admin, json={"active": True})
    assert client.get("/api/jobs", headers=auth_header(client, "rita@acme.io", "secret123")).status_code == 200


def test_deactivation_closes_open_boards(client, admin, job):
    make_user(client, admin, "ivan@acme.io", "interviewer")
    ivan_h = auth_header(client, "ivan@acme.io", "secret123")
    ivan_id = client.get("/api/auth/me", headers=ivan_h).json()["id"]
    token = ivan_h["Authorization"].split()[1]
    with client.websocket_connect(f"/api/ws/jobs/{job['id']}?token={token}") as ws:
        assert ws.receive_json()["type"] == "presence"
        client.patch(f"/api/users/{ivan_id}", headers=admin, json={"active": False})
        with pytest.raises(WebSocketDisconnect):
            while True:
                ws.receive_json()


def test_role_change_takes_effect_on_existing_token(client, admin):
    rita = make_user(client, admin, "rita@acme.io", "recruiter")
    rita_h = auth_header(client, "rita@acme.io", "secret123")
    client.patch(f"/api/users/{rita['id']}", headers=admin, json={"role": "interviewer"})
    assert client.post("/api/jobs", headers=rita_h, json={"title": "X"}).status_code == 403


def test_admins_cannot_lock_themselves_out(client, admin, interviewer):
    me = client.get("/api/auth/me", headers=admin).json()
    assert client.patch(f"/api/users/{me['id']}", headers=admin, json={"active": False}).status_code == 400
    assert client.patch(f"/api/users/{me['id']}", headers=admin, json={"role": "recruiter"}).status_code == 400
    assert client.patch(f"/api/users/{me['id']}", headers=interviewer, json={"active": False}).status_code == 403


def test_recruiter_gets_names_only_team_list(client, admin):
    make_user(client, admin, "rita@acme.io", "recruiter", "Rita")
    rita_h = auth_header(client, "rita@acme.io", "secret123")
    team = client.get("/api/team", headers=rita_h).json()
    assert {"id", "name"} == set(team[0]) and {t["name"] for t in team} == {"Ada Admin", "Rita"}
    assert client.get("/api/users", headers=rita_h).status_code == 403


# --- schema upgrade for existing databases -------------------------------------------------


def test_existing_database_gets_new_columns():
    from sqlalchemy import inspect, text

    from app.db import engine, upgrade_schema

    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE stage_events DROP COLUMN reason"))
        conn.execute(text("ALTER TABLE users DROP COLUMN active"))
    upgrade_schema()
    insp = inspect(engine)
    assert "reason" in {c["name"] for c in insp.get_columns("stage_events")}
    assert "active" in {c["name"] for c in insp.get_columns("users")}
    upgrade_schema()  # running again is a no-op
