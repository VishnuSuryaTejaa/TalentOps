"""Report v2 (build item 13): how the candidate worked in the coding stage, from its log in plain code
(app/workspace/analytics.py), with the moment of each fact for links into the replay; and reviewers'
verdicts on the ratings, split between the conversation's ratings and the coding task's."""
from __future__ import annotations

import datetime as dt

from app.services import golden
from app.workspace import analytics

TASK = "py-fastapi-orders"
T0 = dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.timezone.utc)
MS0 = int(T0.timestamp() * 1000)
MIN = 60_000

TEST = '''def test_exactly_1000(client):
    r = client.post("/orders", json={"currency": "INR", "items": [{"sku": "a", "unit_price": "1000.00", "quantity": 1}]})
    assert r.json()["discount"] == "100.00"
'''
FIXED = "    if subtotal >= BULK:\n"
PATCH = ("--- a/shop/pricing.py\n+++ b/shop/pricing.py\n@@ -10,1 +10,1 @@\n-    if subtotal > BULK:\n+    if subtotal >= BULK:\n"
         "--- a/tests/test_boundary.py\n+++ b/tests/test_boundary.py\n@@ -0,0 +1,3 @@\n"
         + "".join(f"+{line}\n" for line in TEST.splitlines()))
FINAL_FILES = {"shop/pricing.py": "...pricing with the fix...", "tests/test_boundary.py": TEST}


def iso(minutes: float) -> str:
    return (T0 + dt.timedelta(minutes=minutes)).isoformat()


def at(minutes: float) -> int:
    return MS0 + int(minutes * MIN)


def snapshot(changed=(), added=(), files=None) -> dict:
    return {"changed": list(changed), "added": list(added), "deleted": [], "files": dict(files or {})}


def session() -> tuple[dict, dict, list[dict], list[dict]]:
    """A coding stage: ticket 1 fixed after reproducing it with a test of their own and applying the
    assistant's change, ticket 2 opened but not finished, ticket 3 never reached."""
    fix = {
        "task_id": TASK, "workspace": {"bugs": ["bulk-discount-threshold", "rounding-half-up", "refund-summary-cache"]},
        "tickets": [{"bug": "bulk-discount-threshold", "item": "fix-1"}, {"bug": "rounding-half-up", "item": "fix-2"},
                    {"bug": "refund-summary-cache", "item": "fix-3"}],
        "runs": [
            {"kind": "tests", "t": at(1) / 1000, "at": iso(1), "passed": 3, "failed": 1, "total": 4, "timed_out": False},
            {"kind": "tests", "t": at(3) / 1000, "at": iso(3), "passed": 3, "failed": 2, "total": 5, "timed_out": False},
            {"kind": "submit", "t": at(5) / 1000, "at": iso(5), "ticket": 1, "fixed": True, "bug_fixed": True, "regressions": 0, "started": True},
            {"kind": "tests", "t": at(5.5) / 1000, "at": iso(5.5), "passed": 5, "failed": 0, "total": 5, "timed_out": False},
        ],
        "assistant": {"policy": {"mode": "pair"}, "hypotheses": {"1": [{"text": "The threshold check uses >.", "at": iso(3.4)}]}},
        "final": {"changed": ["shop/pricing.py"], "added": ["tests/test_boundary.py"], "deleted": [], "patch": PATCH,
                  "files": FINAL_FILES},
        "closed": True,
    }
    flow = {"stages": [
        {"id": "talk", "type": "talk", "started_at": iso(-6), "ended_at": iso(0)},
        {"id": "fix", "type": "fix", "ai_policy": "pair", "started_at": iso(0), "ended_at": iso(10), "end_reason": "time_up",
         "items": [{"id": "fix-1", "status": "done", "unlocked_at": iso(0), "ended_at": iso(5)},
                   {"id": "fix-2", "status": "skipped", "unlocked_at": iso(5), "ended_at": iso(10)},
                   {"id": "fix-3", "status": "locked"}]},
    ]}
    events = sorted([
        {"type": "open", "path": "shop/pricing.py", "src": "client", "at_ms": at(1 / 6)},
        {"type": "tests", "src": "server", "at_ms": at(1) + 40, "passed": 3, "failed": 1, "total": 4,
         "failing": ["test_order_totals"], **snapshot()},
        {"type": "create", "path": "tests/test_boundary.py", "src": "client", "at_ms": at(2.8)},
        {"type": "paste", "path": "tests/test_boundary.py", "chars": 160, "lines": 3, "src": "client", "at_ms": at(2.9)},
        {"type": "tests", "src": "server", "at_ms": at(3) + 40, "passed": 3, "failed": 2, "total": 5,
         "failing": ["test_order_totals", "test_exactly_1000"], **snapshot(added=["tests/test_boundary.py"], files={"tests/test_boundary.py": TEST})},
        {"type": "hypothesis", "ticket": 1, "text": "The threshold check uses >.", "src": "server", "at_ms": at(3.4) + 5},
        {"type": "assistant", "ref": "A1", "ticket": 1, "message": "Why does 1000 miss?", "src": "server", "at_ms": at(3.5)},
        {"type": "assistant_patch", "ref": "A1", "index": 0, "action": "applied", "path": "shop/pricing.py", "lines": [10, 10],
         "src": "server", "at_ms": at(4)},
        {"type": "submit", "src": "server", "at_ms": at(5) + 40, "ticket": 1, "fixed": True,
         **snapshot(changed=["shop/pricing.py"], added=["tests/test_boundary.py"], files=FINAL_FILES)},
        {"type": "tests", "src": "server", "at_ms": at(5.5) + 40, "passed": 5, "failed": 0, "total": 5, "failing": [],
         **snapshot(changed=["shop/pricing.py"], added=["tests/test_boundary.py"], files=FINAL_FILES)},
        {"type": "paste", "path": "shop/rounding.py", "chars": 20, "lines": 1, "src": "client", "at_ms": at(6)},
        {"type": "focus", "state": "hidden", "src": "client", "at_ms": at(7)},
        {"type": "focus", "state": "visible", "src": "client", "at_ms": at(8)},
    ], key=lambda e: e["at_ms"])
    exchanges = [{"label": "A1", "n": 1, "at": iso(3.49), "ticket": 1, "mode": "pair", "message": "Why does 1000 miss?",
                  "withheld": 0, "patches": [{"path": "shop/pricing.py", "find": "    if subtotal > BULK:\n", "replace": FIXED,
                                              "status": "applied", "lines": [10, 10]}]}]
    return fix, flow, events, exchanges


