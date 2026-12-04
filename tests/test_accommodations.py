"""Accommodations and the pre-flight check (app/rooms/accommodations.py, build item 15).

Extra time stretches the clock, not the interview: every stage and time box runs longer, the questions
stay the same, and the engine makes its time-based choices as if the clock weren't stretched. Typed
answers are recorded with the text pasted into them (sizes only) for the integrity monitor. The lobby's
checks are kept for the hiring team, and recruiters set accommodations until the interview starts."""
from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import app
from app.rooms import accommodations as acc
from app.rooms import integrity
from app.rooms import interview_engine as engine
from app.rooms import stages
from app.services import interview_kits as kits
from app.services import interview_scheduler as scheduler
from app.services.database import db

PASSWORD = "Test-only-password-123"
ROOM = "room-acc-1"


def _run(coro):
    return asyncio.run(coro)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _setup(accommodations: dict | None = None, duration: int = 20, status: str = "SCHEDULED") -> dict:
    kit = kits.general_copy("Backend Engineer")
    kit["settings"] = {"max_follow_ups": 1}
    meta = {"role_title": "Backend Engineer", "job_description": "Build APIs.", "slot_iso": _now().isoformat(),
            "duration_minutes": duration, "candidate_name": "Asha Rao", "candidate_email": "asha@example.com", "kit": kit}
    if accommodations:
        meta["accommodations"] = accommodations
    row = {"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-acc-1", "room_url": f"http://x/interview/{ROOM}",
           "status": status, "metadata": meta}
    db._in_memory["interview_rooms"] = [row]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "email": "asha@example.com",
                                    "raw_text": "Built a payments API in Go."}]
    return row


@pytest.fixture
def scripted(monkeypatch):
    """The interviewer moves on after every answer; no audio, no model calls."""
    async def kit_turn(**kwargs):
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Okay.", "follow_up": ""}

    async def no_audio(text):
        return {}

    async def same_question(template, resume, role):
        return template

    monkeypatch.setattr("app.agents.interviewer.kit_turn", kit_turn)
    monkeypatch.setattr(engine, "_speech", no_audio)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same_question)


def _session() -> dict:
    return db._in_memory["interview_rooms"][0]["metadata"]["session"]


# ── the rules ────────────────────────────────────────────────────────────────

