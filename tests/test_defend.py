"""The Defend stage (docs/INTERVIEW_V2_PLAN.md C12): after the coding exercise, the interviewer asks about the
candidate's own work. The questions are planned from a record of what they did, which never carries the hidden
tests or anything of a bug they didn't fix, and code checks every planned question. The answers are rated by
task judges against the same record and blend 60/40 with what the hidden tests measured."""
from __future__ import annotations

import asyncio
import datetime as dt
import difflib
import json

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.agents import judges, probe_planner
from app.config import settings
from app.main import app
from app.rooms import interview_engine as engine
from app.rooms import staff_notes
from app.services import doc_store, scoring
from app.services import interview_kits as kits
from app.services.database import db
from app.workspace import assistant, controller, tasks

ROOM = "room-defend-1"
TASK = "py-fastapi-orders"
PASSWORD = "Test-only-password-123"
BUGS = {b["id"]: b for b in tasks.manifest(TASK)["bugs"]}
HIDDEN = [name for b in BUGS.values() for name in b["hidden_tests"]]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def local_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(controller, "MIN_SUBMIT_INTERVAL_S", 0)
    monkeypatch.setattr(controller, "MIN_TEST_INTERVAL_S", 0)


class Planner:
    """Stands in for the planning model: records what it was sent and gives the prepared plan."""

    def __init__(self) -> None:
        self.reply: object = RuntimeError("no plan prepared")
        self.calls: list = []

    async def __call__(self, messages):
        self.calls.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        return json.dumps(self.reply), "fake-planner"


@pytest.fixture
def planner(monkeypatch):
    fake = Planner()
    monkeypatch.setattr(probe_planner, "_complete", fake)
    return fake


class Interviewer:
    """Stands in for the follow-up decisions: follows up once on the first Defend answer, otherwise moves on."""

    def __init__(self) -> None:
        self.calls: list = []

    async def kit_turn(self, **kw):
        self.calls.append(kw)
        if kw.get("stage") == "defend" and not any(c.get("stage") == "defend" for c in self.calls[:-1]):
            return {"action": "follow_up", "reason": "vague", "acknowledgement": "",
                    "follow_up": "You mentioned the comparison. Which test told you it was fixed?"}
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Thanks.", "follow_up": ""}


@pytest.fixture
def interviewer(monkeypatch):
    fake = Interviewer()

    async def no_audio(text):
        return {}

    async def same(template, resume, role):
        return template
    monkeypatch.setattr("app.agents.interviewer.kit_turn", fake.kit_turn)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same)
    monkeypatch.setattr(engine, "_speech", no_audio)
    return fake


def _room(template: str = "demo_15") -> dict:
    row = {"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1", "room_url": "", "status": "SCHEDULED",
           "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "candidate_name": "Asha Rao",
                        "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 15,
                        "kit": kits.general_copy("Backend Engineer"), "template": template, "task_id": TASK}}
    db._in_memory["interview_rooms"] = [row]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API."}]
    return row


def _session() -> dict:
    return db._in_memory["interview_rooms"][0]["metadata"]["session"]


def _to_fix() -> dict:
    r = run(engine.start(ROOM, consented=True))
    while r["status"] == "active" and r["stage"]["type"] == "talk":
        r = run(engine.answer(ROOM, r["turn"], "An answer with a concrete example of my own work."))
    assert r["stage"]["type"] == "fix"
    return r


REPRO = '''def test_exactly_1000_gets_the_discount(client):
    r = client.post("/orders", json={"currency": "INR", "items": [{"sku": "a", "unit_price": "1000.00", "quantity": 1}]})
    assert r.json()["discount"] == "100.00"
'''


def _fix_ticket_one(r: dict) -> None:
    """The candidate adds a test that reproduces the bug, runs the tests, fixes it and submits."""
    client, token = TestClient(app), {"X-Workspace-Token": r["workspace"]["token"]}
    client.put(f"/api/rooms/{ROOM}/workspace/file", headers=token, json={"path": "tests/test_boundary.py", "content": REPRO})
    client.post(f"/api/rooms/{ROOM}/workspace/tests", headers=token)
    source = client.get(f"/api/rooms/{ROOM}/workspace/file", params={"path": "shop/pricing.py"}, headers=token).json()["result"]
    client.put(f"/api/rooms/{ROOM}/workspace/file", headers=token,
               json={"path": "shop/pricing.py", "content": source["content"].replace("subtotal > BULK", "subtotal >= BULK")})
    assert client.post(f"/api/rooms/{ROOM}/workspace/submit", headers=token).json()["stage_ended"]


