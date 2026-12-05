"""The Fix stage, end to end on the local runner: an interview goes Talk → Fix → Close, the candidate
works through tickets in a real workspace, and staff can practise a task. Hidden tests, bug ids and
root causes never reach the candidate."""
from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import settings
from app.main import app
from app.rooms import interview_engine as engine
from app.rooms import stages
from app.services import doc_store
from app.services import interview_kits as kits
from app.services.database import db
from app.workspace import controller, tasks

ROOM = "room-fix-1"
PASSWORD = "Test-only-password-123"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def local_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(controller, "MIN_SUBMIT_INTERVAL_S", 0)
    monkeypatch.setattr(controller, "MIN_TEST_INTERVAL_S", 0)


@pytest.fixture
def interviewer(monkeypatch):
    async def next_question(**kwargs):
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Thanks.", "follow_up": ""}

    async def no_audio(text):
        return {}

    async def same(template, resume, role):
        return template
    monkeypatch.setattr("app.agents.interviewer.kit_turn", next_question)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same)
    monkeypatch.setattr(engine, "_speech", no_audio)


def _room(template: str = "coding_15") -> dict:
    kit = kits.general_copy("Backend Engineer")
    row = {"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1", "room_url": "", "status": "SCHEDULED",
           "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "candidate_name": "Asha Rao",
                        "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 15, "kit": kit,
                        "template": template, "task_id": "py-fastapi-orders"}}
    db._in_memory["interview_rooms"] = [row]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API."}]
    return row


def _to_fix() -> dict:
    r = run(engine.start(ROOM, consented=True))
    while r["status"] == "active" and r["stage"]["type"] == "talk":
        r = run(engine.answer(ROOM, r["turn"], "An answer with a concrete example of my own work."))
    return r


def test_an_interview_goes_talk_fix_close_and_keeps_the_candidates_changes(interviewer):
    _room()
    r = _to_fix()
    assert r["stage"]["type"] == "fix" and r["workspace"]["token"]
    assert "coding exercise" in r["question"]["text"] and "Submit fix" in r["question"]["text"]
    with pytest.raises(engine.SessionError) as busy:
        run(engine.answer(ROOM, r["turn"], "talking during the exercise"))
    assert busy.value.reason == "in_fix"

    client, token = TestClient(app), {"X-Workspace-Token": r["workspace"]["token"]}
    assert client.get(f"/api/rooms/{ROOM}/workspace", headers={"X-Workspace-Token": "wrong"}).status_code == 403
    view = client.get(f"/api/rooms/{ROOM}/workspace", headers=token).json()["view"]
    assert [t["status"] for t in view["tickets"]] == ["active"] and view["stage"]["active"]
    assert set(view["tickets"][0]) == {"n", "status", "title", "body"}                  # customer text only
    blob = json.dumps(view)
    assert "bulk-discount-threshold" not in blob and "Discount boundary" not in blob

    files = client.get(f"/api/rooms/{ROOM}/workspace/files", headers=token).json()["result"]["files"]
    assert "shop/pricing.py" in {f["path"] for f in files} and not any("hidden" in f["path"] for f in files)
    tests = client.post(f"/api/rooms/{ROOM}/workspace/tests", headers=token).json()["result"]
    assert (tests["passed"], tests["total"]) == (3, 4)
    early = client.post(f"/api/rooms/{ROOM}/workspace/submit", headers=token).json()
    assert early["result"] == {"fixed": False, "ticket": 1, "message": "The problem in ticket 1 isn't fixed yet."}
    assert "test_discount" not in json.dumps(early)                                    # hidden test names stay hidden

    source = client.get(f"/api/rooms/{ROOM}/workspace/file", params={"path": "shop/pricing.py"}, headers=token).json()["result"]
    stale = client.put(f"/api/rooms/{ROOM}/workspace/file", headers=token,
                       json={"path": "shop/pricing.py", "content": "x", "base_hash": "0" * 16})
    assert stale.status_code == 409                                                    # changed elsewhere: not overwritten
    fixed_source = source["content"].replace("subtotal > BULK", "subtotal >= BULK")
    saved = client.put(f"/api/rooms/{ROOM}/workspace/file", headers=token,
                       json={"path": "shop/pricing.py", "content": fixed_source, "base_hash": source["hash"]}).json()
    assert saved["result"]["hash"] != source["hash"]
    done = client.post(f"/api/rooms/{ROOM}/workspace/submit", headers=token).json()
    assert done["result"]["fixed"] and done["result"]["message"] == "Ticket 1 is fixed. That was the last ticket."
    assert done["stage_ended"] and done["view"]["closed"]

    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    assert session["fix"]["final"]["changed"] == ["shop/pricing.py"] and "subtotal >= BULK" in session["fix"]["final"]["patch"]
    staff = run(engine.monitor(ROOM))["session"]["fix"]
    assert staff["tickets"][0]["bug_title"] == "Discount boundary" and staff["final"]["changed"] == ["shop/pricing.py"]

    after = client.post(f"/api/rooms/{ROOM}/session/continue").json()
    assert after["stage"]["type"] == "close" and after["question"]["text"].startswith("Thanks, that's the end of the coding exercise.")
    ended = run(engine.answer(ROOM, after["turn"], "No, thanks."))
    assert ended["status"] == "ended" and ended["questions_answered"] == 3
    assert client.get(f"/api/rooms/{ROOM}/workspace", headers=token).status_code == 409


