"""Kit API and scheduling: an interview for a job needs an approved kit, the right person approves
it, and every scheduled interview keeps its own frozen copy."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import app
from app.services import hiring_store
from app.services.database import db

PASSWORD = "Test-only-password-123"


@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _job_with_application(client, headers, hiring_manager: dict | None = None) -> tuple[str, str]:
    r = client.post("/api/jobs", headers=headers, json={
        "title": "Backend Engineer", "description": "Build and run the payments API in Python and Postgres.",
        "requirements": "- 3+ years building APIs\n- SQL performance tuning"})
    assert r.status_code == 200, r.text
    job_id = r.json()["job"]["id"]
    if hiring_manager:
        hiring_store.update("jobs", job_id, {"hiring_manager": hiring_manager})
    db._in_memory["candidates"] = [{"id": "cand-9", "name": "Asha Rao", "email": "asha@example.com"}]
    hiring_store.insert("applications", {"id": "app-9", "job_id": job_id, "candidate_id": "cand-9", "name": "Asha Rao",
                                         "email": "asha@example.com", "status": "shortlisted"})
    return job_id, "app-9"


def _schedule(client, headers, application_id: str):
    slot = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    return client.post("/api/interviews/schedule", headers=headers, json={
        "candidate_id": "cand-9", "slot_iso": slot, "duration_minutes": 30, "application_id": application_id,
        "send_invite": False})


def test_scheduling_needs_an_approved_kit_and_freezes_it(client):
    recruiter = _login(client, "recruiter@talentops.local")
    job_id, app_id = _job_with_application(client, recruiter)

    assert client.get(f"/api/jobs/{job_id}/kit", headers=recruiter).json()["kit"] is None
    blocked = _schedule(client, recruiter, app_id)
    assert blocked.status_code == 422 and "hasn't been approved" in blocked.json()["detail"]

    drafted = client.post(f"/api/jobs/{job_id}/kit/draft", headers=recruiter, json={"source": "general"}).json()
    assert drafted["kit"]["status"] == "draft" and drafted["can_approve"] is True     # no hiring manager on this job
    approved = client.post(f"/api/jobs/{job_id}/kit/approve", headers=recruiter,
                           json={"content_hash": drafted["kit"]["content_hash"]}).json()["kit"]
    assert approved["status"] == "approved"

    r = _schedule(client, recruiter, app_id)
    assert r.status_code == 200, r.text
    room = db._in_memory["interview_rooms"][-1]
    assert room["metadata"]["kit"]["hash"] == approved["approved_hash"]
    assert room["metadata"]["template"] == "qa" and r.json()["interview"]["template"] == "qa"

    assert room["metadata"]["job_id"] == job_id

    # A later edit makes v2 a draft; new interviews keep using approved v1 until v2 is approved.
    kit = approved
    edited = {"competencies": kit["competencies"], "questions": kit["questions"][:-1], "settings": kit["settings"]}
    saved = client.put(f"/api/jobs/{job_id}/kit", headers=recruiter, json=edited).json()["kit"]
    assert (saved["version"], saved["status"], saved["approved_version"]) == (2, "draft", 1)
    assert _schedule(client, recruiter, app_id).status_code == 200
    assert db._in_memory["interview_rooms"][-1]["metadata"]["kit"]["version"] == 1

    job = client.get(f"/api/jobs/{job_id}", headers=recruiter).json()["job"]
    assert job["kit"]["status"] == "draft" and job["kit"]["approved_version"] == 1


def test_interview_formats_list_what_can_run_and_scheduling_checks_it(client, monkeypatch):
    recruiter = _login(client, "recruiter@talentops.local")
    formats = {f["id"]: f for f in client.get("/api/interviews/formats?duration=45", headers=recruiter).json()["formats"]}
    assert formats["qa"]["available"] and [s["minutes"] for s in formats["qa"]["stages"]] == [43, 2]
    assert formats["screen_30"]["available"] and formats["demo_15"]["available"]
    assert formats["standard_60"]["available"] and formats["standard_60"]["missing"] == []
    assert "practice" not in formats and "coding_30" not in formats                    # internal; retired
    job_id, app_id = _job_with_application(client, recruiter)
    drafted = client.post(f"/api/jobs/{job_id}/kit/draft", headers=recruiter, json={"source": "general"}).json()
    client.post(f"/api/jobs/{job_id}/kit/approve", headers=recruiter, json={"content_hash": drafted["kit"]["content_hash"]})
    slot = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    body = {"candidate_id": "cand-9", "slot_iso": slot, "duration_minutes": 30, "application_id": app_id, "send_invite": False}
    from app.workspace import tasks
    monkeypatch.setattr(tasks, "read_questions", lambda task_id: [])       # a task without enough Read questions
    blocked = client.post("/api/interviews/schedule", headers=recruiter, json={**body, "template": "standard_60"})
    assert blocked.status_code == 422 and "the Read stage" in blocked.json()["detail"]
    monkeypatch.undo()
    scheduled = client.post("/api/interviews/schedule", headers=recruiter, json={**body, "template": "standard_60"})
    assert scheduled.status_code == 200, scheduled.text
    room = db._in_memory["interview_rooms"][-1]
    assert room["metadata"]["template"] == "standard_60"
    lobby = client.get(f"/api/rooms/{room['room_id']}/public").json()          # the lobby: Fix's rules, then Build's
    assert lobby["ai_rules"]["mode"] == "pair" and lobby["ai_rules"]["build"]["plan_gate"] is True
    internal = client.post("/api/interviews/schedule", headers=recruiter, json={**body, "template": "practice"})
    assert internal.status_code == 422
    assert client.post("/api/interviews/schedule", headers=recruiter, json={**body, "template": "nope"}).status_code == 422


def test_hiring_manager_approves_when_the_job_has_one(client):
    recruiter = _login(client, "recruiter@talentops.local")
    manager = _login(client, "manager@talentops.local")
    job_id, _ = _job_with_application(client, recruiter,
                                      hiring_manager={"email": "manager@talentops.local", "name": "Morgan Manager"})
    drafted = client.post(f"/api/jobs/{job_id}/kit/draft", headers=recruiter, json={"source": "general"}).json()
    assert drafted["can_approve"] is False and drafted["approver"]["name"] == "Morgan Manager"
    denied = client.post(f"/api/jobs/{job_id}/kit/approve", headers=recruiter, json={})
    assert denied.status_code == 403 and "Morgan Manager" in denied.json()["detail"]
    ok = client.post(f"/api/jobs/{job_id}/kit/approve", headers=manager, json={"content_hash": drafted["kit"]["content_hash"]})
    assert ok.status_code == 200 and ok.json()["kit"]["approved_by"]["role"] == "hiring_manager"


def test_invalid_edits_are_rejected_with_a_clear_message(client):
    recruiter = _login(client, "recruiter@talentops.local")
    job_id, _ = _job_with_application(client, recruiter)
    kit = client.post(f"/api/jobs/{job_id}/kit/draft", headers=recruiter, json={"source": "general"}).json()["kit"]
    kit["competencies"][0]["anchors"]["2"] = ""
    r = client.put(f"/api/jobs/{job_id}/kit", headers=recruiter,
                   json={"competencies": kit["competencies"], "questions": kit["questions"], "settings": kit["settings"]})
    assert r.status_code == 422 and "rating level" in r.json()["detail"]


def test_ai_draft_needs_a_job_description(client):
    recruiter = _login(client, "recruiter@talentops.local")
    r = client.post("/api/jobs", headers=recruiter, json={"title": "Designer"})
    job_id = r.json()["job"]["id"]
    r = client.post(f"/api/jobs/{job_id}/kit/draft", headers=recruiter, json={"source": "ai"})
    assert r.status_code == 422 and "job description" in r.json()["detail"]
