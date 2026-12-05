"""The restricted AI assistant (app/workspace/assistant.py): its rules are enforced in code, every
exchange is logged for reviewers, and nothing the candidate can't see reaches the model."""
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
from app.workspace import assistant, controller, events, tasks

PASSWORD = "Test-only-password-123"
TASK = "py-fastapi-orders"
ROOM = "room-ai-1"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def local_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(assistant, "MIN_INTERVAL_S", 0)


class FakeModel:
    """Stands in for the model: records what it was sent and gives the next prepared answer."""

    def __init__(self) -> None:
        self.replies: list = []
        self.calls: list = []

    async def __call__(self, messages):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply), "fake-model"


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setattr(assistant, "_complete", fake)
    return fake


@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email="manager@talentops.local"):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _practice(client, headers, ai_policy="pair"):
    r = client.post(f"/api/tasks/{TASK}/practice", headers=headers, json={"ai_policy": ai_policy})
    assert r.status_code == 200, r.text
    return r.json()["id"], r.json()["view"]


def _fix_stage(flow):
    return next(s for s in flow["stages"] if s["type"] == "fix")


# ── the rules, as pure functions ─────────────────────────────────────────────

def test_the_mode_is_the_stricter_of_the_stage_and_the_task(monkeypatch):
    assert assistant.resolve_policy(TASK, "pair") == {"mode": "pair", "max_messages": 20, "hypothesis_gate": True}
    assert assistant.resolve_policy(TASK, "explain")["mode"] == "explain"
    assert assistant.resolve_policy(TASK, None)["mode"] == "off"
    assert assistant.resolve_policy(TASK, "agent")["mode"] == "pair"                  # the agent mode isn't built
    monkeypatch.setattr(tasks, "assistant_policy", lambda task_id: {"fix": {"mode": "explain", "max_messages": 5}})
    assert assistant.resolve_policy(TASK, "pair") == {"mode": "explain", "max_messages": 5, "hypothesis_gate": True}
    monkeypatch.setattr(tasks, "assistant_policy", lambda task_id: {})
    assert assistant.resolve_policy(TASK, "pair")["mode"] == "off"                    # a task without rules: no assistant


def test_the_mode_chosen_when_scheduling_only_makes_stages_stricter():
    assert _fix_stage(stages.build("coding_30"))["ai_policy"] == "pair"
    assert _fix_stage(stages.build("coding_30", ai_policy="explain"))["ai_policy"] == "explain"
    std = {s["type"]: s["ai_policy"] for s in stages.build("standard_60", ai_policy="pair")["stages"]}
    assert std["read"] == "off" and std["fix"] == "pair"                               # the no-AI baseline stays
    with pytest.raises(ValueError):
        stages.build("coding_30", ai_policy="agent")
    assert stages.has_assistant("coding_15") and not stages.has_assistant("qa")


def test_explain_mode_removes_code_that_isnt_a_quote_of_their_file():
    source = "def total(x):\n    return x * 2\n"
    reply = ("It doubles `x`. Here's a fix:\n```python\ndef total(x):\n    return x * 3\n```\n"
             "Your line:\n```\n    return x * 2\n```\nOr write `return round(x * 3, 2) if x else Decimal(0)`.")
    out, removed = assistant.strip_new_code(reply, [source], assistant.NO_CODE["explain"])
    assert removed == 2
    assert "return x * 3" not in out and "return x * 2" in out and "`x`" in out        # quotes and names stay
    assert assistant.NO_CODE["explain"] in out and "[code removed]" in out
    unclosed, n = assistant.strip_new_code("Try this:\n```python\nx = 1\n", [source], "[gone]")
    assert n == 1 and "x = 1" not in unclosed and unclosed.endswith("[gone]")


def test_a_suggested_change_must_match_the_open_file_exactly_once():
    text = "def f(a):\n    if a > 1:\n        return a\n    return 0\n"
    assert assistant.locate("    if a > 1:\n", "    if a >= 1:\n", text) == ("    if a > 1:\n", "    if a >= 1:\n")
    # The model got the indentation wrong: matched on whole lines, and re-indented to the file's.
    assert assistant.locate("if a > 1:\n    return a", "if a >= 1:\n    return a", text) == (
        "    if a > 1:\n        return a", "    if a >= 1:\n        return a")
    assert assistant.locate("return", "x", text) == "matches more than one place"
    assert assistant.locate("if b > 1:", "if b >= 1:", text) == "doesn't match the file"


