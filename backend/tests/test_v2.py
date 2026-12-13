"""v2: background parsing queue, Redis pub/sub events, email intake webhook, semantic match score
and the AI candidate brief. External services (Redis, Mailgun, Gemini) are replaced by fakes."""

import hashlib
import hmac
import json
import time
from pathlib import Path

import pytest

from app import events, ingest, tasks
from app.config import Settings, settings
from app.models import Candidate, StageEvent
from app.parsing import semantic
from app.parsing.insights import Brief

from .conftest import SAMPLE_RESUME, upload


@pytest.fixture
def published(monkeypatch):
    """Capture board events instead of sending them through Redis."""
    sent = []

    async def fake_publish(job_id, event):
        sent.append((job_id, event))

    monkeypatch.setattr(events, "publish", fake_publish)
    return sent


@pytest.fixture
def queue_mode(monkeypatch, published):
    """Pretend Redis is configured; record what would be queued for the worker."""
    queued = []
    monkeypatch.setattr(settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(ingest, "enqueue_parsing", lambda cid: queued.append(cid))
    return queued


def _db_candidate(cid):
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        return db.get(Candidate, cid)
    finally:
        db.close()


# --- background parsing queue -------------------------------------------------------------


def test_queued_upload_returns_pending_card_immediately(client, admin, job, queue_mode, published):
    resp = upload(client, admin, job["id"])
    assert resp.status_code == 202, resp.text
    cand = resp.json()
    assert cand["parse_status"] == "pending" and cand["name"] == "priya"
    assert queue_mode == [cand["id"]]
    assert published[0][1]["type"] == "candidate_added"


def test_worker_fills_in_the_pending_card(client, admin, job, queue_mode):
    cid = upload(client, admin, job["id"]).json()["id"]
    sent = []
    assert tasks.process_candidate(cid, publish=lambda j, e: sent.append(e)) == "done"

    cand = client.get(f"/api/candidates/{cid}", headers=admin).json()
    assert cand["name"] == "Priya Sharma" and cand["match_score"] == 75
    assert cand["parse_status"] == "done" and cand["parsed_by"] == "rules"
    assert sent[0]["type"] == "candidate_updated" and sent[0]["candidate"]["name"] == "Priya Sharma"
    # Retried jobs must not parse twice.
    assert tasks.process_candidate(cid, publish=lambda j, e: sent.append(e)) == "skipped"
    assert len(sent) == 1


def test_worker_removes_duplicates_found_after_parsing(client, admin, job, published, monkeypatch):
    assert upload(client, admin, job["id"]).status_code == 201  # inline, before Redis is "on"
    monkeypatch.setattr(settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(ingest, "enqueue_parsing", lambda cid: None)
    second = upload(client, admin, job["id"], name="priya-again.txt").json()
    stored = Path(settings.upload_dir) / _db_candidate(second["id"]).resume_file

    sent = []
    assert tasks.process_candidate(second["id"], publish=lambda j, e: sent.append(e)) == "duplicate"
    assert _db_candidate(second["id"]) is None and not stored.exists()
    assert sent[0]["type"] == "upload_rejected" and "already on this board" in sent[0]["detail"]


def test_worker_marks_unreadable_files_failed(client, admin, job, queue_mode):
    resp = client.post(
        f"/api/jobs/{job['id']}/candidates",
        headers=admin,
        files={"file": ("scan.pdf", b"%PDF-1.4 not really a pdf", "application/pdf")},
    )
    cid = resp.json()["id"]
    assert tasks.process_candidate(cid, publish=lambda j, e: None) == "failed"
    cand = _db_candidate(cid)
    assert cand.parse_status == "failed" and cand.parse_error


def test_unsupported_file_rejected_before_queueing(client, admin, job, queue_mode):
    resp = client.post(
        f"/api/jobs/{job['id']}/candidates", headers=admin, files={"file": ("cv.zip", b"PK", "application/zip")}
    )
    assert resp.status_code == 422 and queue_mode == []


def test_card_says_so_when_the_queue_is_down(client, admin, job, published, monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "redis://fake:6379/0")

    def down(_cid):
        raise ConnectionError("redis down")

    monkeypatch.setattr(ingest, "enqueue_parsing", down)
    cand = upload(client, admin, job["id"]).json()
    assert cand["parse_status"] == "failed" and "queue is unavailable" in cand["parse_error"]


# --- Redis pub/sub dispatch ----------------------------------------------------------------


def test_events_from_redis_reach_local_viewers(monkeypatch):
    import asyncio

    from app.realtime import hub

    seen = []

    async def fake_broadcast(job_id, event):
        seen.append(("broadcast", job_id, event["type"]))

    async def fake_disconnect(user_id):
        seen.append(("disconnect", user_id))

    monkeypatch.setattr(hub, "broadcast", fake_broadcast)
    monkeypatch.setattr(hub, "disconnect_user", fake_disconnect)

    async def run():
        await events.dispatch(json.dumps({"job_id": 7, "event": {"type": "candidate_moved"}}))
        await events.dispatch(json.dumps({"job_id": None, "event": {"type": "_disconnect_user", "user_id": 3}}))
        await events.dispatch(b"not json")  # ignored, doesn't kill the listener

    asyncio.run(run())
    assert seen == [("broadcast", 7, "candidate_moved"), ("disconnect", 3)]


# --- email intake webhook ------------------------------------------------------------------

KEY = "test-signing-key"


def _signed(timestamp=None, token="tok-1"):
    ts = str(int(timestamp if timestamp is not None else time.time()))
    sig = hmac.new(KEY.encode(), f"{ts}{token}".encode(), hashlib.sha256).hexdigest()
    return {"timestamp": ts, "token": token, "signature": sig}


def _email(client, job_id, message_id="<m1@mail>", files=None, token="tok-1", **overrides):
    data = {
        "recipient": f"jobs+{job_id}@hire.example.com",
        "sender": "priya.sharma@example.com",
        "subject": "Application: Backend Engineer",
        "Message-Id": message_id,
        **_signed(token=token),
        **overrides,
    }
    if files is None:
        files = [("attachment-1", ("priya.txt", SAMPLE_RESUME.encode(), "text/plain"))]
    return client.post("/api/webhooks/mailgun/inbound", data=data, files=files or None)


@pytest.fixture
def email_on(monkeypatch):
    monkeypatch.setattr(settings, "mailgun_signing_key", KEY)


def test_email_intake_is_off_until_configured(client, job):
    assert _email(client, job["id"]).status_code == 503


def test_email_with_resume_creates_candidate(client, admin, job, email_on):
    resp = _email(client, job["id"])
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "processed"
    cands = client.get(f"/api/jobs/{job['id']}/candidates", headers=admin).json()
    assert len(cands) == 1 and cands[0]["source"] == "email" and cands[0]["name"] == "Priya Sharma"

    from app.db import SessionLocal

    db = SessionLocal()
    event = db.query(StageEvent).filter_by(candidate_id=cands[0]["id"]).one()
    db.close()
    assert event.to_stage == "applied" and event.changed_by is None  # nobody on the team added it


def test_retried_email_is_not_processed_twice(client, admin, job, email_on):
    assert _email(client, job["id"]).json()["status"] == "processed"
    again = _email(client, job["id"], token="tok-2")  # Mailgun retry: new signature, same Message-Id
    assert again.status_code == 200 and again.json()["status"] == "duplicate"
    assert len(client.get(f"/api/jobs/{job['id']}/candidates", headers=admin).json()) == 1


@pytest.mark.parametrize("bad", ["signature", "stale"])
def test_unsigned_or_old_requests_are_refused(client, job, email_on, bad):
    overrides = {"signature": "0" * 64} if bad == "signature" else _signed(timestamp=time.time() - 3600)
    assert _email(client, job["id"], **overrides).status_code == 401


def test_email_to_unknown_or_closed_job_is_not_retried(client, admin, job, email_on):
    assert _email(client, 999).status_code == 406
    client.post(f"/api/jobs/{job['id']}/close", headers=admin)
    assert _email(client, job["id"], message_id="<m2@mail>").status_code == 406


def test_email_without_attachment(client, job, email_on):
    resp = _email(client, job["id"], files=[])
    assert resp.status_code == 200 and resp.json()["status"] == "no_attachment"


def test_one_bad_attachment_does_not_drop_the_others(client, admin, job, email_on):
    files = [
        ("attachment-1", ("cover-letter.docx", b"PK\x03\x04", "application/octet-stream")),
        ("attachment-2", ("priya.txt", SAMPLE_RESUME.encode(), "text/plain")),
    ]
    results = _email(client, job["id"], files=files).json()["results"]
    assert "Unsupported file type" in results[0]["error"]
    assert "candidate_id" in results[1]
    assert len(client.get(f"/api/jobs/{job['id']}/candidates", headers=admin).json()) == 1


# --- semantic match score ------------------------------------------------------------------


def _fake_embed(texts):
    """Three made-up 'meaning' directions: APIs, Kubernetes, everything else."""
    vectors = []
    for t in texts:
        low = t.lower()
        if "api" in low:
            vectors.append([1.0, 0.0, 0.0])
        elif "kubernetes" in low:
            vectors.append([0.0, 0.0, 1.0])
        else:
            vectors.append([0.0, 1.0, 0.0])
    return vectors


def test_semantic_score_credits_skills_described_in_other_words(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")
    monkeypatch.setattr(semantic.gemini, "embed", _fake_embed)
    text = "Jane Doe\nBuilt APIs with Flask for a payments startup\nEnjoys hiking and photography"
    score, evidence = semantic.semantic_match(text, ["python"], ["Python", "REST API", "Kubernetes"])
    by_skill = {e["skill"]: e for e in evidence}
    assert by_skill["python"]["evidence"] == "Listed by name"
    assert by_skill["rest api"]["matched"] and "Flask" in by_skill["rest api"]["evidence"]
    assert not by_skill["kubernetes"]["matched"]
    assert score == 67  # 2 of 3; the keyword score would be 33


def test_semantic_score_is_optional(monkeypatch):
    assert semantic.semantic_match("Jane\nPython dev", [], ["Python"]) == (None, None)  # no API key
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")

    def boom(_texts):
        raise ConnectionError("quota exceeded")

    monkeypatch.setattr(semantic.gemini, "embed", boom)
    assert semantic.semantic_match("Jane\nBuilt REST services daily", [], ["REST API"]) == (None, None)


# --- AI candidate brief --------------------------------------------------------------------


def test_brief_needs_an_api_key(client, admin, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    assert client.post(f"/api/candidates/{cid}/brief", headers=admin).status_code == 503


def test_brief_is_generated_once_and_cached(client, admin, interviewer, job, monkeypatch):
    import app.routers.candidates as candidates

    cid = upload(client, admin, job["id"]).json()["id"]
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")
    calls = []

    def fake_brief(title, required, missing, years, text):
        calls.append(missing)
        return Brief(summary="Backend dev, 3 years.", questions=["How would you deploy this on Kubernetes?"])

    monkeypatch.setattr(candidates, "generate_brief", fake_brief)
    first = client.post(f"/api/candidates/{cid}/brief", headers=interviewer)
    assert first.status_code == 200 and first.json()["questions"]
    assert calls == [["kubernetes"]]  # the prompt is told about the skill gap

    assert client.post(f"/api/candidates/{cid}/brief", headers=admin).status_code == 200
    assert len(calls) == 1  # cached
    client.post(f"/api/candidates/{cid}/brief?refresh=true", headers=admin)
    assert len(calls) == 2

    detail = client.get(f"/api/candidates/{cid}", headers=admin).json()
    assert detail["ai_summary"] == "Backend dev, 3 years." and detail["has_brief"] is True


def test_brief_failure_is_reported_not_invented(client, admin, job, monkeypatch):
    import app.routers.candidates as candidates

    cid = upload(client, admin, job["id"]).json()["id"]
    monkeypatch.setattr(settings, "gemini_api_key", "fake-key")

    def boom(*_args):
        raise ValueError("invalid JSON from model")

    monkeypatch.setattr(candidates, "generate_brief", boom)
    assert client.post(f"/api/candidates/{cid}/brief", headers=admin).status_code == 502
    assert client.get(f"/api/candidates/{cid}", headers=admin).json()["ai_summary"] is None


def test_brief_validation_trims_to_five_questions():
    brief = Brief(summary=" ok ", questions=["a", " ", "b", "c", "d", "e", "f"])
    assert brief.summary == "ok" and brief.questions == ["a", "b", "c", "d", "e"]


# --- deployment config ---------------------------------------------------------------------


def test_hosted_postgres_urls_use_psycopg_driver():
    url = Settings(database_url="postgres://u:p@host:5432/db").database_url
    assert url == "postgresql+psycopg://u:p@host:5432/db"
    assert Settings(database_url="sqlite:///x.db").database_url == "sqlite:///x.db"