PLAN = {
    "questions": [
        {"text": "You changed the comparison in price_order. Why did an order of exactly one thousand miss the discount "
                 "before, and how did you confirm your fix?",
         "cites": ["T1", "D1"], "competencies": ["debugging", "code_reading", "made_up"],
         "looks_for": ["The comparison left out the threshold itself"], "kind": "work"},
        {"text": "What does test_discount_applies_at_exactly_the_threshold check?", "cites": ["T1"],
         "competencies": ["testing"], "looks_for": ["x"], "kind": "testing"},                     # a hidden test: dropped
        {"text": "Where else would you look for boundary problems like this one?", "cites": ["Z9"],
         "competencies": ["debugging"], "looks_for": ["x"], "kind": "work"},                       # no such fact: dropped
        {"text": "Your new test posts an order of exactly one thousand. Would it have failed before your change, and why?",
         "cites": ["R2", "D2"], "competencies": ["testing"], "looks_for": ["Yes: the discount was missing"],
         "kind": "testing"},
    ],
    "scenario": {"text": "Say a manager wants this shipped in ten minutes, but nobody can tell you whether the discount "
                         "should apply to orders in other currencies. What do you do?",
                 "competencies": ["testing", "debugging"], "looks_for": ["Clarifies or tests before shipping"]},
}


# ── the work record ──────────────────────────────────────────────────────────

T0 = dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.timezone.utc)


def _at(minutes: float) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).isoformat()


def _unit_fix() -> tuple[dict, dict]:
    """A finished coding stage: ticket 1 fixed (with a test added), ticket 2 timed out, ticket 3 never reached,
    and the assistant used twice in pair mode."""
    start = tasks.workspace_files(TASK, list(BUGS), require_validated=False)
    after = start["shop/pricing.py"].replace("subtotal > BULK", "subtotal >= BULK")
    new_test = REPRO
    patch = "".join(difflib.unified_diff(start["shop/pricing.py"].splitlines(True), after.splitlines(True),
                                         fromfile="a/shop/pricing.py", tofile="b/shop/pricing.py"))
    patch += "".join(difflib.unified_diff([], new_test.splitlines(True), fromfile="a/tests/test_edge.py",
                                          tofile="b/tests/test_edge.py"))
    flow = {"stages": [{"type": "fix", "started_at": _at(0), "ai_policy": "pair", "items": [
        {"id": "fix-1", "status": "done", "unlocked_at": _at(0), "ended_at": _at(4)},
        {"id": "fix-2", "status": "timed_out", "unlocked_at": _at(4), "ended_at": _at(9)},
        {"id": "fix-3", "status": "not_reached"}]}]}
    fix = {"task_id": TASK, "closed": True,
           "tickets": [{"item": "fix-1", "bug": "bulk-discount-threshold"}, {"item": "fix-2", "bug": "rounding-half-up"},
                       {"item": "fix-3", "bug": "refund-summary-cache"}],
           "runs": [{"kind": "tests", "at": _at(1.5), "passed": 3, "total": 4},
                    {"kind": "submit", "at": _at(3.5), "ticket": 1, "fixed": True, "bug_fixed": True, "started": True},
                    {"kind": "tests", "at": _at(6), "passed": 5, "total": 5},
                    {"kind": "submit", "at": _at(8), "ticket": 2, "fixed": False, "bug_fixed": False, "started": True}],
           "final": {"changed": ["shop/pricing.py"], "added": ["tests/test_edge.py"], "deleted": [], "patch": patch,
                     "files": {"shop/pricing.py": after, "tests/test_edge.py": new_test}},
           "assistant": {"policy": {"mode": "pair"}, "used": 2, "applied": 1,
                         "hypotheses": {"1": [{"text": "The threshold check uses > so exactly 1000 is left out.", "at": _at(2)}]}}}
    line = next(i for i, t in enumerate(after.splitlines(), 1) if "subtotal >= BULK" in t)
    for n, ex in enumerate([
        {"ticket": 1, "mode": "pair", "message": "Where is the discount applied?", "reply": "Look at price_order.",
         "withheld": True, "patches": []},
        {"ticket": 1, "mode": "pair", "message": "Can you fix the comparison?", "reply": "Use >= for the threshold.",
         "withheld": False, "patches": [{"path": "shop/pricing.py", "find": "subtotal > BULK", "replace": "subtotal >= BULK",
                                         "why": "Include the threshold itself.", "status": "applied", "lines": [line, line]}]},
    ], start=1):
        doc_store.put_doc(assistant.COLLECTION, f"pr:unit-1:A{n:04d}", {"id": f"pr:unit-1:A{n:04d}", "key": "pr:unit-1",
                                                                       "n": n, "label": f"A{n}", "at": _at(2 + n), **ex})
    return fix, flow