def test_changes_are_limited_to_the_open_file_and_never_weaken_a_test():
    code = "a = 1\nb = 2\nc = 3\n"
    kept, dropped = assistant.check_patches([
        {"find": "a = 1", "replace": "a = 10", "why": "one"},
        {"path": "other.py", "find": "b = 2", "replace": "b = 20"},
        {"find": "a = 1\nb = 2", "replace": "a = 1\nb = 3"},             # overlaps the first
        {"find": "c = 3", "replace": "c = 3"},                             # changes nothing
        {"find": "b = 2", "replace": "b = 4"},
        {"find": "c = 3", "replace": "c = 4"},                             # a third change: too many
    ], "shop/x.py", code)
    assert [(k["find"], k["replace"]) for k in kept] == [("a = 1", "a = 10"), ("b = 2", "b = 4")]
    assert [d["reason"] for d in dropped] == ["not the open file", "overlaps another change", "changes nothing",
                                              "too many changes"]
    test_code = "def test_total():\n    assert total(2) == 4\n"
    kept, dropped = assistant.check_patches([{"find": "    assert total(2) == 4", "replace": "    assert total(2) == 6"}],
                                            "tests/test_total.py", test_code)
    assert not kept and dropped[0]["reason"] == "would weaken a test"
    added = test_code + "\n\ndef test_zero():\n    assert total(0) == 0"
    kept, _ = assistant.check_patches([{"find": test_code.rstrip("\n"), "replace": added}], "tests/test_total.py", test_code)
    assert len(kept) == 1                                                                 # adding a test is fine


def test_before_a_hypothesis_the_assistant_can_explain_but_not_change_code():
    parsed = {"reply": "Look at the comparison:\n```python\nif a >= 1:\n```", "withheld": True,
              "patches": [{"find": "a = 1", "replace": "a = 2"}]}
    locked = assistant.enforce("pair", False, "x.py", "a = 1\n", ["a = 1\n"], parsed)
    assert locked["patches"] == [] and locked["dropped"] == [{"path": None, "reason": "no hypothesis yet"}]
    assert assistant.NO_CODE["locked"] in locked["reply"] and "a >= 1" not in locked["reply"] and locked["withheld"]
    explain = assistant.enforce("explain", False, "x.py", "a = 1\n", ["a = 1\n"], parsed)
    assert explain["patches"] == [] and explain["dropped"][0]["reason"] == "explain mode"
    unlocked = assistant.enforce("pair", True, "x.py", "a = 1\n", ["a = 1\n"],
                                 {**parsed, "patches": [{"find": "b = 1", "replace": "b = 2"}]})
    assert unlocked["patches"] == [] and "didn't match your file" in unlocked["reply"]


def test_an_applied_suggestion_is_marked_in_the_editor_log():
    edit = {"type": "edit", "t": 5, "path": "shop/pricing.py", "v": 3, "changes": [{"o": 0, "l": 1, "x": ">="}]}
    assert events._clean({**edit, "by": "assistant"})["by"] == "assistant"
    assert "src" not in events._clean({**edit, "src": "keyboard"})


# ── a practice run, through the API ──────────────────────────────────────────