def test_time_running_out_ends_the_stage_and_the_interview_carries_on(interviewer):
    _room("coding_30")
    r = _to_fix()
    token = {"X-Workspace-Token": r["workspace"]["token"]}
    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    fix_stage = controller.fix_stage(session["stages"])
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)).isoformat()
    fix_stage["items"][0]["deadline"] = past                                           # ticket 1's time box is over
    client = TestClient(app)
    view = client.get(f"/api/rooms/{ROOM}/workspace", headers=token).json()["view"]
    assert [t["status"] for t in view["tickets"]] == ["timed_out", "active", "locked"]
    assert view["tickets"][1]["title"] == "Invoice tax is one paisa lower than our accountants calculate"
    assert "title" not in view["tickets"][2]                                           # not open yet

    fix_stage["deadline"] = past                                                        # the stage's time is up
    resumed = run(engine.start(ROOM, consented=True))                                   # a refresh right then
    assert resumed["stage"]["type"] == "close" and "end of the coding exercise" in resumed["question"]["text"]
    out = client.get(f"/api/rooms/{ROOM}/workspace", headers=token)
    assert out.status_code == 403 or out.json()["stage_ended"]
    assert db._in_memory["interview_rooms"][0]["metadata"]["session"]["fix"]["closed"]   # box deleted, changes kept
    assert client.post(f"/api/rooms/{ROOM}/session/continue").json()["stage"]["type"] == "close"   # idempotent


def test_a_workspace_that_cant_open_is_skipped_and_noted(interviewer, monkeypatch):
    _room()

    async def broken(*args, **kwargs):
        raise controller.FixError(503, "sandbox down")
    monkeypatch.setattr(controller, "open_fix", broken)
    r = _to_fix()
    assert r["stage"]["type"] == "close"                                               # straight to Close
    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    assert session["problems"][0]["message"] == "sandbox down"
    assert session["stages"]["stages"][1] == {**session["stages"]["stages"][1], "type": "fix", "end_reason": "not_available"}