def test_the_hunks_of_a_diff_are_read_by_their_counts():
    patch = ("--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,3 @@\n a\n--- not a header\n+b\n c\n"
             "--- a/y.py\n+++ b/y.py\n@@ -0,0 +1,2 @@\n+one\n+two\n")
    got = probe_planner.hunks(patch)
    assert [(h["path"], h["start"], h["lines"]) for h in got] == [
        ("x.py", 1, [" a", "--- not a header", "+b", " c"]), ("y.py", 1, ["+one", "+two"])]


def test_the_work_record_shows_what_they_did_and_nothing_they_werent_shown():
    fix, flow = _unit_fix()
    record = probe_planner.work_record(fix, flow, ("pr", "unit-1"))
    facts = {f["id"]: f for f in record["facts"]}
    assert set(facts) == {"T1", "T2", "D1", "D2", "R1", "R2", "H1", "A1", "A2"}       # ticket 3 never reached
    assert "fixed: the check confirmed it" in facts["T1"]["text"] and "open for 4 minutes" in facts["T1"]["text"]
    assert "submitted 1 time; the last check said it wasn't fixed yet, and its time box ran out" in facts["T2"]["text"]
    assert facts["D1"]["in"] == ["function", "price_order"] and facts["D1"]["ticket"] == 1 and "+" in facts["D1"]["text"]
    assert facts["D2"]["test"] and facts["D2"]["path"] == "tests/test_edge.py"
    assert facts["R1"]["text"] == ("They ran the visible tests 2 times, the first 1.5 minutes into the exercise; "
                                   "the last run: 5 of 5 passed.")
    assert facts["R2"]["text"] == "They added the test file tests/test_edge.py."
    assert "held back code" in facts["A1"]["text"]
    assert "they applied it to line" in facts["A2"]["text"] and "lines" not in facts["A2"]["text"].split("applied it")[1]
    fixed, unfixed = record["tickets"]
    assert fixed["cause"] == BUGS["bulk-discount-threshold"]["root_cause"] and fixed["probes"]
    assert "cause" not in unfixed and "bug" not in unfixed and "probes" not in unfixed
    shown = json.dumps(record["facts"])
    for bug in ("rounding-half-up", "refund-summary-cache"):
        assert bug not in json.dumps(record) and BUGS[bug]["title"] not in shown
        assert BUGS[bug]["root_cause"][:30] not in json.dumps(record)
    assert not any(name in json.dumps(record) for name in HIDDEN)
    assert record["assistant"] == {"mode": "pair", "used": 2, "applied": 1, "dismissed": 0, "suggested": 1}


def test_code_checks_every_planned_question():
    fix, flow = _unit_fix()
    record = probe_planner.work_record(fix, flow, ("pr", "unit-1"))
    allowed = [c["id"] for c in probe_planner.competencies_for(record)]
    ok = {"text": "You changed price_order for ticket 1. What made you sure the threshold itself should get the discount?",
          "cites": ["T1", "D1"], "competencies": ["debugging", "nope"], "looks_for": ["a", "b", "c", "d"], "kind": "work"}
    data = {"questions": [
        ok,
        {**ok, "text": ok["text"].replace("What made", "So what made")},                         # the same question again
        {**ok, "text": "Tell me about ticket 2."},                                                  # not a question
        {**ok, "text": "Did you check ROUND_HALF_EVEN in money.py for ticket 2?", "cites": ["T2"]},  # an unfixed bug's code
        {**ok, "text": "Which hidden tests do you think failed on ticket 2?", "cites": ["T2"]},
        {**ok, "text": "Why did the assistant hold back code until you wrote a hypothesis?", "cites": ["A1", "Q7"],
         "competencies": [], "kind": "assistant"},
        {**ok, "text": "How did you decide what to test after your change to pricing?", "cites": ["R1"], "kind": "testing"},
    ], "scenario": {"text": "Would you ship it", "competencies": ["testing"]}}
    kept, scenario, dropped = probe_planner.check_plan(data, record, allowed, count=3)
    assert [q["cites"] for q in kept] == [["T1", "D1"], ["A1"], ["R1"]]
    assert kept[0]["competencies"] == ["debugging"] and len(kept[0]["looks_for"]) == 3
    assert kept[0]["text"].startswith("You changed price order for ticket 1.")                  # read as words
    assert kept[1]["competencies"] == ["ai_judgment"]                                           # the default for its kind
    assert scenario is None and sorted(set(dropped)) == sorted({
        "repeats another question", "not one spoken question", "names something the candidate wasn't shown",
        "scenario: not one spoken question, or names something the candidate wasn't shown"})