def test_a_practice_run_with_the_assistant_in_pair_mode(client, model):
    manager = _login(client)
    pid, view = _practice(client, manager)
    assert view["assistant"] == {"mode": "pair", "max_messages": 20, "left": 20, "hypothesis_gate": True,
                                 "ticket": 1, "hypothesis": None, "changes_unlocked": False,
                                 "kind": "ticket", "plan": None, "plan_gate": False}
    source = client.get(f"/api/practice/{pid}/file", params={"path": "shop/pricing.py"}, headers=manager).json()["result"]["content"]
    line = next(text for text in source.splitlines() if "subtotal > BULK" in text)
    number = source.splitlines().index(line) + 1
    context = {"open_path": "shop/pricing.py", "open_content": source,
               "selection": {"start_line": number, "end_line": number, "text": line},
               "tests": {"passed": 3, "total": 4, "failing": [{"name": "tests/test_pricing.py::test_bulk", "message": "assert 0 == 100"}]}}
    patch = {"find": line, "replace": line.replace("subtotal > BULK", "subtotal >= BULK"), "why": "Include the threshold itself."}

    # Before a hypothesis, "where's the bug?" gets a guiding question, and the change is dropped.
    model.replies.append({"reply": "What does the failing test expect at exactly 1000?", "patches": [patch], "withheld": True})
    first = client.post(f"/api/practice/{pid}/assistant", headers=manager, json={"message": "Where's the bug?", **context}).json()
    ex = first["result"]["exchange"]
    assert (ex["label"], ex["withheld"], ex["patches"]) == ("A1", True, [])
    assert first["view"]["assistant"]["left"] == 19
    system, user = model.calls[0][0]["content"], model.calls[0][-1]["content"]
    assert "hasn't written a hypothesis" in system and "can't suggest changes yet" in system
    assert "OPEN FILE: shop/pricing.py" in user and "assert 0 == 100" in user and f"lines {number}–{number}" in user
    sent = json.dumps(model.calls)
    for bug in tasks.manifest(TASK)["bugs"]:                    # nothing the candidate can't see reaches the model
        assert bug["id"] not in sent and bug["title"] not in sent and bug["root_cause"][:40] not in sent
        assert not any(name in sent for name in bug["hidden_tests"])
    assert tasks.HIDDEN_DIR not in sent

    # A hypothesis unlocks suggested changes; the model sees it and the conversation so far.
    assert client.post(f"/api/practice/{pid}/assistant/hypothesis", headers=manager, json={"text": "too short"}).status_code == 422
    hyp = client.post(f"/api/practice/{pid}/assistant/hypothesis", headers=manager,
                      json={"text": "The discount check uses > so exactly 1000 gets no discount."}).json()
    assert hyp["view"]["assistant"]["changes_unlocked"] and hyp["view"]["assistant"]["hypothesis"].startswith("The discount")
    model.replies.append({"reply": "Your hypothesis fits: the comparison leaves out the threshold.", "patches": [patch]})
    second = client.post(f"/api/practice/{pid}/assistant", headers=manager, json={"message": "Can you fix it?", **context}).json()
    offered = second["result"]["exchange"]
    assert offered["label"] == "A2"
    assert offered["patches"] == [{**patch, "path": "shop/pricing.py", "status": "offered", "lines": None}]
    assert "«The discount check uses >" in model.calls[1][0]["content"]
    assert [m["content"] for m in model.calls[1][1:3]] == ["Where's the bug?", "What does the failing test expect at exactly 1000?"]

    # The editor applies it; the server records which lines it changed, once.
    decision = {"ref": "A2", "index": 0, "action": "applied", "start_line": number, "end_line": number}
    applied = client.post(f"/api/practice/{pid}/assistant/patch", headers=manager, json=decision).json()
    assert applied["result"]["exchange"]["patches"][0] == {**offered["patches"][0], "status": "applied", "lines": [number, number]}
    assert client.post(f"/api/practice/{pid}/assistant/patch", headers=manager,
                       json={**decision, "action": "dismissed"}).status_code == 409
    assert client.post(f"/api/practice/{pid}/assistant/patch", headers=manager,
                       json={**decision, "ref": "A9"}).status_code == 404

    history = client.get(f"/api/practice/{pid}/assistant", headers=manager).json()["result"]
    assert [e["label"] for e in history["exchanges"]] == ["A1", "A2"] and "context" not in history["exchanges"][0]
    replay = client.get(f"/api/practice/{pid}/replay", headers=manager).json()
    kinds = [e["type"] for e in replay["events"]]
    assert kinds.count("assistant") == 2 and "hypothesis" in kinds and "assistant_patch" in kinds
    log = replay["assistant"]
    assert (log["used"], log["offered"], log["applied"], log["withheld"]) == (2, 1, 1, 1)
    assert log["exchanges"][1]["context"]["open"] == "shop/pricing.py"
    assert log["exchanges"][0]["dropped"] == [{"path": None, "reason": "no hypothesis yet"}]
    assert log["hypotheses"]["1"][0]["text"].startswith("The discount")


