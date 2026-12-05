"""The live interview follows the frozen kit: same questions in the same order, bounded follow-ups,
hiring-team notes honored, and a safe fallback when the model fails. The LLM is replaced by a script."""
from __future__ import annotations

import asyncio
import datetime as dt

import pytest

from app.rooms import interview_engine as engine
from app.services import interview_kits as kits
from app.services.database import db

ROOM = "room-test-1"


def _room(max_follow_ups: int = 1, duration: int = 20) -> dict:
    kit = kits.general_copy("Backend Engineer")
    kit["settings"] = {"max_follow_ups": max_follow_ups}
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    return {
        "room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1", "room_url": "", "status": "SCHEDULED",
        "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "slot_iso": now,
                     "duration_minutes": duration, "candidate_name": "Asha Rao", "kit": kit},
    }


class ScriptedInterviewer:
    """Stands in for app.agents.interviewer.kit_turn and records what it was asked."""

    def __init__(self, actions: list):
        self.actions = list(actions)
        self.calls: list[dict] = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        action = self.actions.pop(0) if self.actions else "next"
        if action == "fail":
            raise RuntimeError("model unavailable")
        if action == "follow_up":
            return {"action": "follow_up", "reason": "vague", "acknowledgement": "",
                    "follow_up": "Interesting. What exactly was your part in that fix?"}
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Okay, that makes sense.", "follow_up": ""}


@pytest.fixture
def scripted(monkeypatch):
    def install(actions: list) -> ScriptedInterviewer:
        fake = ScriptedInterviewer(actions)
        monkeypatch.setattr("app.agents.interviewer.kit_turn", fake)
        return fake

    async def no_audio(text):
        return {}

    async def same_question(template, resume, role):
        return template

    monkeypatch.setattr(engine, "_speech", no_audio)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same_question)
    return install


def _setup(**room_kwargs) -> dict:
    row = _room(**room_kwargs)
    db._in_memory["interview_rooms"] = [row]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API in Go."}]
    return row


def _run(coro):
    return asyncio.run(coro)


def test_interview_asks_kit_questions_in_order_with_bounded_follow_ups(scripted):
    _setup(max_follow_ups=1, duration=20)            # 20 minutes → 4 kit questions
    fake = scripted(["follow_up", "follow_up", "next", "next", "next"])
    plan = kits.plan_questions(kits.general_copy("Backend Engineer"), 20)

    first = _run(engine.start(ROOM, consented=True))
    assert first["status"] == "active"
    assert first["progress"] == {"q": 1, "max": 4, "follow_up": False}
    assert first["question"]["text"].endswith(plan[0]["text"])          # asked word for word

    r = _run(engine.answer(ROOM, 1, "I fixed a slow endpoint."))
    assert r["progress"]["q"] == 1 and r["progress"]["follow_up"] is True
    assert "your part" in r["question"]["text"]

    # Limit of 1 follow-up reached: even though the model asks for another, the next kit question comes.
    r = _run(engine.answer(ROOM, 2, "I profiled it and added an index."))
    assert fake.calls[-1]["allow_follow_up"] is False
    assert r["progress"]["q"] == 2 and r["progress"]["follow_up"] is False
    assert r["question"]["text"].endswith(plan[1]["asked_text"])
    assert any(r["question"]["text"].startswith(ack) for ack in engine.FALLBACK_ACKS)   # the model gave no acknowledgement

    r = _run(engine.answer(ROOM, 3, "Answer two."))
    r = _run(engine.answer(ROOM, 4, "Answer three."))
    assert r["progress"]["q"] == 4
    assert r["question"]["text"].startswith("Okay, that makes sense. One last question.")
    # Talk is over: the Close stage invites the candidate's own questions (not scored).
    r = _run(engine.answer(ROOM, 5, "Answer four."))
    assert r["status"] == "active" and r["stage"]["type"] == "close"
    assert r["question"]["text"].endswith(engine.CLOSE_PROMPT) and "That's all my questions." in r["question"]["text"]
    assert [s["status"] for s in r["stages"]] == ["done", "active"]
    r = _run(engine.answer(ROOM, 6, "No, thanks."))                    # a plain no needs no model call
    assert r["status"] == "ended" and r["reason"] == "completed"
    assert r["questions_answered"] == 5                                  # the Close reply isn't an answer

    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    assert session["history"][-1]["stage"] == "close" and "qid" not in session["history"][-1]
    assert [s["end_reason"] for s in session["stages"]["stages"]] == ["required_done", "candidate_done"]
    asked = [t for t in session["transcript"] if t["speaker"] == "interviewer" and t.get("kind") == "question"]
    assert [t["qid"] for t in asked] == [p["qid"] for p in plan]
    follow = [t for t in session["transcript"] if t.get("kind") == "follow_up"]
    assert len(follow) == 1 and follow[0]["reason"] == "vague" and follow[0]["kit_q"] == 1
    answers = [h for h in session["history"]]
    assert [h["kind"] for h in answers[:2]] == ["question", "follow_up"]
    assert all(h["qid"] == plan[0]["qid"] for h in answers[:2])