def test_overlapping_requests_dont_undo_each_other():
    """perform() applies each change to a freshly loaded copy: a fixed ticket survives a slower test run."""
    flow = stages.begin(stages.build("practice"), dt.datetime.now(dt.timezone.utc))
    fix = {"task_id": "py-fastapi-orders", "workspace": {"box": {"session_id": "s1"}}, "tickets": [], "runs": []}
    store = {"fix": fix, "flow": flow}

    class Host:
        async def load(self):
            return json.loads(json.dumps(store["fix"])), json.loads(json.dumps(store["flow"])), {}

        async def save(self, f, fl, ctx):
            store.update(fix=f, flow=fl)

    async def slow_tests(f, fl):
        # meanwhile, another request fixed ticket 1 and saved
        other = json.loads(json.dumps(store["flow"]))
        stages.item_done(other, dt.datetime.now(dt.timezone.utc), "fix-1")
        store["flow"] = other
        f["runs"].append({"kind": "tests", "t": 0, "passed": 4, "failed": 0, "total": 4})
        return {"passed": 4}
    controller_run_tests = controller.run_tests
    try:
        controller.run_tests = slow_tests
        fix["tickets"] = [{"item": "fix-1", "bug": "bulk-discount-threshold"},
                          {"item": "fix-2", "bug": "rounding-half-up"}, {"item": "fix-3", "bug": "refund-summary-cache"}]
        out = run(controller.perform(Host(), "tests"))
    finally:
        controller.run_tests = controller_run_tests
    assert [t["status"] for t in out["view"]["tickets"]] == ["done", "active", "locked"]  # the other request's fix kept
    assert len(store["fix"]["runs"]) == 1                                               # and this run recorded


# ── staff practice ───────────────────────────────────────────────────────────

@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_staff_can_practise_a_task_through_its_ticket_ladder(client):
    manager, recruiter = _login(client, "manager@talentops.local"), _login(client, "recruiter@talentops.local")
    listing = client.get("/api/tasks", headers=manager).json()
    task = next(x for x in listing["tasks"] if x["id"] == "py-fastapi-orders")      # the bank has several tasks
    assert listing["runner"] == "local" and task["slots"] == [1, 2, 3] and "tickets" not in task
    first = task["bugs"][0]
    assert first["ticket_title"] == "Bulk discount missing at exactly ₹1,000" and first["base"] and first["validated"]
    assert "root_cause" not in first and "edits" not in first                         # staff never see the answers
    assert task["ladders"]["usable"] >= 1 and task["ladders"]["validated"] >= task["ladders"]["usable"]

    opened = client.post("/api/tasks/py-fastapi-orders/practice", headers=manager).json()
    pid = opened["id"]
    assert [t["status"] for t in opened["view"]["tickets"]] == ["active", "locked", "locked"]
    assert client.get(f"/api/practice/{pid}", headers=recruiter).status_code == 404   # someone else's run

    source = client.get(f"/api/practice/{pid}/file", params={"path": "shop/pricing.py"}, headers=manager).json()["result"]
    client.put(f"/api/practice/{pid}/file", headers=manager,
               json={"path": "shop/pricing.py", "content": source["content"].replace("subtotal > BULK", "subtotal >= BULK")})
    step = client.post(f"/api/practice/{pid}/submit", headers=manager).json()
    assert step["result"]["message"] == "Ticket 1 is fixed. Ticket 2 is open."
    assert [t["status"] for t in step["view"]["tickets"]] == ["done", "active", "locked"]
    again = client.post("/api/tasks/py-fastapi-orders/practice", headers=manager).json()
    assert again["id"] == pid and again["view"]["tickets"][0]["status"] == "done"    # reopening resumes

    finished = client.post(f"/api/practice/{pid}/done", headers=manager).json()
    assert finished["stage_ended"] and finished["view"]["closed"]
    assert [t["status"] for t in finished["view"]["tickets"]] == ["done", "skipped", "not_reached"]
    assert client.delete(f"/api/practice/{pid}", headers=manager).json() == {"ok": True}
    assert doc_store.get_doc("practice_workspaces", pid) is None