def test_the_budget_counts_answered_messages_only(client, model, monkeypatch):
    monkeypatch.setattr(tasks, "assistant_policy",
                        lambda task_id: {"fix": {"mode": "pair", "max_messages": 2, "hypothesis_gate": False}})
    manager = _login(client)
    pid, view = _practice(client, manager)
    assert view["assistant"]["max_messages"] == 2 and view["assistant"]["changes_unlocked"]   # no gate in this task

    def ask():
        return client.post(f"/api/practice/{pid}/assistant", headers=manager, json={"message": "What does price_order return?"})
    model.replies += [RuntimeError("provider down"), {"reply": "", "patches": []}]
    failed = ask()
    assert failed.status_code == 502 and "didn't use up a message" in failed.json()["detail"]
    assert ask().status_code == 502                                                   # an empty answer doesn't count either
    model.replies.append({"reply": "A dict of Decimals."})
    assert ask().json()["view"]["assistant"]["left"] == 1
    monkeypatch.setattr(assistant, "MIN_INTERVAL_S", 60)
    assert ask().status_code == 429                                                   # one at a time
    monkeypatch.setattr(assistant, "MIN_INTERVAL_S", 0)
    model.replies.append({"reply": "Yes."})
    assert ask().json()["view"]["assistant"]["left"] == 0
    used_up = ask()
    assert used_up.status_code == 429 and "used all 2 messages" in used_up.json()["detail"]
    assert len(model.calls) == 4                                                      # refused before the model was asked


def test_in_explain_mode_suggested_changes_and_new_code_never_arrive(client, model):
    manager = _login(client)
    pid, view = _practice(client, manager, ai_policy="explain")
    assert view["assistant"]["mode"] == "explain" and not view["assistant"]["changes_unlocked"]
    client.post(f"/api/practice/{pid}/assistant/hypothesis", headers=manager, json={"text": "The threshold comparison leaves out 1000."})
    model.replies.append({"reply": "Change it to this:\n```python\nif subtotal >= 1000:\n    discount = 100\n```",
                          "patches": [{"find": "x", "replace": "y"}]})
    ex = client.post(f"/api/practice/{pid}/assistant", headers=manager, json={"message": "Fix it for me"}).json()["result"]["exchange"]
    assert ex["patches"] == [] and "subtotal >= 1000" not in ex["reply"] and assistant.NO_CODE["explain"] in ex["reply"]
    assert ex["code_removed"] == 1 and "Explain mode" in model.calls[0][0]["content"]


def test_without_an_assistant_nothing_reaches_the_model(client, model):
    manager = _login(client)
    pid, view = _practice(client, manager, ai_policy="off")
    assert view["assistant"]["mode"] == "off"
    refused = client.post(f"/api/practice/{pid}/assistant", headers=manager, json={"message": "Hello?"})
    assert refused.status_code == 409 and model.calls == []
    assert client.post(f"/api/tasks/{TASK}/practice", headers=manager, json={"ai_policy": "agent"}).status_code == 422


def test_a_fresh_practice_run_starts_a_fresh_conversation(client, model):
    manager = _login(client)
    pid, _ = _practice(client, manager)
    model.replies.append({"reply": "Hi."})
    client.post(f"/api/practice/{pid}/assistant", headers=manager, json={"message": "Hello"})
    client.post(f"/api/practice/{pid}/done", headers=manager)
    again, view = _practice(client, manager, ai_policy="explain")
    assert again == pid and view["assistant"]["mode"] == "explain" and view["assistant"]["left"] == 20
    assert client.get(f"/api/practice/{pid}/assistant", headers=manager).json()["result"]["exchanges"] == []
    client.delete(f"/api/practice/{pid}", headers=manager)
    assert doc_store.list_docs_with_prefix(assistant.COLLECTION, f"pr:{pid}:") == []


def test_a_message_answered_meanwhile_wins_and_the_slower_reply_is_discarded(monkeypatch):
    """Two questions at once: the one answered first counts; the other is refused, not counted twice."""
    flow = stages.begin(stages.build("practice"), dt.datetime.now(dt.timezone.utc))
    fix = {"task_id": TASK, "workspace": {"box": {"session_id": "s1"}}, "runs": [],
           "tickets": [{"item": "fix-1", "bug": "bulk-discount-threshold"}, {"item": "fix-2", "bug": "rounding-half-up"},
                       {"item": "fix-3", "bug": "refund-summary-cache"}]}
    fix["assistant"] = assistant.initial(TASK, _fix_stage(flow))
    store = {"fix": fix, "flow": flow}

    class Host:
        events = ("pr", "race")

        async def load(self):
            return json.loads(json.dumps(store["fix"])), json.loads(json.dumps(store["flow"])), {}

        async def save(self, f, fl, ctx):
            store.update(fix=f, flow=fl)

    async def files(state, runner=None):
        return [{"path": "shop/pricing.py", "size": 1, "editable": True, "changed": False}]
    calls = []

    async def answer(messages):
        calls.append(messages)
        if len(calls) == 1:                   # while the first question waits, a second one is answered
            await controller.perform(Host(), "ask", message="second question")
        return json.dumps({"reply": f"answer {len(calls)}"}), "fake-model"
    monkeypatch.setattr("app.workspace.service.list_files", files)
    monkeypatch.setattr(assistant, "_complete", answer)
    with pytest.raises(controller.FixError) as refused:
        run(controller.perform(Host(), "ask", message="first question"))
    assert refused.value.status == 429
    assert store["fix"]["assistant"]["used"] == 1
    assert [e["message"] for e in assistant.exchanges(("pr", "race"))] == ["second question"]