def test_model_failure_moves_on_with_the_next_kit_question(scripted):
    _setup(max_follow_ups=2)
    scripted(["fail"])
    plan = kits.plan_questions(kits.general_copy("Backend Engineer"), 20)
    _run(engine.start(ROOM, consented=True))
    r = _run(engine.answer(ROOM, 1, "Some answer."))
    assert r["progress"]["q"] == 2
    assert r["question"]["text"].endswith(plan[1]["asked_text"])
    decision = db._in_memory["interview_rooms"][0]["metadata"]["session"]["decisions"][-1]
    assert decision == {**decision, "action": "next", "reason": "fallback", "by_model": False}


def test_hiring_team_note_earns_a_follow_up_even_at_the_limit(scripted):
    from app.rooms import staff_notes

    _setup(max_follow_ups=0)
    fake = scripted(["follow_up"])
    _run(engine.start(ROOM, consented=True))
    note = _run(staff_notes.add(ROOM, "Ask how they tested it", {"email": "m@example.com", "name": "Morgan", "role": "hiring_manager"}))
    r = _run(engine.answer(ROOM, 1, "I built the service."))
    assert fake.calls[-1]["guidance"] == ["Ask how they tested it"]
    assert fake.calls[-1]["allow_follow_up"] is True
    assert r["progress"]["follow_up"] is True
    saved = _run(staff_notes.for_room(ROOM))
    assert saved[0]["id"] == note["id"] and saved[0]["status"] == "applied" and saved[0]["applied_turn"] == 2


def test_rooms_without_a_kit_use_the_general_kit_and_record_it(scripted):
    row = _setup()
    del row["metadata"]["kit"]
    scripted([])
    first = _run(engine.start(ROOM, consented=True))
    assert first["progress"]["max"] == 4
    meta = db._in_memory["interview_rooms"][0]["metadata"]
    assert meta["kit"]["origin"] == "general"
    assert meta["session"]["kit"]["hash"] == meta["kit"]["hash"]


def test_monitor_shows_the_plan_before_and_during_the_interview(scripted):
    _setup(duration=20)
    scripted(["follow_up"])
    before = _run(engine.monitor(ROOM))
    assert before["kit"]["origin"] == "general" and len(before["session"]["plan"]) == 4
    assert before["session"]["plan"][0]["competencies"] == ["Problem solving", "Role expertise"]
    assert [(s["type"], s["minutes"], s["status"]) for s in before["session"]["stages"]] == [
        ("talk", 18, "pending"), ("close", 2, "pending")]
    _run(engine.start(ROOM, consented=True))
    _run(engine.answer(ROOM, 1, "An answer."))
    live = _run(engine.monitor(ROOM))
    assert live["session"]["current_kind"] == "follow_up"
    assert live["session"]["decisions"][-1]["reason"] == "vague"
    assert live["session"]["stage"]["type"] == "talk" and live["session"]["template"]["id"] == "qa"
    assert [e["event"] for e in live["session"]["stage_log"]] == ["interview_started", "stage_started"]


# ── stages: Talk → Close ─────────────────────────────────────────────────────

class CloseReplies:
    """Stands in for app.agents.interviewer.close_reply."""

    def __init__(self, replies: list):
        self.replies = list(replies)
        self.calls: list[dict] = []

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        reply = self.replies.pop(0)
        if reply == "fail":
            raise RuntimeError("model unavailable")
        return reply


def _finish_talk(scripted, monkeypatch, replies: list) -> CloseReplies:
    _setup(max_follow_ups=0, duration=20)                       # 4 kit questions, no follow-ups
    scripted(["next"] * 4)
    close = CloseReplies(replies)
    monkeypatch.setattr("app.agents.interviewer.close_reply", close)
    _run(engine.start(ROOM, consented=True))
    for turn in range(1, 5):
        r = _run(engine.answer(ROOM, turn, f"Answer {turn}."))
    assert r["stage"]["type"] == "close" and r["question"]["text"].endswith(engine.CLOSE_PROMPT)
    return close


