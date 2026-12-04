"""Turn assessor: verified evidence quotes, coverage levels, and how the interview uses them."""
from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest

from app.agents import turn_assessor
from app.rooms import interview_engine as engine
from app.services import evidence
from app.services import interview_kits as kits
from app.services.database import db

ANSWER = ("At Zentra Pay I owned the refund service in FastAPI. Under load it timed out, so I profiled it, "
          "found a sequential scan and added a composite index. p95 went from 900 milliseconds to 120.")
COMPS = [{"id": "python_api", "name": "Python API development", "must_have": True},
         {"id": "postgres_perf", "name": "PostgreSQL performance", "must_have": True},
         {"id": "ownership", "name": "Ownership"}]


# ── locating quotes ──────────────────────────────────────────────────────────

def test_locate_exact_and_ignores_case_punctuation_and_spacing():
    start, end = evidence.locate("added a composite index", ANSWER)
    assert ANSWER[start:end] == "added a composite index"
    start, end = evidence.locate("UNDER LOAD,   it timed-out", ANSWER)
    assert ANSWER[start:end] == "Under load it timed out"


def test_locate_accepts_one_word_off_but_rejects_invented_text():
    span = evidence.locate("so I profiled it, found the sequential scan and added a composite index", ANSWER)
    assert span and "found a sequential scan" in ANSWER[span[0]:span[1]]
    assert evidence.locate("I led a team of twelve engineers through the migration", ANSWER) is None
    assert evidence.locate("FastAPI", ANSWER) is None                      # too short to count as evidence
    assert evidence.locate("", ANSWER) is None


def test_coverage_levels_follow_the_best_evidence():
    assessments = [
        {"turn": 1, "evidence": [{"competency_id": "python_api", "strength": 1, "quote": "a"}]},
        {"turn": 3, "evidence": [{"competency_id": "python_api", "strength": 3, "quote": "b"},
                                 {"competency_id": "ownership", "strength": 2, "quote": "c"},
                                 {"competency_id": "unknown", "strength": 3, "quote": "d"}]},
    ]
    rows = {r["id"]: r for r in evidence.coverage(assessments, COMPS)}
    assert [r["id"] for r in evidence.coverage(assessments, COMPS)] == ["python_api", "postgres_perf", "ownership"]
    assert (rows["python_api"]["level"], rows["python_api"]["count"]) == ("strong", 2)
    assert rows["python_api"]["evidence"][0]["quote"] == "b"            # strongest first
    assert rows["postgres_perf"]["level"] == "none"
    assert rows["ownership"]["level"] == "solid" and rows["ownership"]["must_have"] is False


# ── cleaning model output ────────────────────────────────────────────────────

def test_clean_keeps_only_verified_evidence_for_known_competencies():
    raw = {
        "evidence": [
            {"competency_id": "postgres_perf", "strength": 3, "quote": "found a sequential scan and added a composite index"},
            {"competency_id": "postgres_perf", "strength": 2, "quote": "added a composite index"},       # weaker duplicate
            {"competency": "Python API development", "strength": 9, "quote": "I owned the refund service in FastAPI"},
            {"competency_id": "leadership", "strength": 3, "quote": "I owned the refund service"},        # not in the kit
            {"competency_id": "ownership", "strength": 2, "quote": "I mentored four junior engineers"},     # not said
        ],
        "specificity": "3",
        "claims": [{"claim": "p95 from 900 ms to 120 ms", "quote": "p95 went from 900 milliseconds to 120"},
                   {"claim": "made up", "quote": "we doubled revenue in a quarter"}],
        "flags": ["team_only", "nonsense", "team_only"],
    }
    out = turn_assessor.clean(raw, COMPS, ANSWER, turn=5)
    assert [(e["competency_id"], e["strength"]) for e in out["evidence"]] == [("python_api", 3), ("postgres_perf", 3)]
    first = out["evidence"][0]
    assert ANSWER[first["start"]:first["end"]] == first["quote"] and first["id"] == f"T5:{first['start']}-{first['end']}"
    assert [c["claim"] for c in out["claims"]] == ["p95 from 900 ms to 120 ms"]
    assert out["flags"] == ["team_only"] and out["specificity"] == 3
    assert out["dropped"] == 3


@pytest.fixture
def chat(monkeypatch):
    calls = []

    def install(replies):
        async def fake(messages, **kwargs):
            calls.append(kwargs.get("model"))
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return json.dumps(reply)
        monkeypatch.setattr("app.services.llm_clients.groq_chat", fake)
        return calls
    return install


def test_short_answers_are_not_sent_to_the_model(chat):
    calls = chat([])
    out = asyncio.run(turn_assessor.assess_answer(role_title="x", competencies=COMPS, question="q", answer="Yes.", turn=2))
    assert out["evidence"] == [] and out["specificity"] == 1 and calls == []


