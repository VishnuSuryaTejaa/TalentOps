"""Event log and replay: batches are validated and idempotent, a browser stream keeps its order, and the
replay is proved faithful by rebuilding every saved version from the recorded editor changes."""
from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import settings
from app.main import app
from app.workspace import controller, events

PASSWORD = "Test-only-password-123"
H = events.content_hash


def edit(t, path, v, o, removed, x):
    return {"type": "edit", "t": t, "path": path, "v": v, "changes": [{"o": o, "l": removed, "x": x}]}


def saved(t, path, v, text):
    return {"type": "saved", "t": t, "path": path, "v": v, "hash": H(text)}


# ── the log ──────────────────────────────────────────────────────────────────

def test_batches_are_validated_and_a_retry_replaces_itself():
    good = [{"type": "open", "t": 1000, "path": "a.py"}]
    for bad, status in (([{"type": "keylogger", "t": 1}], 422),
                        ([{"type": "open", "t": 1, "path": "../etc/passwd"}], 422),
                        ([{"type": "saved", "t": 1, "path": "a.py", "hash": "not-a-hash"}], 422),
                        ([{"type": "focus", "t": 1, "state": "teleported"}], 422),
                        (good * 501, 413)):
        with pytest.raises(events.EventError) as err:
            events.record_batch("iv", "room-x", "client-1", 1, 1000, bad)
        assert err.value.status == status
    events.record_batch("iv", "room-x", "client-1", 1, 1000, good, now_ms=1500)
    events.record_batch("iv", "room-x", "client-1", 1, 1000, good, now_ms=1500)          # a retry
    assert len(events.timeline("iv", "room-x")["events"]) == 1
    events.delete_all("iv", "room-x")
    assert events.timeline("iv", "room-x")["events"] == []


def test_a_streams_order_survives_clock_estimates_and_server_events_interleave():
    # Batch 2 arrived faster (smaller offset), which on its own would put its first edit before batch 1's last.
    events.record_batch("pr", "p1", "streamA1", 1, 10_000, [edit(9_990, "a.py", 2, 0, 0, "x")], now_ms=10_200)
    events.record_batch("pr", "p1", "streamA1", 2, 10_020, [edit(10_000, "a.py", 3, 1, 0, "y")], now_ms=10_050)
    events.record_server("pr", "p1", {"type": "tests", "passed": 1}, now_ms=10_025)      # between the two edits
    line = events.timeline("pr", "p1")["events"]
    edits = [e for e in line if e["type"] == "edit"]
    assert [e["changes"][0]["x"] for e in edits] == ["x", "y"]                         # recorded order kept
    assert events.rebuild({"a.py": ""}, line) == {"a.py": "xy"}
    assert [e["type"] for e in line].index("tests") == 1                               # placed by time
    events.delete_all("pr", "p1")


def test_events_are_taken_only_while_the_stage_runs_and_just_after():
    from app.rooms import stages
    now = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.timezone.utc)
    flow = stages.build("coding_15")
    assert not controller.accepts_events(flow, now)                                     # not started yet
    stages.begin(flow, now)
    while stages.current(flow)["type"] != "fix":
        stages.complete(flow, now, "answered")
    assert controller.accepts_events(flow, now)                                         # running
    deadline = stages.parse_time(controller.fix_stage(flow)["deadline"])
    assert controller.accepts_events(flow, deadline + dt.timedelta(minutes=5))          # the last batch, a little late
    # Time ran out long ago and nobody has looked since: the stage still counts as ended at its deadline.
    assert not controller.accepts_events(flow, deadline + dt.timedelta(hours=2))
    stages.candidate_done(flow, now + dt.timedelta(minutes=3))
    assert not controller.accepts_events(flow, now + dt.timedelta(minutes=14))         # ended early, grace counted from then


def test_rebuild_uses_browser_offsets_for_any_text():
    start = {"a.py": "price = '₹1,000' 🙂\nx = 1\n"}
    # In the browser the emoji is 2 UTF-16 units, so "x" on line 2 starts at offset 20, not 19.
    line = [{**edit(1, "a.py", 2, 20, 1, "y"), "at_ms": 1, "src": "client"}]
    assert events.rebuild(start, line)["a.py"] == "price = '₹1,000' 🙂\ny = 1\n"