def test_operators_in_spoken_questions_are_said_as_words():
    from app.agents.interviewer import _spoken_clean
    # The markdown cleanup used to drop ">" and leave "using = now".
    assert probe_planner._spoken("Why did you change `>` to `>=` in `price_order`?", 40) == \
        "Why did you change greater than to greater than or equal to in price order?"
    assert _spoken_clean('> Is subtotal < 1000 or != 1000, and why "<=" here?', 40) == \
        "Is subtotal less than 1000 or not equal to 1000, and why less than or equal to here?"
    # An identifier's underscores are said as spaces ("priceorder" before), markdown emphasis still goes.
    assert _spoken_clean("What did you check in price_order and _round_money_ first?", 40) == \
        "What did you check in price order and round money first?"
    # Seen live: an operator named on its own before a full stop was dropped ("instead of .").
    assert _spoken_clean("You changed it to use >= instead of >. Why?", 40) == \
        "You changed it to use greater than or equal to instead of greater than. Why?"
    # File paths stay as written: "test cancel.py" isn't a file they made.
    assert _spoken_clean("You added `tests/test_cancel.py` and edited __init__.py and price_order. Why?", 40) == \
        "You added tests/test_cancel.py and edited __init__.py and price order. Why?"


def test_a_follow_up_lead_in_ends_with_one_full_stop(monkeypatch):
    from app.agents import interviewer
    from app.services import llm_clients

    async def chat(messages, **kwargs):
        return json.dumps({"action": "follow_up", "reason": "vague", "acknowledgement": "You mentioned comparing totals in tests.",
                           "follow_up": "What additional checks would you run on the tax?"})
    monkeypatch.setattr(llm_clients, "groq_chat", chat)
    out = run(interviewer.kit_turn(role_title="Backend Engineer", current={"asked_text": "How did you check it?", "good_answer": []},
                                   answer="I compared totals.", thread=[], follow_ups_used=0, max_follow_ups=1,
                                   allow_follow_up=True, next_text=None, stage="defend"))
    assert out["follow_up"] == "You mentioned comparing totals in tests. What additional checks would you run on the tax?"


def test_without_the_model_the_questions_come_from_the_record(planner):
    fix, flow = _unit_fix()
    record = probe_planner.work_record(fix, flow, ("pr", "unit-1"))
    plan = run(probe_planner.plan_probes(record, role_title="Backend Engineer", seconds=6 * 60))
    assert plan["by"] == "fallback" and plan["error"].startswith("The model failed") and plan["count"] == 3
    probes = plan["probes"]
    assert [p["id"] for p in probes] == ["P1", "P2", "P3", "P4"] and probes[-1]["kind"] == "scenario"
    assert probes[0]["text"].startswith("For ticket 1, you changed the price order function in pricing.py.")
    assert probes[0]["cites"] == ["T1", "D1"] and probes[0]["competencies"] == ["debugging", "code_reading"]
    assert probes[1]["text"].startswith("Let's talk about ticket 2. Where had you got to when time ran out")
    assert probes[2]["cites"] == ["R2", "D2"] and probes[2]["competencies"] == ["testing"]
    assert "assistant suggests a change that makes every test pass" in probes[3]["text"]       # they used the assistant
    assert all(not probe_planner.leaks(p["text"], record) for p in probes)


def test_the_planner_sees_the_record_and_the_causes_of_fixed_tickets_only(planner):
    fix, flow = _unit_fix()
    record = probe_planner.work_record(fix, flow, ("pr", "unit-1"))
    planner.reply = {"questions": [{"text": "You applied the assistant's change to pricing. What did you check first?",
                                    "cites": ["A2"], "competencies": ["ai_judgment"], "looks_for": ["Read it"],
                                    "kind": "assistant"}]}
    plan = run(probe_planner.plan_probes(record, role_title="Backend Engineer", seconds=200,
                                         guidance=["Ask why they trusted the assistant's change."]))
    assert plan["by"] == "mixed" and plan["count"] == 2 and plan["used_guidance"]
    assert [p["by"] for p in plan["probes"]] == ["model", "fallback", "fallback"]
    sent = json.dumps(planner.calls[0])
    assert "Ask why they trusted the assistant" in sent and BUGS["bulk-discount-threshold"]["root_cause"] in sent
    assert BUGS["bulk-discount-threshold"]["probes"][0] in sent
    for bug in ("rounding-half-up", "refund-summary-cache"):
        assert BUGS[bug]["root_cause"][:30] not in sent and not any(p in sent for p in BUGS[bug]["probes"])
    assert not any(name in sent for name in HIDDEN) and "- ai_judgment: Judgment with AI" in planner.calls[0][1]["content"]