def test_close_answers_the_candidates_questions_from_the_job_post_and_isnt_scored(scripted, monkeypatch):
    from app.agents import evaluator_v2

    close = _finish_talk(scripted, monkeypatch, [{"has_question": True, "answer": "The post says it's a hybrid role."}])
    r = _run(engine.answer(ROOM, 5, "Is the role remote?"))
    assert r["status"] == "active" and r["question"]["text"] == f"The post says it's a hybrid role. {engine.CLOSE_MORE}"
    assert close.calls[0]["said"] == "Is the role remote?" and close.calls[0]["job_description"] == "Build APIs."
    r = _run(engine.answer(ROOM, 6, "No, I'm good, thank you."))
    assert r["status"] == "ended" and len(close.calls) == 1                     # a plain no needs no model call
    assert r["closing"]["text"].startswith("Thanks for your questions, Asha") and r["questions_answered"] == 4
    meta = db._in_memory["interview_rooms"][0]["metadata"]
    scored = evaluator_v2.answers_from(meta["session"], [], meta["kit"])
    assert [a["answer"] for a in scored] == ["Answer 1.", "Answer 2.", "Answer 3.", "Answer 4."]


def test_close_falls_back_when_the_model_fails_and_stops_after_three_questions(scripted, monkeypatch):
    from app.agents.interviewer import CLOSE_FALLBACK_ANSWER

    hybrid = {"has_question": True, "answer": "The post says it's a hybrid role."}
    _finish_talk(scripted, monkeypatch, ["fail", hybrid, hybrid])
    r = _run(engine.answer(ROOM, 5, "What's the salary range?"))
    assert r["question"]["text"].startswith(CLOSE_FALLBACK_ANSWER)
    assert _run(engine.answer(ROOM, 6, "Is it remote?"))["status"] == "active"
    r = _run(engine.answer(ROOM, 7, "And the office?"))
    assert r["status"] == "ended" and r["closing"]["text"].startswith(hybrid["answer"])   # third answer, then goodbye
    flow = db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"]
    assert [s["end_reason"] for s in flow["stages"]] == ["required_done", "required_done"]


def _expire_talk(left_overall: int | None = None) -> None:
    flow = db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"]
    now = dt.datetime.now(dt.timezone.utc)
    flow["stages"][0]["deadline"] = (now - dt.timedelta(seconds=1)).isoformat()
    if left_overall is not None:
        flow["deadline"] = (now + dt.timedelta(seconds=left_overall)).isoformat()


def test_when_talk_runs_out_of_time_close_still_happens_unless_the_interview_is_out_of_time(scripted):
    _setup(max_follow_ups=1, duration=20)
    scripted(["follow_up"])
    _run(engine.start(ROOM, consented=True))
    _expire_talk()
    r = _run(engine.answer(ROOM, 1, "Answer one."))
    assert r["stage"]["type"] == "close" and "We're at time for my questions." in r["question"]["text"]
    assert r["stages"][0]["end_reason"] == "time_up" and r["stages"][1]["remaining_s"] > 60   # Close gets the unused time

    _setup(max_follow_ups=1, duration=20)
    scripted(["follow_up"])
    _run(engine.start(ROOM, consented=True))
    _expire_talk(left_overall=10)
    r = _run(engine.answer(ROOM, 1, "Answer one."))
    assert r["status"] == "ended" and r["closing"]["text"].startswith("That's everything I wanted to ask.")
    flow = db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"]
    assert [s["end_reason"] for s in flow["stages"]] == ["time_up", "no_time"]


def test_ending_early_closes_the_stages_and_a_coding_format_falls_back_to_qa(scripted, monkeypatch):
    from app.rooms import stages
    monkeypatch.setattr(stages, "CAPABILITIES", frozenset({"workspace", "probe_planner"}))   # as if Read and Build weren't here
    row = _setup(duration=30)
    row["metadata"]["template"] = "standard_60"
    scripted([])
    first = _run(engine.start(ROOM, consented=True))
    assert [s["type"] for s in first["stages"]] == ["talk", "close"]
    flow = db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"]
    assert flow["template"] == "qa" and flow["fallback_from"] == "standard_60"
    assert _run(engine.monitor(ROOM))["session"]["template"]["fallback_from"] == "standard_60"
    assert _run(engine.end(ROOM))["status"] == "ended"
    flow = db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"]
    assert [s["status"] for s in flow["stages"]] == ["done", "skipped"] and flow["stages"][0]["end_reason"] == "candidate_ended"