def test_trying_a_task_again_after_the_practice_time_ran_out_starts_fresh(client):
    manager = _login(client, "manager@talentops.local")
    pid = client.post("/api/tasks/py-fastapi-orders/practice", headers=manager).json()["id"]
    batch = {"client_id": "browser01", "seq": 1, "sent_at": 1000, "events": [{"type": "open", "t": 900, "path": "README.md"}]}
    assert client.post(f"/api/practice/{pid}/events", headers=manager, json=batch).json() == {"stored": 1}
    doc = doc_store.get_doc("practice_workspaces", pid)
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)).isoformat()
    doc["flow"]["deadline"] = doc["flow"]["stages"][0]["deadline"] = past                # yesterday's run
    doc_store.put_doc("practice_workspaces", pid, doc)
    again = client.post("/api/tasks/py-fastapi-orders/practice", headers=manager).json()
    assert not again["stage_ended"] and again["view"]["stage"]["active"]
    assert [t["status"] for t in again["view"]["tickets"]] == ["active", "locked", "locked"]
    assert client.get(f"/api/practice/{pid}/replay", headers=manager).json()["events"] == []   # a log of its own
    client.delete(f"/api/practice/{pid}", headers=manager)


def test_coding_formats_need_a_sandbox_runner(client, monkeypatch):
    recruiter = _login(client, "recruiter@talentops.local")
    formats = {f["id"]: f for f in client.get("/api/interviews/formats", headers=recruiter).json()["formats"]}
    assert formats["screen_30"]["available"] and formats["demo_15"]["available"]
    monkeypatch.setattr("app.workspace.runner.runner_kind", lambda: "none")           # e.g. production without Vercel
    formats = {f["id"]: f for f in client.get("/api/interviews/formats", headers=recruiter).json()["formats"]}
    assert not formats["screen_30"]["available"] and "sandbox" in formats["screen_30"]["missing"]
    assert formats["screen_30"]["waiting_for"] == "Vercel Sandbox" and formats["qa"]["available"]


def test_a_store_that_hands_back_its_own_objects_records_each_run_once(monkeypatch):
    """Like the in-memory development database: load() returns the stored objects themselves."""
    flow = stages.begin(stages.build("practice"), dt.datetime.now(dt.timezone.utc))
    fix = {"task_id": "py-fastapi-orders", "workspace": {"box": {"session_id": "s1"}}, "runs": [],
           "tickets": [{"item": "fix-1", "bug": "bulk-discount-threshold"},
                       {"item": "fix-2", "bug": "rounding-half-up"}, {"item": "fix-3", "bug": "refund-summary-cache"}]}
    store = {"fix": fix, "flow": flow}

    class SharedHost:
        async def load(self):
            return store["fix"], store["flow"], {}

        async def save(self, f, fl, ctx):
            store.update(fix=f, flow=fl)

    async def fake_tests(f, fl):
        f["runs"].append({"kind": "tests", "t": 0, "passed": 3, "failed": 1, "total": 4})
        return {"passed": 3}

    async def fake_submit(f, fl):
        f["runs"].append({"kind": "submit", "t": 0, "ticket": 1, "fixed": True})
        stages.item_done(fl, dt.datetime.now(dt.timezone.utc), "fix-1")
        return {"fixed": True, "ticket": 1, "item": "fix-1", "message": "Ticket 1 is fixed."}
    monkeypatch.setattr(controller, "run_tests", fake_tests)
    monkeypatch.setattr(controller, "submit", fake_submit)
    run(controller.perform(SharedHost(), "tests"))
    out = run(controller.perform(SharedHost(), "submit"))
    assert [r["kind"] for r in store["fix"]["runs"]] == ["tests", "submit"]           # each recorded once
    assert [t["status"] for t in out["view"]["tickets"]] == ["done", "active", "locked"]