def test_extra_time_stretches_every_stage_and_time_box_but_not_the_questions():
    base = stages.build("screen_30", 30, "pair")
    longer = stages.build("screen_30", 30, "pair", 1.5)
    assert [s["budget_s"] for s in longer["stages"]] == [round(s["budget_s"] * 1.5) for s in base["stages"]]
    assert longer["total_s"] == 45 * 60 and longer["time_factor"] == 1.5 and "time_factor" not in base
    fix, fix_base = (next(s for s in f["stages"] if s["type"] == "fix") for f in (longer, base))
    assert fix["item_s"] == fix_base["item_s"] * 1.5                       # each ticket's time box too
    assert stages.minutes_of(longer, "talk") == stages.minutes_of(base, "talk")   # what the questions are planned for
    assert [s["minutes"] for s in stages.planned("screen_30", 30, "pair", 2.0)] == [
        s["budget_s"] * 2 // 60 for s in base["stages"]]                  # the lobby shows the real minutes
    for bad in (0.5, 2.5):
        with pytest.raises(ValueError):
            stages.build("qa", 30, None, bad)


def test_accommodations_are_checked_and_described():
    assert acc.clean(None) is None
    assert acc.clean({"extra_time": None, "typed_answers": False, "note": " "}) is None
    assert acc.clean({"extra_time": 1.5}) == {"extra_time": 1.5, "typed_answers": False, "note": ""}
    assert acc.clean({"extra_time": "2", "typed_answers": True, "note": "  Asked   by email "}) == {
        "extra_time": 2.0, "typed_answers": True, "note": "Asked by email"}
    for bad in ({"extra_time": 3}, {"extra_time": "lots"}, {"extra_time": 1.1}, {"typed_answers": "yes"},
                {"note": "x" * (acc.NOTE_MAX + 1)}):
        with pytest.raises(ValueError):
            acc.clean(bad)
    assert acc.labels({"extra_time": 1.5, "typed_answers": True}) == ["50% extra time", "typed answers"]
    assert acc.labels({"extra_time": 2.0}) == ["double time"] and acc.labels(None) == []
    assert acc.length_minutes({"accommodations": {"extra_time": 1.25}}, 30) == 38    # rounded up
    assert acc.paced(100, 2.0) == 50 and acc.paced(100, None) == 100 and acc.paced(None, 2.0) is None


def test_the_preflight_record_and_pastes_keep_only_known_values():
    p = acc.preflight({"mic": "ok", "speaker": "loud", "screens": "extended", "tour": "done",
                       "browser": "Chrome 131 " + "x" * 100, "extra": "ignored"})
    assert p == {"mic": "ok", "speaker": "not_checked", "voice": "not_checked", "screens": "extended",
                 "fullscreen": "not_needed", "window": "not_needed", "tour": "done", "browser": ("Chrome 131 " + "x" * 100)[:40]}
    assert acc.preflight(None)["mic"] == "not_checked"
    assert acc.pastes([{"chars": 250, "lines": 3, "src": "interview", "how": "drop"}, {"chars": 0}, {"chars": "x"},
                       "junk", {"chars": 60, "src": "elsewhere"}]) == [
        {"chars": 250, "lines": 3, "src": "interview", "how": "drop"},
        {"chars": 60, "lines": 1, "src": "outside", "how": "paste"}]


# ── the interview ────────────────────────────────────────────────────────────

def test_an_interview_with_extra_time_and_typed_answers(scripted):
    _setup({"extra_time": 1.5, "typed_answers": True, "note": ""})
    planned = kits.plan_questions(kits.general_copy("Backend Engineer"), 20)
    first = _run(engine.start(ROOM, consented=True, answer_mode="typed",
                              preflight={"mic": "not_checked", "speaker": "heard", "screens": "extended", "tour": "weird",
                                         "browser": "Firefox 133"}))
    assert first["progress"]["max"] == len(planned)                      # the same questions as without extra time
    assert first["answer_mode"] == "typed"
    assert "about 30 minutes" in first["question"]["text"] and "send it when you're done" in first["question"]["text"]
    session = _session()
    assert session["stages"]["total_s"] == 30 * 60 and session["stages"]["time_factor"] == 1.5
    assert session["answer_mode"] == "typed" and session["typed_reason"] == "accommodation"
    pre = db._in_memory["interview_rooms"][0]["metadata"]["preflight"]
    assert pre["speaker"] == "heard" and pre["screens"] == "extended" and pre["tour"] == "not_offered"
    assert pre["browser"] == "Firefox 133" and pre["at"]

    r = _run(engine.answer(ROOM, 1, "I profiled the endpoint and added an index on orders.created_at.", mode="typed",
                           pastes=[{"chars": 320, "lines": 4, "src": "outside", "how": "paste"}, {"chars": 0}]))
    assert r["status"] == "active"
    said = [t for t in _session()["transcript"] if t["speaker"] == "candidate"][-1]
    assert said["mode"] == "typed" and said["pastes"] == [{"chars": 320, "lines": 4, "src": "outside", "how": "paste"}]
    assert _session()["history"][-1]["mode"] == "typed"
    assert db._in_memory["interview_qa_logs"][-1]["metadata"]["mode"] == "typed"

    report = _run(integrity.report(ROOM))
    flag = next(f for f in report["flags"] if f["id"] == "typed-paste")
    assert flag["severity"] == "medium" and flag["items"][0]["turn"] == 1 and flag["items"][0]["answer"] is True
    assert report["checks"]["typed_answers"] == 1 and report["summary"]["needs_review"] is True

    # Observers see the adjustments, the pre-flight check and the answer mode.
    seen = _run(engine.monitor(ROOM))
    assert seen["length_minutes"] == 30 and seen["accommodations"]["labels"] == ["50% extra time", "typed answers"]
    assert seen["preflight"]["screens"] == "extended" and seen["session"]["answer_mode"] == "typed"


def test_a_candidate_whose_microphone_fails_can_type_and_says_why(scripted):
    _setup()
    _run(engine.start(ROOM, consented=True, answer_mode="typed"))
    assert _session()["answer_mode"] == "typed" and _session()["typed_reason"] == "no_microphone"
    _run(engine.answer(ROOM, 1, "A spoken answer after all."))             # voice answers carry no mode
    said = [t for t in _session()["transcript"] if t["speaker"] == "candidate"][-1]
    assert "mode" not in said and "pastes" not in said

    # Pastes from the interview itself, or too small to matter, aren't flagged.
    _run(engine.answer(ROOM, 2, "Typed, quoting the question.", mode="typed",
                       pastes=[{"chars": 400, "lines": 2, "src": "interview"}, {"chars": 20, "src": "outside"}]))
    report = _run(integrity.report(ROOM))
    assert not any(f["id"] == "typed-paste" for f in report["flags"]) and report["checks"]["typed_answers"] == 1


def test_a_voice_candidate_has_no_typed_reason(scripted):
    _setup({"extra_time": None, "typed_answers": True, "note": ""})
    _run(engine.start(ROOM, consented=True))                               # typed answers arranged, but they speak
    assert _session()["answer_mode"] == "voice" and "typed_reason" not in _session()


def test_the_greeting_gives_the_lobbys_length(scripted):
    _setup({"extra_time": 1.5}, duration=15)                                # 22.5 minutes: both round up to 23
    first = _run(engine.start(ROOM, consented=True))
    assert "about 23 minutes" in first["question"]["text"]
    assert acc.length_minutes({"accommodations": {"extra_time": 1.5}}, 15) == 23


def _talk_with_seconds_left(seconds: int) -> None:
    flow = _session()["stages"]
    talk = flow["stages"][0]
    talk["deadline"] = (_now() + dt.timedelta(seconds=seconds)).isoformat()
    db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"] = flow


@pytest.mark.parametrize("extra_time, ends", [(None, False), (2.0, True)])
def test_extra_time_doesnt_change_the_engines_choices(scripted, extra_time, ends):
    """50 seconds left: without extra time the next question still fits (more than 30 s). With double time
    those 50 seconds are 25 at the candidate's pace, so Talk ends, as it would for anyone with 25 s left."""
    _setup({"extra_time": extra_time, "typed_answers": False, "note": ""} if extra_time else None)
    _run(engine.start(ROOM, consented=True))
    _talk_with_seconds_left(50)
    r = _run(engine.answer(ROOM, 1, "An answer."))
    assert (r["stage"]["type"] == "close") is ends
    if ends:
        assert "We're at time for my questions." in r["question"]["text"]
    else:
        assert r["progress"]["q"] == 2


# ── scheduling and the lobby ─────────────────────────────────────────────────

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


def test_recruiters_set_accommodations_until_the_interview_starts(client):
    row = _setup(duration=20)
    slot = scheduler.parse_slot(row["metadata"]["slot_iso"])
    recruiter = _login(client, "recruiter@talentops.local")
    url = f"/api/interviews/{ROOM}/accommodations"
    body = {"extra_time": 1.5, "typed_answers": True, "note": "Asked by email", "notify": False}

    assert client.post(url, headers=_login(client, "manager@talentops.local"), json=body).status_code == 403
    assert client.post(url, headers=recruiter, json={**body, "extra_time": 3}).status_code == 422

    r = client.post(url, headers=recruiter, json=body)
    assert r.status_code == 200, r.text
    iv = r.json()["interview"]
    assert iv["length_minutes"] == 30 and iv["duration_minutes"] == 20
    assert iv["accommodations"]["labels"] == ["50% extra time", "typed answers"]
    assert iv["accommodations"]["note"] == "Asked by email" and iv["accommodations"]["set_by"]["role"] == "recruiter"

    # The lobby: the real length, what's arranged (never the note), and a window that stays open longer.
    lobby = client.get(f"/api/rooms/{ROOM}/public").json()
    assert lobby["length_minutes"] == 30 and lobby["accommodations"] == {
        "extra_time": 1.5, "typed_answers": True, "labels": ["50% extra time", "typed answers"]}
    assert lobby["ai_rules"] is None                                      # a Q&A format has no assistant
    closes = dt.datetime.fromisoformat(lobby["join_window"]["closes_at"])
    assert closes == slot + dt.timedelta(minutes=30 + scheduler.JOIN_LATE_MINUTES)
    assert [s["minutes"] for s in lobby["stages"]] == [s["minutes"] for s in stages.planned("qa", 20, None, 1.5)]

    cleared = client.post(url, headers=recruiter, json={"extra_time": None, "typed_answers": False, "note": "", "notify": False})
    assert cleared.json()["interview"]["accommodations"] is None and cleared.json()["interview"]["length_minutes"] == 20

    db._in_memory["interview_rooms"][0]["status"] = "ACTIVE"
    late = client.post(url, headers=recruiter, json=body)
    assert late.status_code == 422 and "before the interview starts" in late.json()["detail"]


def test_scheduling_with_accommodations(client):
    db._in_memory["candidates"] = [{"id": "cand-7", "name": "Ravi Kumar", "email": "ravi@example.com"}]
    recruiter = _login(client, "recruiter@talentops.local")
    slot = (_now() + dt.timedelta(hours=3)).isoformat()
    body = {"candidate_id": "cand-7", "slot_iso": slot, "duration_minutes": 30, "role_title": "Data Analyst",
            "send_invite": False, "accommodations": {"extra_time": 2, "typed_answers": False}}
    r = client.post("/api/interviews/schedule", headers=recruiter, json=body)
    assert r.status_code == 200, r.text
    iv = r.json()["interview"]
    assert iv["length_minutes"] == 60 and iv["accommodations"]["labels"] == ["double time"]
    bad = client.post("/api/interviews/schedule", headers=recruiter,
                      json={**body, "accommodations": {"extra_time": 1.1}})
    assert bad.status_code == 422 and "1.25, 1.5 or 2" in bad.json()["detail"]


def test_the_lobby_states_the_coding_exercises_ai_rules():
    meta = {"template": "screen_30", "task_id": "py-fastapi-orders", "duration_minutes": 30}
    explain = scheduler._ai_rules({**meta, "ai_policy": "explain"})
    pair = scheduler._ai_rules({**meta, "ai_policy": "pair"})
    assert explain["mode"] == "explain" and pair["mode"] == "pair"
    assert explain["max_messages"] > 0 and isinstance(pair["hypothesis_gate"], bool)
    assert scheduler._ai_rules({**meta, "ai_policy": "off"})["mode"] == "off"
    assert scheduler._ai_rules({"template": "qa", "duration_minutes": 30}) is None


def test_the_invitation_says_what_is_arranged_and_how_to_ask():
    subject, html, plain = scheduler.render_interview_invite_email(
        "Asha Rao", "Backend Engineer", _now().isoformat(), "http://x/i/1", "UTC", 45,
        accommodations={"extra_time": 1.5, "typed_answers": True}, updated=True)
    assert subject.startswith("Interview Updated") and "about 45 minutes" in plain
    assert "Arranged for you: 50% extra time, typed answers" in plain and "type your answers" in plain
    assert "Arranged for you:" in html and "Type your answer and send it" in html
    _, _, plain = scheduler.render_interview_invite_email("Asha Rao", "Backend Engineer", _now().isoformat(), "http://x/i/1")
    assert "Need an adjustment" in plain and "answer out loud" in plain
