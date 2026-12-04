"""The report's evaluation (GET /api/interviews/{id}/evaluation, app/main.py). An interview is scored once
it has ended, never part-way, though staff can open its report while it runs. A scorecard made before it
ended (the fallback once ran for interviews in progress) is replaced by the real evaluation."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.agents.evaluator_agent import EvaluatorAgent
from app.main import app
from app.rooms import interview_engine as engine
from app.services.database import db

PASSWORD = "Test-only-password-123"
ROOM, IV = "room-eval-1", "iv-eval-1"
URL = f"/api/interviews/{ROOM}/evaluation"


@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


@pytest.fixture
def calls(monkeypatch):
    """Records the evaluations started: the room's (evaluate_room) and the transcript-only fallback's.
    The room's writes the full scorecard, like the real one."""
    seen = {"room": [], "fallback": []}
    outcome = {"status": "complete"}

    async def evaluate_room(room_id):
        seen["room"].append(room_id)
        if outcome["status"] == "complete":
            await db.update("scorecards", {"interview_id": IV}, {"scorecard": {"v2": {"coding": {}, "defend": {}}}})
        return dict(outcome)

    async def evaluate_transcript(self, **kwargs):
        seen["fallback"].append(kwargs["interview_id"])
        return {"interview_id": kwargs["interview_id"], "scorecard": {"talk_only": True}}

    monkeypatch.setattr(engine, "evaluate_room", evaluate_room)
    monkeypatch.setattr(EvaluatorAgent, "evaluate_transcript", evaluate_transcript)
    seen["outcome"] = outcome
    return seen


def _login(client):
    r = client.post("/api/auth/login", json={"email": "recruiter@talentops.local", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _iso(minutes_ago: float) -> str:
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)).isoformat()


def _room(status, state, evaluation_status=None, last_activity=0):
    meta = {"session": {"state": state, "last_activity": _iso(last_activity), "started_at": _iso(last_activity + 5),
                        "transcript": [], "history": [{"stage": "talk", "question": "Q1", "answer": "An answer."}]}}
    if evaluation_status:
        meta["evaluation_status"] = evaluation_status
    db._in_memory["interview_rooms"] = [{"room_id": ROOM, "candidate_id": "cand-1", "interview_id": IV,
                                         "status": status, "metadata": meta}]
    # What the old fallback scored from: an answer already logged in the first stage.
    db._in_memory["interview_qa_logs"] = [{"session_id": IV, "question_number": 1, "question_text": "Q1",
                                           "candidate_answer_transcript": "An answer."}]


def test_an_interview_still_running_is_not_scored_when_its_report_is_opened(client, calls):
    _room("ACTIVE", "ACTIVE")
    r = client.get(URL, headers=_login(client))
    assert r.status_code == 409 and "still running" in r.json()["detail"]
    assert calls["room"] == [] and calls["fallback"] == [] and not db._in_memory.get("scorecards")

    # A scorecard made early (before this was ruled out) isn't shown while it runs either.
    db._in_memory["scorecards"] = [{"interview_id": IV, "candidate_id": "cand-1", "scorecard": {"talk_only": True}}]
    assert client.get(URL, headers=_login(client)).status_code == 409


def test_once_it_ends_the_real_evaluation_replaces_a_scorecard_made_early(client, calls):
    _room("COMPLETED", "ENDED", evaluation_status="queued")
    db._in_memory["scorecards"] = [{"interview_id": IV, "candidate_id": "cand-1", "scorecard": {"talk_only": True}}]
    headers = _login(client)

    calls["outcome"]["status"] = "running"            # another request is scoring it right now
    r = client.get(URL, headers=headers)
    assert r.status_code == 404 and "still being generated" in r.json()["detail"]

    calls["outcome"]["status"] = "complete"
    r = client.get(URL, headers=headers)
    assert r.status_code == 200 and r.json()["scorecard"] == {"v2": {"coding": {}, "defend": {}}}
    assert calls["room"] == [ROOM, ROOM] and calls["fallback"] == []
    assert len(db._in_memory["scorecards"]) == 1


def test_an_abandoned_interview_is_ended_and_then_scored(client, calls):
    _room("ACTIVE", "ACTIVE", last_activity=24 * 60)  # nobody has touched it for a day
    r = client.get(URL, headers=_login(client))
    assert r.status_code == 200 and calls["room"] == [ROOM]
    row = db._in_memory["interview_rooms"][0]
    assert row["status"] == "COMPLETED" and row["metadata"]["evaluation_status"] == "queued"