def test_the_coding_stage_is_logged_and_replayed_for_reviewers(interviewer):
    _room()
    r = _to_fix()
    client, token = TestClient(app), {"X-Workspace-Token": r["workspace"]["token"]}
    batch = {"client_id": "browser01", "seq": 1, "sent_at": 1000,
             "events": [{"type": "open", "t": 900, "path": "shop/pricing.py"}, {"type": "focus", "t": 950, "state": "hidden"}]}
    url = f"/api/rooms/{ROOM}/workspace/events"
    assert client.post(url, headers={"X-Workspace-Token": "wrong"}, json=batch).status_code == 403
    assert client.post(url, headers=token, json=batch).json() == {"stored": 2}
    assert client.post(f"/api/rooms/{ROOM}/workspace/tests", headers=token).json()["result"]["total"] == 4
    assert client.post(f"/api/rooms/{ROOM}/workspace/done", headers=token).json()["stage_ended"]
    assert client.post(url, headers=token, json={**batch, "seq": 2}).json() == {"stored": 2}   # the last batch, just after
    flow = db._in_memory["interview_rooms"][0]["metadata"]["session"]["stages"]
    controller.fix_stage(flow)["ended_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=20)).isoformat()
    assert client.post(url, headers=token, json={**batch, "seq": 3}).status_code == 410            # but not much later

    auth._invalidate_cache()
    manager = {"Authorization": "Bearer " + client.post("/api/auth/login", json={
        "email": "manager@talentops.local", "password": PASSWORD}).json()["token"]}
    assert client.get(f"/api/rooms/{ROOM}/replay").status_code == 401                   # reviewers only
    replay = client.get(f"/api/rooms/{ROOM}/replay", headers=manager).json()
    assert [e["type"] for e in replay["events"]].count("focus") == 2 and "tests" in [e["type"] for e in replay["events"]]
    assert replay["stage"]["end_reason"] == "candidate_done" and replay["tickets"][0]["bug_title"] == "Discount boundary"
    assert replay["transcript"] and all(t["at"] for t in replay["transcript"])          # timed, for linking later
    summary = client.get(f"/api/rooms/{ROOM}/replay", params={"summary": "true"}, headers=manager).json()
    assert summary["closed"] and [r["kind"] for r in summary["runs"]] == ["tests"]
    # How they worked, for the review page, each fact at its moment in the replay (build item 13).
    worked = summary["behavior"]
    run_event = next(e for e in replay["events"] if e["type"] == "tests")
    assert [(r["kind"], r["total"], r["at_ms"]) for r in worked["runs"]] == [("tests", 4, run_event["at_ms"])]
    assert worked["testing"]["before_changing"] is True and worked["tickets"][0]["test_runs"] == 1
    assert {s["type"] for s in summary["stages"]} >= {"talk", "fix"} and all(s["label"] for s in summary["stages"])


def test_observers_mirror_the_coding_stage_as_it_happens(interviewer, monkeypatch):
    _room()
    client, url = TestClient(app), f"/api/rooms/{ROOM}/live"
    auth._invalidate_cache()
    manager = {"Authorization": "Bearer " + client.post("/api/auth/login", json={
        "email": "manager@talentops.local", "password": PASSWORD}).json()["token"]}
    assert client.get(url).status_code == 401                                           # staff only
    assert client.get(url, headers=manager).json()["detail"]["reason"] == "no_fix"      # nothing to watch yet
    r = _to_fix()
    token = {"X-Workspace-Token": r["workspace"]["token"]}
    batch = {"client_id": "browser01", "seq": 1, "sent_at": 1000, "events": [{"type": "open", "t": 900, "path": "shop/pricing.py"}]}
    client.post(f"/api/rooms/{ROOM}/workspace/events", headers=token, json=batch)

    # The first poll: the files the candidate started from, and everything so far.
    first = client.get(url, headers=manager).json()
    shown = client.get(f"/api/rooms/{ROOM}/workspace/file", params={"path": "shop/pricing.py"}, headers=token).json()
    assert first["full"] and first["start"]["shop/pricing.py"] == shown["result"]["content"]
    assert [d["seq"] for d in first["docs"]] == [1] and first["exchanges"] == [] and not first["truncated"]
    assert not any(p.startswith(f"{tasks.HIDDEN_DIR}/") for p in first["start"])           # never the hidden tests

    # Later polls send the last cursor back and get only what was written since (here with no overlap).
    monkeypatch.setattr(engine, "LIVE_OVERLAP_S", 0)
    client.post(f"/api/rooms/{ROOM}/workspace/events", headers=token, json={**batch, "seq": 2, "events": [
        {"type": "edit", "t": 1500, "path": "shop/pricing.py", "v": 2, "changes": [{"o": 0, "l": 0, "x": "# fixing\n"}]}]})
    client.post(f"/api/rooms/{ROOM}/workspace/tests", headers=token)
    rooms, db._in_memory["interview_rooms"] = db._in_memory["interview_rooms"], []       # a later poll never loads the room
    later = client.get(url, params={"since": first["cursor"]}, headers=manager).json()
    db._in_memory["interview_rooms"] = rooms
    assert not later["full"] and "start" not in later
    assert [d.get("seq") or d["events"][0]["type"] for d in later["docs"]] == [2, "tests"]
    assert client.get(url, params={"since": later["cursor"]}, headers=manager).json()["docs"] == []
    assert client.get(url, params={"since": "yesterday-ish"}, headers=manager).status_code == 422


# ── final grading feeds the evaluation (item 10) ─────────────────────────────

REPRO = '''def test_exactly_1000_gets_the_discount(client):
    r = client.post("/orders", json={"currency": "INR", "items": [{"sku": "a", "unit_price": "1000.00", "quantity": 1}]})
    assert r.json()["discount"] == "100.00"
'''


def _fake_evaluation(monkeypatch):
    from app.agents import judges

    async def run_judge(model, *, role_title, competencies, answers):
        turn = answers[0]["turn"]
        quotes = [{"id": f"T{turn}:0-5", "turn": turn, "quote": "first"}, {"id": f"T{turn}:6-12", "turn": turn, "quote": "second"}]
        return {"judge": model, "model": model, "status": "ok", "dropped": 0,
                "ratings": {c["id"]: {"rating": 3, "rationale": "ok", "evidence": quotes} for c in competencies}}

    async def write_summary(model, **kwargs):
        return {"summary": "Summary.", "strengths": [], "concerns": []}
    monkeypatch.setattr(judges, "run_judge", run_judge)
    monkeypatch.setattr(judges, "write_summary", write_summary)
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")              # three agreeing judges: high confidence
    monkeypatch.setattr("app.agents.evaluator_agent._get_embedder", lambda: (_ for _ in ()).throw(RuntimeError("no embedder")))
    db._in_memory["scorecards"] = []


def _finish_coding_interview(r: dict, fix_it: bool) -> None:
    client, token = TestClient(app), {"X-Workspace-Token": r["workspace"]["token"]}
    client.put(f"/api/rooms/{ROOM}/workspace/file", headers=token, json={"path": "tests/test_boundary.py", "content": REPRO})
    client.post(f"/api/rooms/{ROOM}/workspace/tests", headers=token)
    if fix_it:
        source = client.get(f"/api/rooms/{ROOM}/workspace/file", params={"path": "shop/pricing.py"}, headers=token).json()["result"]
        client.put(f"/api/rooms/{ROOM}/workspace/file", headers=token,
                   json={"path": "shop/pricing.py", "content": source["content"].replace("subtotal > BULK", "subtotal >= BULK")})
        assert client.post(f"/api/rooms/{ROOM}/workspace/submit", headers=token).json()["stage_ended"]
    else:
        assert client.post(f"/api/rooms/{ROOM}/workspace/done", headers=token).json()["stage_ended"]
    after = client.post(f"/api/rooms/{ROOM}/session/continue").json()
    assert run(engine.answer(ROOM, after["turn"], "No, thanks."))["status"] == "ended"


def test_a_coding_interview_is_graded_before_the_judges_and_scored_on_it(interviewer, monkeypatch):
    _fake_evaluation(monkeypatch)
    _room()
    _finish_coding_interview(_to_fix(), fix_it=True)
    assert run(engine.evaluate_room(ROOM)) == {"status": "complete"}

    g = db._in_memory["interview_rooms"][0]["metadata"]["session"]["fix"]["grading"]
    assert g["status"] == "graded" and [t["state"] for t in g["tickets"]] == ["fixed"]
    assert g["own_tests"]["reproducing"] == ["test_exactly_1000_gets_the_discount"] and g["regressions"] == []
    card = db._in_memory["scorecards"][0]
    rows = {d["competency_id"]: d for d in card["detailed_competencies"]}
    assert (rows["task.debugging"]["rating"], rows["task.testing"]["rating"]) == (4.0, 3.0)
    assert card["scorecard"]["v2"]["coding"]["files_hash"] == g["files_hash"]
    assert card["final_recommendation"]["hiring_recommendation"] == "Hire"           # kit at 3, coding at 4 and 3
    summary = run(engine.replay_data(ROOM, summary=True))
    assert summary["grading"]["files_hash"] == g["files_hash"]


def test_a_grading_sandbox_failure_is_retried_with_the_evaluation_then_reported(interviewer, monkeypatch):
    from app.workspace import grading
    _fake_evaluation(monkeypatch)
    _room()
    _finish_coding_interview(_to_fix(), fix_it=False)

    async def sandbox_down(fix, flow, runner=None):
        return {"version": grading.VERSION, "status": "error", "reason": "The grading sandbox failed: boom"}
    monkeypatch.setattr(grading, "grade", sandbox_down)
    assert run(engine.evaluate_room(ROOM))["status"] == "failed"
    assert run(engine.evaluate_room(ROOM))["status"] == "failed"
    assert run(engine.evaluate_room(ROOM)) == {"status": "complete"}               # third try: report it, don't block
    assert db._in_memory["interview_rooms"][0]["metadata"]["session"]["fix"]["grading_attempts"] == 3
    card = db._in_memory["scorecards"][0]
    debugging = next(d for d in card["detailed_competencies"] if d["competency_id"] == "task.debugging")
    assert debugging["rating"] is None and debugging["facts"] == ["Not measured: the grading sandbox failed: boom."]
    assert card["final_recommendation"]["hiring_recommendation"] == "Hold"
    assert "Coding task: The grading sandbox failed: boom. Watch the replay before deciding." in card["scorecard"]["v2"]["review_reasons"]


def test_staff_see_a_finished_practice_run_graded_as_an_interview_would_be(client):
    manager = _login(client, "manager@talentops.local")
    pid = client.post("/api/tasks/py-fastapi-orders/practice", headers=manager).json()["id"]
    assert client.post(f"/api/practice/{pid}/grade", headers=manager).status_code == 409        # still running
    source = client.get(f"/api/practice/{pid}/file", params={"path": "shop/pricing.py"}, headers=manager).json()["result"]
    client.put(f"/api/practice/{pid}/file", headers=manager,
               json={"path": "shop/pricing.py", "content": source["content"].replace("subtotal > BULK", "subtotal >= BULK")})
    client.post(f"/api/practice/{pid}/submit", headers=manager)
    client.post(f"/api/practice/{pid}/done", headers=manager)

    graded = client.post(f"/api/practice/{pid}/grade", headers=manager).json()
    g = graded["grading"]
    assert [t["state"] for t in g["tickets"]] == ["fixed", "not_fixed", "not_fixed"] and g["regressions"] == []
    ratings = {r["id"]: r for r in graded["ratings"]}
    assert (ratings["task.debugging"]["rating"], ratings["task.testing"]["rating"]) == (2.0, 1.0)
    assert ratings["task.debugging"]["must_have"] and graded["review"] == []
    again = client.post(f"/api/practice/{pid}/grade", headers=manager).json()
    assert again["grading"]["graded_at"] == g["graded_at"]                                     # graded once
    assert client.get(f"/api/practice/{pid}", headers=manager).json()["view"].get("grading") is None