def test_a_slow_model_falls_back_in_time(planner):
    fix, flow = _unit_fix()
    record = probe_planner.work_record(fix, flow, ("pr", "unit-1"))

    async def slow(messages):
        await asyncio.sleep(1)
        return "{}", "slow"
    probe_planner._complete = slow
    try:
        plan = run(probe_planner.plan_probes(record, role_title="x", seconds=600, timeout=0.05))
    finally:
        probe_planner._complete = planner
    assert plan["by"] == "fallback" and "longer than 0.05 seconds" in plan["error"] and len(plan["probes"]) == 5


# ── the Defend stage in an interview ─────────────────────────────────────────

def test_an_interview_goes_talk_fix_defend_close(interviewer, planner):
    planner.reply = PLAN
    _room()
    r = _to_fix()
    _fix_ticket_one(r)
    client = TestClient(app)
    first = client.post(f"/api/rooms/{ROOM}/session/continue").json()
    assert first["stage"]["type"] == "defend" and first["progress"] == {"q": 1, "max": 3, "follow_up": False, "stage": "defend"}
    text = first["question"]["text"]
    assert text.startswith(engine.FIX_DONE + " " + engine.DEFEND_INTRO) and "price order" in text
    payload = json.dumps(first)                                  # what the candidate's browser gets
    bug = BUGS["bulk-discount-threshold"]
    assert bug["root_cause"][:30] not in payload and bug["title"] not in payload and "looks_for" not in payload
    assert not any(name in payload for name in HIDDEN) and "The comparison left out" not in payload

    d = _session()["defend"]
    assert d["by"] == "model" and [p["kind"] for p in d["probes"]] == ["work", "testing", "scenario"]
    assert d["probes"][0]["competencies"] == ["debugging", "code_reading"]           # "made_up" isn't the task's
    assert len(d["dropped"]) == 2 and d["record"]["tickets"][0]["fixed"]

    follow = run(engine.answer(ROOM, first["turn"], "The check used greater than, so a thousand was left out."))
    assert follow["question"]["text"].startswith("You mentioned the comparison.") and follow["progress"]["follow_up"]
    decided = interviewer.calls[-1]
    assert decided["stage"] == "defend" and decided["max_follow_ups"] == engine.DEFEND_MAX_FOLLOW_UPS
    assert decided["current"]["good_answer"] == ["The comparison left out the threshold itself"]
    assert decided["current"]["facts"].startswith("T1: Ticket 1") and "D1: Their change to shop/pricing.py" in decided["current"]["facts"]
    assert decided["next_text"] == d["probes"][1]["text"]

    second = run(engine.answer(ROOM, follow["turn"], "My new test for exactly a thousand failed before and passed after."))
    assert second["question"]["text"] == "Thanks. " + d["probes"][1]["text"] and second["progress"]["q"] == 2
    third = run(engine.answer(ROOM, second["turn"], "Yes, it failed with no discount at exactly a thousand."))
    assert third["question"]["text"].startswith("Thanks. Last one, a hypothetical. Say a manager wants this shipped")
    close = run(engine.answer(ROOM, third["turn"], "I'd ask finance first, and ship the part I'm sure of with a test."))
    assert close["stage"]["type"] == "close"
    assert close["question"]["text"] == "Thanks. That's all my questions. " + engine.CLOSE_PROMPT
    assert run(engine.answer(ROOM, close["turn"], "No, thanks."))["status"] == "ended"

    session = _session()
    defend = [h for h in session["history"] if h.get("stage") == "defend"]
    assert [(h["probe"], h["kind"]) for h in defend] == [("P1", "probe"), ("P1", "follow_up"), ("P2", "probe"), ("P3", "probe")]
    asked = [t for t in session["transcript"] if t.get("stage") == "defend" and t["speaker"] == "interviewer"]
    assert [t["probe"] for t in asked] == ["P1", "P1", "P2", "P3"] and asked[1]["reason"] == "vague"
    log = [(s["type"], s["end_reason"]) for s in session["stages"]["stages"]]
    assert log == [("talk", "required_done"), ("fix", "required_done"), ("defend", "required_done"), ("close", "candidate_done")]

    staff = run(engine.monitor(ROOM))["session"]["defend"]
    assert [p["answers"] for p in staff["probes"]] == [2, 1, 1] and not staff["active"]
    assert staff["probes"][0]["cites"][0]["id"] == "T1" and staff["probes"][0]["cites"][1]["text"].startswith("Their change")
    assert [x["action"] for x in staff["decisions"]] == ["follow_up", "next", "next"]
    assert staff["competency_names"]["code_reading"] == "Code reading"                     # names for the staff view