def test_each_ticket_is_timed_and_every_run_is_listed_at_its_replay_moment():
    p = analytics.profile(*session())
    assert (p["began_ms"], p["ended_ms"], p["minutes"]) == (at(0), at(10), 10.0)
    t1, t2, t3 = p["tickets"]
    assert (t1["status"], t1["fixed"], t1["minutes"], t1["test_runs"], t1["submits"]) == ("done", True, 5.0, 2, 1)
    assert (t1["first_run_ms"], t1["fixed_ms"]) == (at(1) + 40, at(5) + 40)          # the replay's events, not the run records
    assert (t2["status"], t2["minutes"], t2["test_runs"], t2["submits"]) == ("skipped", 5.0, 1, 0)
    assert t3 == {"n": 3, "title": t3["title"], "status": "not_reached"} and t3["title"]
    assert [(r["kind"], r["at_ms"]) for r in p["runs"]] == [("tests", at(1) + 40), ("tests", at(3) + 40), ("submit", at(5) + 40),
                                                            ("tests", at(5.5) + 40)]
    assert p["runs"][1]["failing"] == ["test_order_totals", "test_exactly_1000"] and "snapshot" not in p["runs"][1]
    assert (p["runs"][2]["ticket"], p["runs"][2]["fixed"]) == (1, True)


def test_testing_habits_come_from_the_code_captured_at_each_run():
    t = analytics.profile(*session())["testing"]
    assert (t["runs"], t["submits"], t["first_run_min"]) == (3, 1, 1.0)
    assert t["before_changing"] is True                                           # the first run was on the starting code
    assert t["reproduced"] == {"tests": ["test_exactly_1000"], "path": "tests/test_boundary.py",
                               "failed_ms": at(3) + 40, "passed_ms": at(5.5) + 40}  # their test failed, then passed
    assert t["final_tested"] == {"tested": True, "at_ms": at(5.5) + 40, "by": "tests"}


def test_the_final_code_counts_as_tested_only_if_it_is_what_they_last_ran():
    fix, flow, events, exchanges = session()
    fix["final"]["files"] = {**FINAL_FILES, "shop/pricing.py": "...edited after the last run..."}
    assert analytics.profile(fix, flow, events, exchanges)["testing"]["final_tested"]["tested"] is False
    fix["runs"], quiet = [], [e for e in events if e["type"] not in ("tests", "submit")]
    t = analytics.profile(fix, flow, quiet, exchanges)["testing"]
    assert t["final_tested"] == {"tested": False, "at_ms": None} and t["reproduced"] is None and t["before_changing"] is None
    fix["final"] = {"error": "the box was gone"}
    assert analytics.profile(fix, flow, quiet, exchanges)["testing"]["final_tested"] is None   # unknown, not "untested"