def test_verify_proves_every_saved_version_even_while_typing_continues():
    start = {"a.py": "def f():\n    return 1\n"}
    v2 = start["a.py"].replace("1", "2")
    v3 = v2 + "# done\n"
    line = [
        edit(1, "a.py", 2, 20, 1, "2"),                         # version 2
        edit(2, "a.py", 3, 22, 0, "# done\n"),                  # typed while version 2 was being saved
        saved(3, "a.py", 2, v2),                                # the save of version 2 confirmed afterwards
        saved(4, "a.py", 3, v3),
        {"type": "create", "t": 5, "path": "tests/test_new.py"},
        saved(6, "tests/test_new.py", None, ""),
    ]
    line = [{**e, "at_ms": e["t"], "src": "client"} for e in line]
    assert events.verify(start, line) == {"saves_checked": 3, "matched": 3, "mismatches": [], "faithful": True}
    lost = [e for e in line if e["t"] != 2]                     # a lost batch: the "# done" edit is missing
    check = events.verify(start, lost)
    assert not check["faithful"] and check["matched"] == 2 and check["mismatches"][0]["path"] == "a.py"


# ── through the API ──────────────────────────────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(controller, "MIN_SUBMIT_INTERVAL_S", 0)
    monkeypatch.setattr(controller, "MIN_TEST_INTERVAL_S", 0)
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_a_practice_run_is_logged_replayed_and_proved_faithful(client):
    manager = _login(client, "manager@talentops.local")
    pid = client.post("/api/tasks/py-fastapi-orders/practice", headers=manager).json()["id"]
    base = f"/api/practice/{pid}"
    source = client.get(f"{base}/file", params={"path": "shop/pricing.py"}, headers=manager).json()["result"]["content"]
    at = source.index("subtotal > BULK") + len("subtotal >")
    fixed = source[:at] + "=" + source[at:]

    # What the browser does: record the edit, save, record the confirmed save; then run the tests.
    saved_hash = client.put(f"{base}/file", headers=manager, json={"path": "shop/pricing.py", "content": fixed}).json()["result"]["hash"]
    batch = [{"type": "open", "t": 1_000, "path": "shop/pricing.py"},
             {"type": "edit", "t": 2_000, "path": "shop/pricing.py", "v": 2, "changes": [{"o": at, "l": 0, "x": "="}]},
             {"type": "paste", "t": 2_500, "path": "shop/pricing.py", "chars": 1, "lines": 1},
             {"type": "focus", "t": 2_600, "state": "hidden"},
             {"type": "saved", "t": 3_000, "path": "shop/pricing.py", "v": 2, "hash": saved_hash}]
    stored = client.post(f"{base}/events", headers=manager, json={"client_id": "browser01", "seq": 1, "sent_at": 3_100, "events": batch})
    assert stored.json() == {"stored": 5}
    assert client.post(f"{base}/tests", headers=manager).json()["result"]["passed"] == 4

    replay = client.get(f"{base}/replay", headers=manager).json()
    assert replay["start"]["shop/pricing.py"] == source and "tests_hidden/test_grading.py" not in replay["start"]
    kinds = [e["type"] for e in replay["events"]]
    assert kinds[:5] == ["open", "edit", "paste", "focus", "saved"] and "tests" in kinds
    run = next(e for e in replay["events"] if e["type"] == "tests")
    assert run["passed"] == 4 and run["changed"] == ["shop/pricing.py"] and run["files"]["shop/pricing.py"] == fixed
    assert replay["verified"] == {"saves_checked": 1, "matched": 1, "mismatches": [], "faithful": True}
    assert replay["tickets"][0]["bug_title"] == "Discount boundary"                   # staff view

    other = _login(client, "recruiter@talentops.local")
    assert client.get(f"{base}/replay", headers=other).status_code == 404               # someone else's run
    client.delete(base, headers=manager)
    assert events.timeline("pr", pid)["events"] == []                                  # closing deletes the log