def test_when_planning_fails_defend_still_asks_questions_from_the_record(interviewer, planner):
    _room()
    _fix_ticket_one(_to_fix())
    first = TestClient(app).post(f"/api/rooms/{ROOM}/session/continue").json()
    d = _session()["defend"]
    assert d["by"] == "fallback" and d["error"] and first["stage"]["type"] == "defend"
    assert d["probes"][0]["text"] in first["question"]["text"] and "ticket 1" in d["probes"][0]["text"]


def test_a_note_from_the_team_shapes_the_plan(interviewer, planner):
    planner.reply = PLAN
    _room()
    r = _to_fix()
    run(staff_notes.add(ROOM, "Ask how they'd stop this coming back.", {"email": "manager@talentops.local", "role": "hiring_manager"}))
    _fix_ticket_one(r)
    first = TestClient(app).post(f"/api/rooms/{ROOM}/session/continue").json()
    assert "Ask how they'd stop this coming back." in json.dumps(planner.calls[-1])
    note = run(staff_notes.for_room(ROOM))[0]
    assert note["status"] == "applied" and note["applied_turn"] == first["turn"]


def test_defend_is_skipped_without_time_or_a_coding_stage(interviewer, planner, monkeypatch):
    _room()
    r = _to_fix()
    _fix_ticket_one(r)
    row = db._in_memory["interview_rooms"][0]
    defend = next(s for s in row["metadata"]["session"]["stages"]["stages"] if s["type"] == "defend")
    defend["deadline"] = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=30)).isoformat()
    after = TestClient(app).post(f"/api/rooms/{ROOM}/session/continue").json()
    assert after["stage"]["type"] == "close" and after["question"]["text"].startswith(engine.FIX_DONE)
    assert defend["end_reason"] == "time_up" and "defend" not in _session() and not planner.calls

    from app.workspace.runner import SandboxError

    async def no_sandbox(*args, **kwargs):
        raise SandboxError("Vercel Sandbox is down.")
    monkeypatch.setattr(controller, "open_fix", no_sandbox)
    _room()
    r = run(engine.start(ROOM, consented=True))
    while r["status"] == "active" and r["stage"]["type"] == "talk":
        r = run(engine.answer(ROOM, r["turn"], "An answer with a concrete example of my own work."))
    assert r["stage"]["type"] == "close"
    reasons = {s["type"]: s["end_reason"] for s in _session()["stages"]["stages"]}
    assert reasons["fix"] == reasons["defend"] == "not_available"


def test_a_second_request_waits_for_the_plan_instead_of_planning_again(interviewer, planner, monkeypatch):
    planner.reply = PLAN
    _room()
    _fix_ticket_one(_to_fix())
    row = db._in_memory["interview_rooms"][0]
    row["metadata"]["session"]["processing"] = {"turn": 9, "at": dt.datetime.now(dt.timezone.utc).isoformat(), "what": "next_stage"}
    monkeypatch.setattr(engine, "NEXT_STAGE_WAIT_SEC", 3)
    assert run(engine.monitor(ROOM))["session"]["thinking_about"] == "next_stage"        # observers see it's planning

    async def both():
        async def other_request_finishes():
            await asyncio.sleep(0.3)
            row["metadata"]["session"].update(current_kind="probe", current_text="Planned elsewhere?", processing=None)
        waiting = asyncio.create_task(engine.continue_after_fix(ROOM))
        await other_request_finishes()
        return await waiting
    got = run(both())
    assert got["resumed"] and got["question"]["text"] == "Planned elsewhere?" and not planner.calls


# ── scoring ──────────────────────────────────────────────────────────────────

def _graded(debug_state: str = "fixed") -> dict:
    return {"version": 1, "status": "graded", "ran": True, "started": True, "test_runs": 2,
            "tickets": [{"n": 1, "bug": "bulk-discount-threshold", "difficulty": 1, "state": debug_state, "submitted": True,
                         "tests_passed": 2, "tests_total": 2}],
            "own_tests": {"files": ["tests/test_boundary.py"], "total": 1, "passed": 1,
                          "reproducing": ["test_exactly_1000_gets_the_discount"], "checked": True},
            "regressions": [], "regression_count": 0}


def _judged(ratings: dict, spread: int = 0) -> dict:
    return {cid: {"rating": r, "confidence": "high" if r else "none", "spread": spread if r else None, "judges": 3,
                  "rated_by": 3 if r else 0, "votes": [{"judge": f"m{i}", "rating": r} for i in range(3)],
                  "evidence": [{"id": "T9:0-5", "turn": 9, "quote": "first"}] if r else [], "rationale": f"rated {r}"}
            for cid, r in ratings.items()}