def test_falls_back_to_the_main_model(chat, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "ASSESSOR_MODEL", "small-model")
    calls = chat([RuntimeError("model not found"),
                  {"evidence": [{"competency_id": "ownership", "strength": 2, "quote": "I owned the refund service"}],
                   "specificity": 2, "claims": [], "flags": []}])
    out = asyncio.run(turn_assessor.assess_answer(role_title="x", competencies=COMPS, question="q", answer=ANSWER, turn=1))
    assert calls == ["small-model", "openai/gpt-oss-120b"]
    assert out["model"] == "openai/gpt-oss-120b" and out["evidence"][0]["competency_id"] == "ownership"


# ── reprioritizing when time is short ────────────────────────────────────────

def test_reprioritize_puts_evidence_gaps_first():
    items = [{"qid": "q2", "competency_ids": ["a"]}, {"qid": "q3", "competency_ids": ["b"]},
             {"qid": "q4", "competency_ids": ["c"]}, {"qid": "q5", "competency_ids": ["d"]}]
    cov = [{"id": "a", "level": "solid", "must_have": True}, {"id": "b", "level": "thin", "must_have": False},
           {"id": "c", "level": "none", "must_have": False}, {"id": "d", "level": "none", "must_have": True}]
    assert [i["qid"] for i in kits.reprioritize(items, cov)] == ["q5", "q4", "q3", "q2"]


# ── in the live interview ────────────────────────────────────────────────────

ROOM = "room-assess-1"


def _setup(duration: int = 20) -> None:
    kit = kits.general_copy("Backend Engineer")
    kit["settings"] = {"max_follow_ups": 0}
    db._in_memory["interview_rooms"] = [{
        "room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-a", "room_url": "", "status": "SCHEDULED",
        "metadata": {"role_title": "Backend Engineer", "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(),
                     "duration_minutes": duration, "candidate_name": "Asha Rao", "kit": kit}}]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Payments engineer."}]


@pytest.fixture
def interview(monkeypatch):
    tags: list = []

    async def fake_assess(*, role_title, competencies, question, answer, turn):
        reply = tags.pop(0) if tags else []
        if isinstance(reply, Exception):
            raise reply
        return {"turn": turn, "status": "ok", "specificity": 2, "claims": [], "flags": [], "dropped": 0,
                "evidence": [{"id": f"T{turn}:0-5", "competency_id": cid, "strength": s, "quote": answer[:20]}
                             for cid, s in reply]}

    async def next_question(**kwargs):
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Thanks.", "follow_up": ""}

    async def no_audio(text):
        return {}

    async def same(template, resume, role):
        return template

    monkeypatch.setattr("app.agents.turn_assessor.assess_answer", fake_assess)
    monkeypatch.setattr("app.agents.interviewer.kit_turn", next_question)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same)
    monkeypatch.setattr(engine, "_speech", no_audio)
    return tags


def test_every_answer_is_tagged_including_the_last_one(interview):
    _setup()
    interview.extend([[("problem_solving", 2)], RuntimeError("model down"), [], [("learning", 3)]])
    asyncio.run(engine.start(ROOM, consented=True))
    for turn in range(1, 5):
        r = asyncio.run(engine.answer(ROOM, turn, f"Answer number {turn} with some detail."))
    assert r["status"] == "active" and r["stage"]["type"] == "close"       # the candidate's questions come next
    assert asyncio.run(engine.answer(ROOM, 5, "No, thanks."))["status"] == "ended"
    tagged = db._in_memory["interview_rooms"][0]["metadata"]["session"]["assessments"]     # the Close reply isn't tagged
    assert [(a["turn"], a["kit_q"], a["status"]) for a in tagged] == [(1, 1, "ok"), (2, 2, "failed"), (3, 3, "ok"), (4, 4, "ok")]

    view = asyncio.run(engine.monitor(ROOM))
    rows = {c["id"]: c for c in view["session"]["coverage"]}
    assert rows["problem_solving"]["level"] == "solid" and rows["learning"]["level"] == "strong"
    assert rows["communication"]["level"] == "none"
    assert view["session"]["assessments"][0]["evidence"][0]["name"] == "Problem solving"


def test_short_on_time_the_next_question_fills_the_biggest_gap(interview):
    _setup(duration=20)        # plan: q1 problem solving, q2 resume, q5 communication, q6 learning
    asyncio.run(engine.start(ROOM, consented=True))
    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    assert [p["qid"] for p in session["plan"]] == ["q1", "q2", "q5", "q6"]
    talk = session["stages"]["stages"][0]                                    # Talk runs on its own clock
    talk["deadline"] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=250)).isoformat()
    interview.append([("problem_solving", 2), ("role_expertise", 2), ("ownership", 2), ("communication", 1)])

    r = asyncio.run(engine.answer(ROOM, 1, "A long and detailed first answer."))
    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    assert [p["qid"] for p in session["plan"]] == ["q1", "q6", "q5", "q2"]   # learning had no evidence at all
    assert r["question"]["text"].endswith(session["plan"][1]["asked_text"])
    assert session["decisions"][-1]["reordered"] == "evidence_gaps"