# ── interviews ───────────────────────────────────────────────────────────────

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


def test_scheduling_records_the_assistant_mode(client):
    recruiter = _login(client, "recruiter@talentops.local")
    db._in_memory["candidates"] = [{"id": "cand-7", "name": "Asha Rao", "email": "asha@example.com"}]
    slot = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()
    body = {"candidate_id": "cand-7", "slot_iso": slot, "duration_minutes": 15, "role_title": "Backend Engineer",
            "send_invite": False, "template": "demo_15"}
    assert client.post("/api/interviews/schedule", headers=recruiter, json={**body, "ai_policy": "agent"}).status_code == 422
    retired = client.post("/api/interviews/schedule", headers=recruiter, json={**body, "template": "coding_15"})
    assert retired.status_code == 422 and "replaced by Demo · 15 min" in retired.json()["detail"]
    r = client.post("/api/interviews/schedule", headers=recruiter, json={**body, "ai_policy": "explain"})
    assert r.status_code == 200, r.text
    assert db._in_memory["interview_rooms"][-1]["metadata"]["ai_policy"] == "explain"
    assert client.post("/api/interviews/schedule", headers=recruiter, json={**body, "template": "qa", "ai_policy": "off"}).status_code == 200
    assert db._in_memory["interview_rooms"][-1]["metadata"]["ai_policy"] is None       # no coding stage: nothing to set
    formats = {f["id"]: f for f in client.get("/api/interviews/formats", headers=recruiter).json()["formats"]}
    assert formats["demo_15"]["assistant"] and not formats["qa"]["assistant"] and "coding_15" not in formats


def test_an_interview_uses_the_scheduled_mode_and_staff_see_the_log(client, model, interviewer):
    db._in_memory["interview_rooms"] = [{
        "room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1", "room_url": "", "status": "SCHEDULED",
        "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "candidate_name": "Asha Rao",
                     "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 15,
                     "kit": kits.general_copy("Backend Engineer"), "template": "coding_15", "task_id": TASK,
                     "ai_policy": "explain"}}]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API."}]
    r = run(engine.start(ROOM, consented=True))
    while r["status"] == "active" and r["stage"]["type"] == "talk":
        r = run(engine.answer(ROOM, r["turn"], "An answer with a concrete example of my own work."))
    token = {"X-Workspace-Token": r["workspace"]["token"]}
    view = client.get(f"/api/rooms/{ROOM}/workspace", headers=token).json()["view"]
    assert view["stage"]["ai_policy"] == "explain" and view["assistant"]["mode"] == "explain"
    model.replies.append({"reply": "It adds up the lines, then applies the discount and tax."})
    url = f"/api/rooms/{ROOM}/workspace/assistant"
    assert client.post(url, headers={"X-Workspace-Token": "wrong"}, json={"message": "Hi"}).status_code == 403
    asked = client.post(url, headers=token, json={"message": "What does price_order do?"}).json()
    assert asked["result"]["exchange"]["label"] == "A1" and asked["view"]["assistant"]["left"] == 19
    staff = run(engine.monitor(ROOM))["session"]["fix"]["assistant"]
    assert (staff["mode"], staff["used"], staff["offered"]) == ("explain", 1, 0)
    assert run(engine.replay_data(ROOM, summary=True))["assistant"]["used"] == 1
    assert run(engine.replay_data(ROOM))["assistant"]["exchanges"][0]["message"] == "What does price_order do?"
    assert client.get(url, headers=token).json()["result"]["exchanges"][0]["reply"].startswith("It adds up")