def test_tests_and_defend_blend_60_40_and_a_gap_asks_for_a_person():
    comps = tasks.manifest(TASK)["competencies"]
    defended = _judged({"debugging": 2, "testing": 3, "code_reading": 3, "ai_judgment": None})
    rows, results = scoring.coding_part(_graded(), comps, defended, {"debugging", "testing", "code_reading"})
    assert [r["id"] for r in rows] == ["task.debugging", "task.testing", "task.code_reading"]   # AI: never asked
    assert abs(sum(r["weight"] for r in rows) - 1) < 1e-9
    debugging = results["task.debugging"]
    assert debugging["parts"] == {"tests": 4.0, "defend": 2} and debugging["rating"] == 3.2   # 0.6 × 4 + 0.4 × 2
    assert debugging["basis"] == "tests+defend" and debugging["confidence"] == "high" and debugging["facts"]
    assert results["task.testing"]["rating"] == 3.0
    reading = results["task.code_reading"]
    assert (reading["basis"], reading["rating"], reading["evidence"][0]["id"]) == ("defend", 3, "T9:0-5")
    gap = scoring.defend_review(results, rows)
    assert len(gap) == 1 and "Explanation gap on “Debugging” (coding task): the tests measured 4/4, the Defend answers 2/4" in gap[0]

    # Without Defend, only what the tests measure joins, as before.
    rows, results = scoring.coding_part(_graded(), comps)
    assert [r["id"] for r in rows] == ["task.debugging", "task.testing"] and results["task.debugging"]["basis"] == "tests"
    # Defend asked but found no evidence: the tests stand alone, and the report says so.
    rows, results = scoring.coding_part(_graded(), comps, _judged({"debugging": None}), {"debugging"})
    assert results["task.debugging"]["rating"] == 4.0 and "no verifiable evidence" in results["task.debugging"]["defend_rationale"]


def test_the_evaluation_waits_out_short_rate_limits(monkeypatch):
    from app.agents import evaluator_v2
    from app.services import llm_clients
    seen = []

    async def body(**kwargs):
        seen.append(llm_clients.RATE_LIMIT_PATIENCE.get())
        return {}
    monkeypatch.setattr(evaluator_v2, "_evaluate", body)
    run(evaluator_v2.evaluate(role_title="x", rubric={}, session=None, turns=[], kit=None))
    token = llm_clients.RATE_LIMIT_PATIENCE.set(45.0)                    # a golden-set run allows more: kept
    try:
        run(evaluator_v2.evaluate(role_title="x", rubric={}, session=None, turns=[], kit=None))
    finally:
        llm_clients.RATE_LIMIT_PATIENCE.reset(token)
    assert seen == [evaluator_v2.RATE_LIMIT_PATIENCE_SEC, 45.0]


def test_a_must_have_split_counts_on_the_blended_rating():
    comps = [{"id": "task.debugging", "name": "Debugging", "must_have": True, "source": "coding"}]
    votes = [{"judge": "m1", "rating": 1}, {"judge": "m2", "rating": 4}]
    near = {"task.debugging": {"rating": 2.8, "parts": {"tests": 3.0, "defend": 2.5}, "spread": 1, "votes": votes}}
    assert any("blended with the tests' 3" in w for w in scoring.needs_human_review(near, comps, "Hire", []))
    sure = {"task.debugging": {"rating": 3.6, "parts": {"tests": 4.0}, "spread": 1,
                               "votes": [{"judge": "m1", "rating": 3}, {"judge": "m2", "rating": 4}]}}
    assert scoring.needs_human_review(sure, comps, "Hire", []) == []            # 3.6 and 4.0: both above the bar