def test_team_only_answer_gets_a_follow_up_about_their_own_part(monkeypatch, interview):
    _setup()
    kit = db._in_memory["interview_rooms"][0]["metadata"]["kit"]
    kit["settings"] = {"max_follow_ups": 1}
    calls = []

    async def decide(**kwargs):
        calls.append(kwargs.get("gap"))
        if kwargs.get("gap") == "team_only":
            return {"action": "follow_up", "reason": "team_only", "acknowledgement": "",
                    "follow_up": "Sounds like a team effort. What was your own part in it?"}
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Thanks.", "follow_up": ""}

    async def team_only(*, role_title, competencies, question, answer, turn):
        return {"turn": turn, "status": "ok", "specificity": 1, "evidence": [], "claims": [], "flags": ["team_only"]}

    monkeypatch.setattr("app.agents.interviewer.kit_turn", decide)
    monkeypatch.setattr("app.agents.turn_assessor.assess_answer", team_only)
    asyncio.run(engine.start(ROOM, consented=True))
    r = asyncio.run(engine.answer(ROOM, 1, "Our team rebuilt the payouts service and it went well."))
    assert calls == [None, "team_only"]
    assert r["progress"]["follow_up"] is True and "your own part" in r["question"]["text"]
    assert db._in_memory["interview_rooms"][0]["metadata"]["session"]["decisions"][-1]["reason"] == "team_only"

    # The limit (1) is used up: another team-only answer moves on instead of asking again.
    r = asyncio.run(engine.answer(ROOM, 2, "We all worked on it together as a team."))
    assert calls == [None, "team_only", None] and r["progress"]["q"] == 2


def test_team_only_backstop_reads_pronouns():
    team = "Our team migrated payouts to a queue with retries. The team chose exponential backoff and they added a dead-letter queue."
    mine = "Our team migrated payouts to a queue, and I wrote the retry policy myself with jittered backoff and alerts."
    managed = "My team built the payouts queue last year and they added retries, backoff and a dead-letter queue to it."
    assert turn_assessor.heuristic_flags(team) == ["team_only"]
    assert turn_assessor.heuristic_flags(mine) == []
    assert turn_assessor.heuristic_flags(managed) == ["team_only"]          # "my team" isn't their own part
    assert turn_assessor.heuristic_flags("We did it together.") == []       # too short to judge


def test_backstop_applies_even_when_the_model_misses_it():
    team = "Our team migrated payouts to a queue with retries. The team chose exponential backoff and they added a dead-letter queue."
    out = turn_assessor.clean({"evidence": [], "specificity": 1, "claims": [], "flags": ["no_experience"]}, COMPS, team, 3)
    assert out["flags"] == ["team_only"]            # they never said they lacked experience


def test_no_experience_flag_needs_the_candidate_to_say_so():
    said = "Honestly I haven't worked with Kafka in production, only in a weekend side project with a tutorial."
    vague = "Yeah, I've built a lot of APIs and I always make sure they're reliable, using best practices."
    flag = {"evidence": [], "specificity": 1, "claims": [], "flags": ["no_experience"]}
    assert turn_assessor.clean(dict(flag), COMPS, said, 1)["flags"] == ["no_experience"]
    assert turn_assessor.clean(dict(flag), COMPS, vague, 1)["flags"] == []


def test_spoken_pieces_always_end_sentences():
    assert engine._join_spoken("Got it", "One last question.", "What did you do?") == "Got it. One last question. What did you do?"
    assert engine._join_spoken("Thanks,", "", "Next?") == "Thanks. Next?"


def test_already_covered_question_is_still_asked_but_acknowledged(interview):
    _setup()                    # plan: q1 problem solving + role expertise, q2 resume, q5 communication, q6 learning
    interview.extend([[("problem_solving", 3), ("communication", 3)], [("role_expertise", 2)]])
    asyncio.run(engine.start(ROOM, consented=True))
    r = asyncio.run(engine.answer(ROOM, 1, "A detailed story."))        # → q2: role expertise + ownership, not covered
    assert "touched on this" not in r["question"]["text"]
    r = asyncio.run(engine.answer(ROOM, 2, "Another detailed story."))  # → q5: communication, already strong
    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    assert r["question"]["text"].endswith(
        f"You've touched on this already, so feel free to use a different example. {session['plan'][2]['asked_text']}")