def test_the_assistant_profile_checks_what_happened_after_each_applied_change():
    a = analytics.profile(*session())["assistant"]
    assert (a["mode"], a["asked"], a["first_ask_ms"], a["hypotheses"], a["held_back"]) == ("pair", 1, at(3.5), 1, 0)
    assert (a["suggested"], a["applied"], a["dismissed"], a["undecided"], a["stale"]) == (1, 1, 0, 0, 0)
    assert a["applied_changes"] == [{"ref": "A1", "at_ms": at(4), "path": "shop/pricing.py", "lines": [10, 10],
                                     "checked_ms": at(5) + 40, "checked_by": "submit"}] and a["applied_checked"] == 1
    assert a["lines"] == {"from_assistant": 1, "added": 4}                        # one of their four added lines
    assert a["exchanges"] == [{"ref": "A1", "at_ms": at(3.5), "ticket": 1, "stage": "fix", "message": "Why does 1000 miss?"}]


def test_pastes_and_pauses_are_listed_with_their_moments():
    p = analytics.profile(*session())
    assert (p["pastes"]["count"], p["pastes"]["chars"]) == (2, 180)
    assert p["pastes"]["largest"] == {"at_ms": at(2.9), "path": "tests/test_boundary.py", "chars": 160, "lines": 3}
    # Six minutes in, the last paste; then nothing until the stage ended at ten. Tab switches aren't activity.
    assert p["pauses"] == {"threshold_min": 2, "count": 1, "minutes": 4.0,
                           "gaps": [{"from_ms": at(6), "to_ms": at(10), "minutes": 4.0, "hidden_min": 1.0}]}


def test_no_profile_without_a_coding_stage_that_started():
    fix, flow, events, exchanges = session()
    assert analytics.profile(None, flow, events) is None and analytics.profile(fix, None, events) is None
    flow["stages"][1]["started_at"] = None
    assert analytics.profile(fix, flow, events, exchanges) is None
    flow["stages"][1].update(started_at=iso(0), ended_at=None)                     # still running: up to the last event
    assert analytics.profile(fix, flow, events, exchanges)["ended_ms"] == at(8)


def test_reviewer_verdicts_are_split_between_the_conversation_and_the_coding_task():
    user = {"email": "manager@talentops.local", "name": "Manager", "role": "hiring_manager"}
    golden.save_feedback("room-r2", "communication", "agree", user, 3)
    golden.save_feedback("room-r2", "task.debugging", "too_high", user, 4)
    golden.save_feedback("room-r2", "task.testing", "agree", user, 3)
    s = golden.feedback_summary()
    assert (s["total"], s["agree"], s["too_high"]) == (3, 2, 1)
    assert (s["by_source"]["conversation"]["total"], s["by_source"]["conversation"]["agreement"]) == (1, 1.0)
    assert (s["by_source"]["coding"]["total"], s["by_source"]["coding"]["agreement"]) == (2, 0.5)


def test_the_facts_a_defend_question_cites_carry_where_they_happened():
    from app.agents import probe_planner
    record = {"facts": [
        {"id": "T1", "kind": "ticket", "ticket": 1, "at": iso(0), "text": "Ticket 1 …"},
        {"id": "D1", "kind": "diff", "path": "shop/pricing.py", "line": 10, "in": ["function", "price_order"], "test": False,
         "text": "Their change to shop/pricing.py, line 10:\n-    if subtotal > BULK:\n+    if subtotal >= BULK:"},
        {"id": "R2", "kind": "tests", "path": "tests/test_boundary.py", "text": "They added the test file tests/test_boundary.py."},
        {"id": "A1", "kind": "assistant", "ticket": 1, "at": iso(3.5), "text": "A1 (ticket 1, pair mode): …"},
    ]}
    probe = {"id": "P1", "text": "Why that comparison?", "kind": "work", "cites": ["D1", "A1", "R2", "T1", "X9"]}
    cites = probe_planner.with_cites([probe], record)[0]["cites"]
    assert cites[0] == {"id": "D1", "text": record["facts"][1]["text"], "kind": "diff", "path": "shop/pricing.py", "line": 10}
    assert cites[1] == {"id": "A1", "text": record["facts"][3]["text"], "kind": "assistant", "ticket": 1, "at": iso(3.5)}
    assert (cites[2]["path"], cites[3]["at"]) == ("tests/test_boundary.py", iso(0))
    assert cites[4] == {"id": "X9", "text": ""}                                  # not in the record: no moment to link