def test_the_evaluation_rates_talk_with_the_kit_and_defend_with_the_task(interviewer, planner, monkeypatch):
    planner.reply = PLAN
    _room()
    _fix_ticket_one(_to_fix())
    first = TestClient(app).post(f"/api/rooms/{ROOM}/session/continue").json()
    r = run(engine.answer(ROOM, first["turn"], "The check used greater than, so exactly a thousand was left out."))
    while r["status"] == "active":
        r = run(engine.answer(ROOM, r["turn"], "No, thanks." if r["stage"]["type"] == "close" else
                              "I wrote a test for exactly a thousand that failed before the fix and passed after."))

    seen: dict = {"kit": [], "task": []}

    async def run_judge(model, *, role_title, competencies, answers):
        seen["kit"].append(answers)
        turn = answers[0]["turn"]
        quotes = [{"id": f"T{turn}:0-5", "turn": turn, "quote": "first"}, {"id": f"T{turn}:6-9", "turn": turn, "quote": "two"}]
        return {"judge": model, "model": model, "status": "ok", "dropped": 0,
                "ratings": {c["id"]: {"rating": 3, "rationale": "ok", "evidence": quotes} for c in competencies}}

    async def run_task_judge(model, *, role_title, competencies, answers, record, assistant=""):
        seen["task"].append((answers, record, [c["id"] for c in competencies]))
        turn = answers[0]["turn"]
        quotes = [{"id": f"T{turn}:0-5", "turn": turn, "quote": "first"}, {"id": f"T{turn}:6-9", "turn": turn, "quote": "two"}]
        rating = {"debugging": 2, "testing": 3, "code_reading": 3}
        return {"judge": model, "model": model, "status": "ok", "dropped": 0,
                "ratings": {c["id"]: {"rating": rating.get(c["id"]), "rationale": "ok", "evidence": quotes}
                            for c in competencies}}

    async def write_summary(model, **kwargs):
        return {"summary": "Summary.", "strengths": [], "concerns": []}
    monkeypatch.setattr(judges, "run_judge", run_judge)
    monkeypatch.setattr(judges, "run_task_judge", run_task_judge)
    monkeypatch.setattr(judges, "write_summary", write_summary)
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")
    monkeypatch.setattr("app.agents.evaluator_agent._get_embedder", lambda: (_ for _ in ()).throw(RuntimeError("no embedder")))
    db._in_memory["scorecards"] = []
    assert run(engine.evaluate_room(ROOM)) == {"status": "complete"}

    assert len(seen["kit"]) == len(seen["task"]) == 3
    assert all(a.get("stage") == "talk" for a in seen["kit"][0])                  # the questions everyone gets
    task_answers, record, comps = seen["task"][0]
    assert [a["probe"] for a in task_answers] == ["P1", "P1", "P2", "P3"] and comps == ["debugging", "testing", "code_reading"]
    assert "D1: Their change to shop/pricing.py" in record and BUGS["bulk-discount-threshold"]["root_cause"] in record
    assert task_answers[0]["competencies"] == ["Debugging", "Code reading"]

    card = db._in_memory["scorecards"][0]
    rows = {d["competency_id"]: d for d in card["detailed_competencies"]}
    assert rows["task.debugging"]["basis"] == "tests+defend" and rows["task.debugging"]["rating"] == 3.2
    assert rows["task.debugging"]["parts"] == {"tests": 4.0, "defend": 2.0}
    assert rows["task.code_reading"]["basis"] == "defend" and "task.ai_judgment" not in rows
    v2 = card["scorecard"]["v2"]
    assert v2["rules"]["measured_share"] == 0.6 and v2["defend"]["by"] == "model"
    assert v2["defend"]["competency_names"]["debugging"] == "Debugging"
    assert [p["turns"] for p in v2["defend"]["probes"]] == [[4, 5], [6], [7]]                # after 3 Talk answers
    assert any(reason.startswith("Explanation gap on “Debugging”") for reason in v2["review_reasons"])
    notes = card["full_transcript_evaluations"]
    assert [n["stage"] for n in notes].count("defend") == 4 and notes[-1]["probe"] == "P3"


# ── practice ─────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def test_staff_see_the_defend_questions_for_a_finished_practice_run(client, planner):
    token = client.post("/api/auth/login", json={"email": "manager@talentops.local", "password": PASSWORD}).json()["token"]
    manager = {"Authorization": f"Bearer {token}"}
    pid = client.post(f"/api/tasks/{TASK}/practice", headers=manager).json()["id"]
    assert client.post(f"/api/practice/{pid}/defend", headers=manager).status_code == 409        # still running
    source = client.get(f"/api/practice/{pid}/file", params={"path": "shop/pricing.py"}, headers=manager).json()["result"]
    client.put(f"/api/practice/{pid}/file", headers=manager,
               json={"path": "shop/pricing.py", "content": source["content"].replace("subtotal > BULK", "subtotal >= BULK")})
    client.post(f"/api/practice/{pid}/submit", headers=manager)
    client.post(f"/api/practice/{pid}/done", headers=manager)

    planned = client.post(f"/api/practice/{pid}/defend", headers=manager).json()
    assert planned["by"] == "fallback" and planned["probes"][-1]["kind"] == "scenario"
    assert planned["competency_names"]["testing"] == "Testing"
    t1 = planned["probes"][0]["cites"][0]
    assert {k: t1[k] for k in ("id", "text", "kind", "ticket")} == {"id": "T1", "text": planned["facts"][0]["text"], "kind": "ticket", "ticket": 1}
    assert t1["at"] == planned["facts"][0]["at"] and t1["at"]                              # when ticket 1 opened, for the replay
    assert [f["id"] for f in planned["facts"]][:2] == ["T1", "T2"]                        # ticket 2 opened as 1 was fixed
    again = client.post(f"/api/practice/{pid}/defend", headers=manager).json()
    assert again["planned_at"] == planned["planned_at"] and len(planner.calls) == 1          # planned once
