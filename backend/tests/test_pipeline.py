from .conftest import upload


def test_upload_parses_resume_and_scores_match(client, admin, job):
    resp = upload(client, admin, job["id"])
    assert resp.status_code == 201, resp.text
    cand = resp.json()
    assert cand["name"] == "Priya Sharma"
    assert cand["stage"] == "applied"
    # Has python, fastapi, postgresql; missing kubernetes -> 3 of 4 required skills.
    assert cand["match_score"] == 75

    listed = client.get(f"/api/jobs/{job['id']}/candidates", headers=admin).json()
    assert [c["id"] for c in listed] == [cand["id"]]
    assert client.get("/api/jobs", headers=admin).json()[0]["candidate_count"] == 1


def test_bad_file_gives_clear_error(client, admin, job):
    resp = client.post(
        f"/api/jobs/{job['id']}/candidates",
        headers=admin,
        files={"file": ("cv.zip", b"PK\x03\x04", "application/zip")},
    )
    assert resp.status_code == 422
    assert "Unsupported file type" in resp.json()["detail"]


def test_recruiter_corrects_parsed_skills_and_score_updates(client, admin, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    resp = client.patch(
        f"/api/candidates/{cid}",
        headers=admin,
        json={"skills": ["Python", "FastAPI", "Kubernetes", "PostgreSQL"]},
    )
    assert resp.json()["match_score"] == 100


def test_stage_moves_feed_analytics(client, admin, job):
    a = upload(client, admin, job["id"]).json()["id"]
    b = upload(client, admin, job["id"], text="Rahul Verma\nrahul@example.com\nJava developer").json()["id"]

    for stage in ("screening", "interview", "offer", "hired"):
        assert client.post(f"/api/candidates/{a}/stage", headers=admin, json={"stage": stage}).status_code == 200
    client.post(f"/api/candidates/{b}/stage", headers=admin, json={"stage": "screening"})
    client.post(f"/api/candidates/{b}/stage", headers=admin, json={"stage": "rejected", "reason": "skills gap"})

    stats = client.get(f"/api/analytics/jobs/{job['id']}", headers=admin).json()
    funnel = {row["stage"]: row["count"] for row in stats["funnel"]}
    assert funnel == {"applied": 2, "screening": 2, "interview": 1, "offer": 1, "hired": 1}
    assert stats["current_by_stage"]["hired"] == 1 and stats["current_by_stage"]["rejected"] == 1
    assert stats["conversion_rate"] == 50.0
    assert stats["avg_days_to_hire"] is not None

    overview = client.get("/api/analytics/overview", headers=admin).json()
    assert overview["hired"] == 1 and overview["total_candidates"] == 2


def test_funnel_counts_skipped_stages(client, admin, job):
    """Found while testing the UI: applied -> interview showed 0 in screening but 1 in interview."""
    cid = upload(client, admin, job["id"]).json()["id"]
    client.post(f"/api/candidates/{cid}/stage", headers=admin, json={"stage": "interview"})
    funnel = client.get(f"/api/analytics/jobs/{job['id']}", headers=admin).json()["funnel"]
    counts = [row["count"] for row in funnel]
    assert counts == [1, 1, 1, 0, 0]
    assert counts == sorted(counts, reverse=True)  # a funnel never widens


def test_invalid_stage_rejected(client, admin, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    assert client.post(f"/api/candidates/{cid}/stage", headers=admin, json={"stage": "maybe"}).status_code == 422


def test_interviewer_can_give_feedback_but_not_move_stage(client, admin, interviewer, job):
    cid = upload(client, admin, job["id"]).json()["id"]
    assert client.post(f"/api/candidates/{cid}/stage", headers=interviewer, json={"stage": "offer"}).status_code == 403

    fb = client.post(f"/api/candidates/{cid}/feedback", headers=interviewer, json={"rating": 4, "comment": "Strong"})
    assert fb.status_code == 201 and fb.json()["author_name"] == "Ivan"
    detail = client.get(f"/api/candidates/{cid}", headers=admin).json()
    assert detail["feedback"][0]["rating"] == 4


def test_closed_job_rejects_uploads(client, admin, job):
    client.post(f"/api/jobs/{job['id']}/close", headers=admin)
    assert upload(client, admin, job["id"]).status_code == 400


def test_board_websocket_receives_live_updates(client, admin, job):
    token = admin["Authorization"].split()[1]
    with client.websocket_connect(f"/api/ws/jobs/{job['id']}?token={token}") as ws:
        assert ws.receive_json()["type"] == "presence"
        cid = upload(client, admin, job["id"]).json()["id"]
        added = ws.receive_json()
        assert added["type"] == "candidate_added" and added["candidate"]["id"] == cid

        client.post(f"/api/candidates/{cid}/stage", headers=admin, json={"stage": "interview"})
        moved = ws.receive_json()
        assert moved["type"] == "candidate_moved"
        assert moved["candidate"]["stage"] == "interview"
        assert moved["by"] == "Ada Admin"


def test_websocket_rejects_bad_token(client, job):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/ws/jobs/{job['id']}?token=nope") as ws:
            ws.receive_json()
