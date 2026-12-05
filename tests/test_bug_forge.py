"""Bug Forge (app/workspace/forge.py): new bugs are generated, kept only when they make a good ticket,
ticketed without giving themselves away, calibrated from real solve rates, and spread over interviews as
validated ladders. Everything here runs without the tests of the task itself (fake runs and fake models),
except where it says so."""
from __future__ import annotations

import argparse
import ast
import asyncio
import collections
import importlib
import json
import shutil
from pathlib import Path

import httpx
import pytest

from app.workspace import controller, forge, tasks, validation

TASK = "py-fastapi-orders"

CODE = '''from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

LIMIT = 10


def total(items):
    """Not mutated."""
    subtotal = sum(i["price"] * i["qty"] for i in items)
    if subtotal >= LIMIT:
        subtotal = subtotal - Decimal("1")
    return Decimal(subtotal).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def label(order, seen):
    if order["id"] in seen:
        return "again"
    return "paid" if order["paid"] else "open"


async def save(store, order, key):
    store.cache.invalidate(key)
    order["saved_at"] = datetime.now(timezone.utc)
    await store.put(key, order)
    return combine(order, key)


def combine(a, b):
    return [a, b]
'''
TESTS = "def test_total():\n    assert 1 >= 0\n"


def run(coro):
    return asyncio.run(coro)


# ── generating ───────────────────────────────────────────────────────────────

def test_mutants_cover_the_operators_and_each_applies_exactly():
    files = {"shop/calc.py": CODE, "tests/test_calc.py": TESTS}
    found = forge.mutants(files)
    assert {m["operator"] for m in found} >= {
        "boundary", "comparison", "wrong_operator", "dropped_term", "constant", "missing_guard", "dropped_statement",
        "rounding_mode", "dropped_call", "swapped_arguments", "missing_await", "naive_datetime", "swapped_branches",
        "negated_condition"}
    assert all(m["file"] == "shop/calc.py" for m in found)                          # tests are never mutated
    assert len({m["id"] for m in found}) == len(found) and [m["id"] for m in forge.mutants(files)] == [m["id"] for m in found]
    for m in found:                                                                  # exact edits that still parse
        ast.parse(tasks.apply_bugs(files, [m])["shop/calc.py"])
        assert m["category"] == forge.CATEGORY[m["operator"]] and m["id"].startswith("forge-calc-")
    by = {m["description"].split(": ", 1)[1]: m for m in found}
    assert by["deletes “store.cache.invalidate(key)” (stale data)"]["function"] == "save"
    rounding = next(m for m in found if m["operator"] == "rounding_mode" and m["description"].endswith("ROUND_HALF_EVEN"))
    after = tasks.apply_bugs(files, [rounding])["shop/calc.py"]
    assert "from decimal import ROUND_HALF_EVEN, Decimal" in after and "rounding=ROUND_HALF_EVEN" in after


def test_the_generator_finds_the_slips_the_task_was_written_with():
    repo = tasks.repo_files(TASK)
    keys = {forge._code_key(repo, m) for m in forge.mutants(repo)}
    for bug_id in ("bulk-discount-threshold", "rounding-half-up", "refund-summary-cache"):
        assert forge._code_key(repo, tasks.bug(TASK, bug_id)) in keys


# ── keeping ──────────────────────────────────────────────────────────────────

def _obs(hidden=1, visible=0, **extra):
    o = {"started": True, "timed_out": False, "hidden": [f"test_h{i}" for i in range(hidden)],
         "visible": [f"test_v{i}" for i in range(visible)], "messages": {}, "feature_issues": []}
    return {**o, **extra}


def test_judge_keeps_narrow_bugs_and_says_why_it_sets_the_rest_aside(scratch):
    """On the hand-written bugs only: forged ones would fill refund() and take lines too."""
    by_id = {m["id"]: m for m in forge.mutants(tasks.repo_files(TASK))}
    obs = {
        "forge-api-constant-6ca1e5": _obs(error="it doesn't apply"),
        "forge-api-constant-42c931": _obs(timed_out=True),
        "forge-api-constant-8de75e": _obs(started=False),
        "forge-api-constant-8d1c01": _obs(hidden=0),
        "forge-api-constant-d3d182": _obs(hidden=4),
        "forge-api-constant-e21f03": _obs(visible=3),
        "forge-api-constant-59e82b": _obs(feature_issues=["with it in the code, the order-cancellation feature can't pass its checks"]),
        "forge-pricing-boundary-ce1bbe": _obs(),          # >= → > on the discount line: the task's own bug
        "forge-pricing-wrong-operator-708bd6": _obs(),    # the same line as that bug
        "forge-refunds-boundary-421ae3": _obs(),
        "forge-refunds-boundary-799372": _obs(),
        "forge-refunds-missing-guard-ba40c9": _obs(hidden=2),   # refund() already holds refund-summary-cache
        "forge-store-missing-guard-591149": _obs(hidden=2, visible=1),
    }
    kept, rejected = forge.judge(TASK, [by_id[i] for i in obs], obs)
    why = {r["id"]: r["reason"] for r in rejected}
    assert [c["id"] for c in kept] == ["forge-refunds-boundary-421ae3", "forge-refunds-boundary-799372",
                                       "forge-store-missing-guard-591149"]           # narrowest first
    assert why == {
        "forge-api-constant-6ca1e5": "it doesn't apply", "forge-api-constant-42c931": "the tests hang",
        "forge-api-constant-8de75e": "the app doesn't start", "forge-api-constant-8d1c01": "no hidden test fails",
        "forge-api-constant-d3d182": "too broad: 4 hidden tests fail", "forge-api-constant-e21f03": "too broad: 3 visible tests fail",
        "forge-api-constant-59e82b": "with it in the code, the order-cancellation feature can't pass its checks",
        "forge-pricing-boundary-ce1bbe": "the same code as bulk-discount-threshold",
        "forge-pricing-wrong-operator-708bd6": "it changes a line another bug changes",
        "forge-refunds-missing-guard-ba40c9": "3 bugs already sit in refund()"}
    kept, rejected = forge.judge(TASK, [by_id["forge-refunds-boundary-421ae3"], by_id["forge-store-missing-guard-591149"]],
                                 obs, limit=1)
    assert [c["id"] for c in kept] == ["forge-refunds-boundary-421ae3"]
    assert rejected[0]["reason"] == "over the limit of 1 new bugs"


def test_the_first_estimate_matches_the_hand_written_difficulties():
    for b in tasks.manifest(TASK)["bugs"]:
        if b.get("source") != "forge":
            visible = ["test_visible"] if b["visible_fails"] else []
            assert validation.estimate(b["edits"], visible, b["hidden_tests"])["level"] == b["difficulty"], b["id"]
    drop = [{"file": "a.py", "find": "    cache.clear()\n", "replace": ""}]
    assert validation.estimate(drop, [], ["t1"])["far"] and validation.estimate(drop, [], ["t1"])["level"] == 3
    assert validation.estimate(drop, ["v1"], ["t1", "t2"])["level"] == 1                 # shows everywhere: easier


def test_a_run_that_times_out_once_is_tried_again_before_it_counts_as_a_hang():
    by_id = {m["id"]: m for m in forge.mutants(tasks.repo_files(TASK))}
    slow, stuck = by_id["forge-refunds-boundary-421ae3"], by_id["forge-store-missing-guard-591149"]
    seen = collections.Counter()

    def runner(files, run_spec, dirs):
        which = ("slow" if "if amount < 0:" in files["shop/refunds.py"]
                 else "stuck" if "if order_id not in self._orders" not in files["shop/store.py"] else "other")
        seen[which] += 1
        if which == "stuck" or (which == "slow" and seen["slow"] == 1):      # a busy machine, or a real hang
            return {"started": True, "timed_out": True, "tests": {}, "where": {}, "messages": {}}
        return {"started": True, "timed_out": False, "tests": {"test_h": False}, "where": {"test_h": tasks.HIDDEN_DIR},
                "messages": {"test_h": "assert 1 == 2"}}
    obs = forge.trial(TASK, [slow, stuck], runner=runner, workers=2)
    assert forge.basic_reason(obs[slow["id"]]) is None and obs[slow["id"]]["hidden"] == ["test_h"]
    assert forge.basic_reason(obs[stuck["id"]]) == "the tests hang" and seen["stuck"] == 2


def test_identical_runs_happen_once():
    calls = []

    def runner(files, run_spec, dirs):
        calls.append(files)
        return {"started": True, "tests": {"t": files["a.py"] == "1"}, "where": {"t": "tests"}}
    out = validation.run_many({"x": ({"a.py": "1"}, ["tests"]), "y": ({"a.py": "1"}, ["tests"]),
                               "z": ({"a.py": "2"}, ["tests"])}, {}, runner, workers=2)
    assert len(calls) == 2 and out["x"] == out["y"] and out["z"]["tests"] == {"t": False}


def test_ladders_mix_bugs_whose_checks_dont_overlap():
    repo = {"m.py": "a = 1\nb = 2\nc = 3\nd = 4\n"}

    def bug(i, level, tests, find, replace):
        return {"id": i, "difficulty": level, "hidden_tests": tests,
                "edits": [{"file": "m.py", "find": find, "replace": replace}]}
    a1, b1, c1 = bug("a1", 1, ["t1"], "a = 1\n", "a = 0\n"), bug("b1", 2, ["t2"], "b = 2\n", "b = 0\n"), bug("c1", 3, ["t3"], "c = 3\n", "c = 0\n")
    a2 = bug("a2", 1, ["t4"], "d = 4\n", "d = 0\n")
    b2 = bug("b2", 2, ["t1"], "b = 2\n", "b = 9\n")            # shares a check with a1
    b3 = bug("b3", 2, ["t5"], "a = 1\n", "a = 7\n")            # can't apply with a1, and its check is new
    ladders = validation.choose_ladders(repo, [a1, b1, c1], [a1, b1, c1, a2, b2, b3], [], limit=10)
    ids = [[b["id"] for b in x] for x in ladders]
    assert ids[0] == ["a1", "b1", "c1"]                                              # the base ladder first
    assert all([b["difficulty"] for b in x] == [1, 2, 3] for x in ladders)
    assert all(not set(x[i]["hidden_tests"]) & set(x[j]["hidden_tests"]) for x in ladders for i in range(3) for j in range(i + 1, 3))
    assert ["a1", "b3", "c1"] not in ids and ["a1", "b2", "c1"] not in ids
    assert {b for x in ids for b in x} == {"a1", "a2", "b1", "b2", "b3", "c1"}        # every bug has a ladder
    assert len(validation.choose_ladders(repo, [a1, b1, c1], [a1, b1, c1, a2, b2, b3], [], limit=2)) == 2


# ── tickets ──────────────────────────────────────────────────────────────────

def test_tickets_that_give_the_bug_away_are_caught():
    files = {**tasks.repo_files(TASK), **tasks.visible_tests(TASK)}
    assert forge.leaks("Orders of exactly ₹1,000.00 don't get the 10% bulk discount we advertise.", files) == []
    assert {"price_order", "price_order()", "function"} <= set(forge.leaks("The function price_order() is wrong.", files))
    assert ">=" in forge.leaks("It should be >= the threshold.", files)
    assert "a file name" in forge.leaks("Look at pricing.py, please.", files)
    assert "cache" in forge.leaks("The cache is stale after a refund.", files)
    assert "BULK_DISCOUNT_THRESHOLD" in forge.leaks("BULK_DISCOUNT_THRESHOLD is off.", files)
    assert forge.leaks("The order fails with a TypeError.", files) == ["TypeError"]
    assert forge.leaks("Placing the order fails with a server error (HTTP 500 Internal Server Error).", files) == []
    for b in tasks.manifest(TASK)["bugs"]:                                           # the shipped tickets pass
        assert forge.leaks(f"{b['ticket']['title']}\n{b['ticket']['body']}", files) == [], b["id"]


BUG = {"id": "forge-test", "description": "shop/pricing.py:14 in price_order(): >= → >",
       "edits": tasks.bug(TASK, "bulk-discount-threshold")["edits"]}
OBS = {"hidden": ["test_discount_applies_at_exactly_the_threshold"], "visible": [],
       "messages": {"test_discount_applies_at_exactly_the_threshold": "AssertionError: assert '0.00' == '100.00'"}}
GOOD = {"ticket_title": "Big orders miss their discount",
        "ticket_body": "A customer ordered ten items at ₹100.00 each, ₹1,000.00 before tax, and wasn't given the "
                       "10% bulk discount we promise on orders of ₹1,000.00 or more.",
        "title": "Discount boundary", "root_cause": "The discount check leaves out orders of exactly the threshold; "
        "the original code included them.", "probes": ["How did you find it?", "How did you check the fix?"]}


NOTES = {k: GOOD[k] for k in ("title", "root_cause", "probes")}
FINE = {"ok": True, "problems": [], "root_cause_ok": True, "root_cause_problems": []}


def _chat(tickets, verdicts, sent, notes=None):
    """A fake model: the ticket writer, the notes writer and the reviewer answer from their own lists."""
    async def chat(messages, model=None, temperature=0.4):
        sent.append(json.loads(json.dumps(messages)))
        if messages[0]["content"] == forge.REVIEW_SYSTEM:
            return json.dumps(verdicts.pop(0))
        if messages[0]["content"] == forge.NOTES_SYSTEM:
            return json.dumps(notes.pop(0) if notes else NOTES)
        return json.dumps(tickets.pop(0))
    return chat


def test_the_ticket_is_written_from_what_a_customer_sees_and_the_notes_from_the_change():
    blind = forge.ticket_prompt(TASK, OBS)
    assert "THE BUG" not in blind and "(the original, correct code)" not in blind and BUG["description"] not in blind
    assert "def test_discount_applies_at_exactly_the_threshold" in blind and "TICKETS ALREADY WRITTEN" in blind
    notes = forge.notes_prompt(TASK, BUG, OBS, GOOD)
    assert BUG["description"] in notes and f"THE TICKET THE CANDIDATE GETS:\n{GOOD['ticket_title']}: " in notes
    text = forge.evidence(TASK, BUG, OBS)
    assert "(the original, correct code):\nif subtotal >= BULK_DISCOUNT_THRESHOLD else\n" in text
    assert "became (the code with the bug in it):\nif subtotal > BULK_DISCOUNT_THRESHOLD else\n" in text
    assert "def test_discount_applies_at_exactly_the_threshold" in text
    assert "It fails: AssertionError: assert '0.00' == '100.00'" in text and "the lines after that never ran" in text
    assert "visible tests all still pass" in text
    assert "THE PROJECT'S README" in text and "Tax is 18% of the discounted amount" in text      # the rules
    assert "HELPERS THESE CHECKS CALL:\ndef make_order(client, items, currency=\"INR\"):" in text  # the currency
    assert "def refund(" not in text                                                 # only the helpers they call
    body = ('AssertionError: {"detail":[{"msg":"Decimal input should have no more than 1 decimal place"}]}\n'
            'assert 422 == 201\n +  where 422 = <Response [422 Unprocessable Entity]>.status_code')
    refused = forge.evidence(TASK, BUG, {**OBS, "messages": {OBS["hidden"][0]: body}})
    assert ("It fails: AssertionError: assert 422 == 201\n +  where 422 = <Response [422 Unprocessable Entity]>"
            in refused) and "decimal place" not in refused                   # the status, not what the body says
    assert forge._what_failed("TypeError: boom") == "TypeError: boom"


def test_a_ticket_that_leaks_or_reads_wrong_is_sent_back_until_it_is_right():
    leaky = {**GOOD, "ticket_body": "The price_order() function compares with > instead of >= so orders at exactly "
                                    "the threshold miss the discount."}
    wrong = {**GOOD, "ticket_body": GOOD["ticket_body"] + " Orders in yen get no discount at all either."}
    sent = []
    chat = _chat([leaky, wrong, GOOD], [{**FINE, "ok": False, "problems": ["The checks don't show yen orders failing."]},
                                        FINE], sent)
    fields, why = run(forge.write_ticket(TASK, BUG, OBS, chat=chat))
    assert why == "" and fields == GOOD
    last_writer = [m for m in sent if m[0]["content"] == forge.TICKET_SYSTEM][-1]
    feedback = [m["content"] for m in last_writer if m["role"] == "user"][1:]
    assert feedback[0].startswith("That can't be used: it gave the bug away (") and "price_order" in feedback[0]
    assert "second reading: The checks don't show yen orders failing. Write it again" in feedback[1]
    review = next(m for m in sent if m[0]["content"] == forge.REVIEW_SYSTEM)[1]["content"]
    assert "WHAT WAS WRITTEN:" in review and GOOD["root_cause"] in review and BUG["description"] in review
    assert all(BUG["description"] not in m[1]["content"] for m in sent if m[0]["content"] == forge.TICKET_SYSTEM)
    assert sum(m[0]["content"] == forge.NOTES_SYSTEM for m in sent) == 1            # the notes were fine: kept

    # A wrong root cause goes back to the notes writer; the ticket stays.
    sent, backwards = [], {**NOTES, "root_cause": "The check now takes in orders above the threshold it left out."}
    chat = _chat([GOOD], [{**FINE, "root_cause_ok": False, "root_cause_problems": ["It has the direction backwards."]},
                          FINE], sent, notes=[backwards, NOTES])
    assert run(forge.write_ticket(TASK, BUG, OBS, chat=chat)) == (GOOD, "")
    assert sum(m[0]["content"] == forge.TICKET_SYSTEM for m in sent) == 1
    noter = [m for m in sent if m[0]["content"] == forge.NOTES_SYSTEM][-1]
    assert noter[-1]["content"].startswith("That can't be used: the root cause was found wrong on a second "
                                           "reading: It has the direction backwards")

    fields, why = run(forge.write_ticket(TASK, BUG, OBS, chat=_chat([leaky] * 3, [], [])))
    assert fields is None and why.startswith("the ticket gave the bug away (")
    fields, why = run(forge.write_ticket(TASK, BUG, OBS, chat=_chat([GOOD] * 3, [{}] * 3, [])))
    assert fields is None and why == "the ticket was found wrong on a second reading: the review didn't give a verdict"

    async def down(messages, model=None, temperature=0.4):
        raise RuntimeError("no keys")
    assert run(forge.write_ticket(TASK, BUG, OBS, chat=down)) == (None, "the model couldn't be reached (no keys)")


def test_the_forge_waits_out_the_models_rate_limit(monkeypatch):
    from app.services import llm_clients
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    limited = httpx.HTTPStatusError("429", request=request, response=httpx.Response(
        429, request=request, text="Rate limit reached. Please try again in 1.5s."))
    calls, waits = [], []

    async def groq_chat(messages, **kwargs):
        calls.append(kwargs)
        if len(calls) < 3:
            raise limited
        return "{}"

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(llm_clients, "groq_chat", groq_chat)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert run(forge._chat([{"role": "user", "content": "hi"}])) == "{}"
    assert waits == [2.5, 2.5] and calls[0]["reasoning_effort"] == "medium" and calls[0]["json_mode"]

    async def broken(messages, **kwargs):
        raise ValueError("No Groq API keys configured in environment.")
    monkeypatch.setattr(llm_clients, "groq_chat", broken)
    with pytest.raises(ValueError):
        run(forge._chat([{"role": "user", "content": "hi"}]))


# ── bugs an AI proposes ──────────────────────────────────────────────────────

def test_proposed_bugs_are_screened_before_anything_runs():
    files = tasks.repo_files(TASK)

    def edit(find, replace, file="shop/refunds.py"):
        return {"category": "off by one", "summary": "A refund guard slip.", "edits": [{"file": file, "find": find, "replace": replace}]}
    reason, c = forge.screen(edit("    if amount <= 0:\n", "    if amount < 0:\n"), files)
    assert reason is None and c["operator"] == "proposed" and c["category"] == "off_by_one"
    assert c["id"].startswith("forge-refunds-proposed-") and c["function"] == "refund" and c["line"] == 15
    assert c["description"] == "shop/refunds.py:15 in refund(): A refund guard slip."
    refusals = {
        "it needs one to three edits": {"edits": []},
        "tests/test_orders.py isn't one of the project's code files": edit("x", "y", file="tests/test_orders.py"),
        "its text to change appears 0 times in shop/refunds.py, not once": edit("not in the file", "y"),
        "it changes nothing": edit("    if amount <= 0:\n", "    if amount <= 0:\n"),
        "it adds an import": edit("from shop.store import OrderStore\n", "from shop.store import OrderStore\nimport json\n"),
        "it reaches for files, processes or the network": edit("    store.save(order)\n", "    open('/tmp/x', 'w')\n"),
        "shop/refunds.py no longer parses": edit("    if amount <= 0:\n", "    if amount <= 0\n"),
        "it changes more than three lines": edit(
            "    order[\"refunded\"] += amount\n", "    a = 1\n    b = 2\n    c = 3\n    order[\"refunded\"] += amount + a + b + c\n"),
    }
    for want, item in refusals.items():
        assert forge.screen(item, files) == (want, None), want

    async def chat(messages, model=None, temperature=0.4):
        assert temperature == 0.8 and "FILE shop/refunds.py" in messages[1]["content"]
        return json.dumps({"bugs": [edit("    if amount <= 0:\n", "    if amount < 0:\n"),
                                    edit("    store.save(order)\n", "    __import__('os').system('ls')\n")]})
    candidates, refused = run(forge.propose(TASK, 2, chat=chat))
    assert [x["id"] for x in candidates] == [c["id"]]
    assert refused == [{"id": "-", "description": "proposed: A refund guard slip.",
                        "reason": "it reaches for files, processes or the network"}]


# ── calibrating ──────────────────────────────────────────────────────────────

def _room(room, task, tickets, status="graded"):
    return {"room_id": room, "metadata": {"session": {"fix": {"task_id": task, "grading": {
        "status": status, "tickets": [{"bug": b, "status": s, "state": st, "minutes": m} for b, s, st, m in tickets]}}}}}


def test_solve_rates_come_from_graded_interviews_only():
    rows = [_room("r1", TASK, [("a", "done", "fixed", 12), ("b", "done", "open", 30), ("c", "locked", None, None)]),
            _room("r2", TASK, [("a", "done", "fixed", 8)], status="grading"),
            {"room_id": "r3", "metadata": {}}]
    assert forge.solve_records(rows) == [
        {"room": "r1", "task_id": TASK, "bug": "a", "solved": True, "minutes": 12},
        {"room": "r1", "task_id": TASK, "bug": "b", "solved": False, "minutes": 30}]


def test_calibration_moves_difficulty_by_real_solve_rates_and_retires_outliers(monkeypatch):
    bugs = [{"id": "easy", "difficulty": 1}, {"id": "mid", "difficulty": 2}, {"id": "hard", "difficulty": 3},
            {"id": "hard2", "difficulty": 3}, {"id": "new", "difficulty": 2}]
    monkeypatch.setattr(tasks, "manifest", lambda task_id: {"bugs": bugs})

    def tries(bug, solved, n, room="r"):
        return [{"room": f"{room}{i}", "task_id": TASK, "bug": bug, "solved": i < solved, "minutes": 10 + i} for i in range(n)]
    records = [*tries("easy", 4, 4), *tries("mid", 1, 10), *tries("hard", 10, 10), *tries("hard2", 0, 10),
               *tries("new", 0, 3), {"room": "x", "task_id": "other-task", "bug": "mid", "solved": True, "minutes": 1}]
    c = forge.calibrate(TASK, records, now="2026-12-05T00:00:00+00:00")
    b = c["bugs"]
    assert c["interviews"] == 10 and c["attempts"] == 37 and c["computed_at"] == "2026-12-05T00:00:00+00:00"
    assert b["easy"]["difficulty"] is None and not b["easy"]["retired"]                  # too few attempts to move
    assert b["mid"]["posterior"] == round((1 + 4 * 0.55) / 14, 3) and b["mid"]["difficulty"] == 3 and not b["mid"]["retired"]
    assert b["hard"]["difficulty"] == 1 and b["hard"]["retired"]
    assert b["hard"]["reason"] == "fixed in 10 of 10 interviews (100%): it plays like difficulty 1, not 3"
    assert b["hard2"]["difficulty"] == 3 and b["hard2"]["retired"] and b["hard2"]["reason"].startswith("nobody fixed it")
    assert b["new"]["attempts"] == 3 and b["new"]["median_minutes"] is None
    assert b["easy"]["median_minutes"] == 11.5 and b["mid"]["rate"] == 0.1


def test_the_calibrate_command_reads_an_export_and_writes_the_record(scratch, tmp_path, monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent.parent / "scripts"))
    cli = importlib.import_module("bug_forge")
    export = tmp_path / "rooms.json"
    export.write_text(json.dumps({"rows": [_room(f"r{i}", TASK, [("bulk-discount-threshold", "done", "fixed", 9)])
                                           for i in range(5)]}))
    assert cli._calibrate(argparse.Namespace(task=TASK, source=str(export))) == 0
    record = json.loads((scratch / tasks.CALIBRATION_FILE).read_text())
    assert record["interviews"] == 5 and record["bugs"]["bulk-discount-threshold"]["solved"] == 5
    out = capsys.readouterr().out
    assert "5 tickets reached in 5 graded interview(s)" in out and "bulk-discount-threshold: fixed 5 of 5 (difficulty 1)" in out
    assert tasks.summary(TASK)["calibration_interviews"] == 5


# ── the draw ─────────────────────────────────────────────────────────────────

LADDERS = [["a1", "b1", "c1"], ["a2", "b1", "c2"], ["a1", "b2", "c1"], ["a2", "b2", "c2"]]


@pytest.mark.ladders
def test_each_interview_draws_its_own_ladder_and_keeps_it(monkeypatch):
    levels = {"a": 1, "b": 2, "c": 3}
    monkeypatch.setattr(tasks, "usable_ladders", lambda task_id: LADDERS)
    monkeypatch.setattr(tasks, "slots", lambda task_id: [1, 2, 3])
    monkeypatch.setattr(tasks, "level", lambda task_id, b: levels[b[0]])
    monkeypatch.setattr(tasks, "validated_bugs", lambda task_id: sorted({b for x in LADDERS for b in x}))
    draws = [controller.choose_ladder(TASK, f"room-{i}", 3) for i in range(40)]
    assert draws == [controller.choose_ladder(TASK, f"room-{i}", 3) for i in range(40)]    # same room, same ladder
    assert sorted(map(tuple, {tuple(d) for d in draws})) == sorted(map(tuple, LADDERS))     # all of them get drawn
    assert controller.choose_ladder(TASK, "room-1", 2) == controller.choose_ladder(TASK, "room-1", 3)[:2]

    # A bug that plays at another difficulty than its ticket's place: ladders without it come first.
    monkeypatch.setattr(tasks, "level", lambda task_id, b: 3 if b == "a2" else levels[b[0]])
    assert {tuple(controller.choose_ladder(TASK, f"room-{i}", 3)) for i in range(40)} == {("a1", "b1", "c1"), ("a1", "b2", "c1")}

    stage = {"items": [{"id": "T1"}, {"id": "T2"}, {"id": "T3"}]}
    first = controller.tickets_for(TASK, stage, "room-7")
    assert [t["item"] for t in first] == ["T1", "T2", "T3"] and stage["ladder"] == [t["bug"] for t in first]
    assert controller.tickets_for(TASK, stage, "another seed") == first                    # kept in the stage

    monkeypatch.setattr(tasks, "usable_ladders", lambda task_id: [])
    with pytest.raises(controller.FixError, match="enough validated bugs"):
        controller.choose_ladder(TASK, "room-1", 3)


def test_retired_bugs_leave_the_draw(monkeypatch):
    monkeypatch.setattr(tasks, "validated_ladders", lambda task_id: LADDERS)
    monkeypatch.setattr(tasks, "calibration", lambda task_id: {"bugs": {"b2": {"retired": True, "difficulty": 1},
                                                                        "c2": {"retired": False, "difficulty": 2}}})
    assert tasks.retired_bugs(TASK) == {"b2"}
    assert tasks.usable_ladders(TASK) == [["a1", "b1", "c1"], ["a2", "b1", "c2"]]
    assert tasks.level(TASK, "c2") == 2                                              # calibrated
    assert tasks.level(TASK, "bulk-discount-threshold") == 1                         # declared, until then


def test_the_task_draws_only_from_validated_ladders():
    usable = tasks.usable_ladders(TASK)
    assert usable and usable[0] == ["bulk-discount-threshold", "rounding-half-up", "refund-summary-cache"]
    proved = set(tasks.validated_bugs(TASK))
    assert all(set(x) <= proved and [tasks.level(TASK, b) for b in x] == tasks.slots(TASK) for x in usable)


# ── forged bugs in the task ──────────────────────────────────────────────────

@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """A copy of the task (code, tests and manifest; no forged bugs or records) that a test can change."""
    shutil.copytree(tasks.TASKS_DIR / TASK, tmp_path / TASK,
                    ignore=shutil.ignore_patterns(tasks.FORGE_FILE, tasks.CALIBRATION_FILE, "validation.json"))
    monkeypatch.setattr(tasks, "TASKS_DIR", tmp_path)
    tasks._manifest.cache_clear()
    yield tmp_path / TASK
    tasks._manifest.cache_clear()


def test_forged_bugs_join_the_task_and_need_validating_again(scratch):
    before = tasks.fingerprint(TASK)
    forged = {**tasks.bug(TASK, "bulk-discount-threshold"), "id": "forge-pricing-test-000000", "operator": "boundary"}
    (scratch / tasks.FORGE_FILE).write_text(json.dumps({"task": TASK, "bugs": [forged]}))
    bugs = tasks.manifest(TASK)["bugs"]
    assert [b["id"] for b in bugs][-1] == "forge-pricing-test-000000" and bugs[-1]["source"] == "forge"
    assert tasks.fingerprint(TASK) != before                                        # forged bugs must be proved
    after = tasks.fingerprint(TASK)
    (scratch / tasks.CALIBRATION_FILE).write_text(json.dumps({"bugs": {}}))
    assert tasks.fingerprint(TASK) == after                                         # solve rates aren't code
    assert tasks.validated_bugs(TASK) == []                                         # no validation for it yet
    s = tasks.summary(TASK)
    assert {b["id"]: (b["source"], b["base"]) for b in s["bugs"]}["forge-pricing-test-000000"] == ("forge", False)
    assert s["slots"] == [1, 2, 3] and s["ladders"] == {"validated": 0, "usable": 0}


def test_a_forge_run_keeps_tickets_and_records_what_it_set_aside(scratch, monkeypatch):
    by_id = {m["id"]: m for m in forge.mutants(tasks.repo_files(TASK))}
    picked = [by_id["forge-refunds-boundary-421ae3"], by_id["forge-api-constant-8d1c01"], by_id["forge-store-missing-guard-591149"]]
    monkeypatch.setattr(forge, "mutants", lambda files, package=None: picked)
    monkeypatch.setattr(forge, "trial", lambda task_id, candidates, **kw: {
        "forge-refunds-boundary-421ae3": {**_obs(), "hidden": ["test_refund_cannot_exceed_the_total"]},
        "forge-api-constant-8d1c01": _obs(hidden=0),
        "forge-store-missing-guard-591149": {**_obs(), "hidden": ["test_unknown_orders_are_not_found"]}})
    sent = []
    chat = _chat([GOOD, {"ticket_title": "x"}, {"ticket_title": "x"}, {"ticket_title": "x"}], [FINE], sent,
                 notes=[{**NOTES, "title": "Refund guard"}])

    dry = run(forge.run(TASK, write=False, chat=chat))
    assert dry["kept"] == ["forge-refunds-boundary-421ae3", "forge-store-missing-guard-591149"] and not sent
    assert not (scratch / tasks.FORGE_FILE).exists()

    out = run(forge.run(TASK, chat=chat))
    assert [b["id"] for b in out["added"]] == ["forge-refunds-boundary-421ae3"]
    assert out["dropped"][0]["reason"] == "the ticket didn't have every field, at the length asked for"
    record = json.loads((scratch / tasks.FORGE_FILE).read_text())
    bug = record["bugs"][0]
    assert bug["title"] == "Refund guard" and bug["ticket"] == {"title": GOOD["ticket_title"], "body": GOOD["ticket_body"]}
    assert bug["hidden_tests"] == ["test_refund_cannot_exceed_the_total"] and bug["difficulty"] == bug["estimate"]["level"] == 2
    assert bug["where"] == "shop/refunds.py:15 in refund(): <= → <" and bug["operator"] == "boundary"
    assert record["last_run"]["set_aside"] == {"no hidden test fails": 1,
                                               "the ticket didn't have every field, at the length asked for": 1}
    assert tasks.bug(TASK, "forge-refunds-boundary-421ae3")["source"] == "forge"
    again = run(forge.run(TASK, write=False, chat=chat))
    assert "forge-refunds-boundary-421ae3" not in again["kept"]                    # known bugs aren't tried again


def test_a_forged_ticket_is_written_again_without_forging_the_bug_again(scratch, monkeypatch, capsys):
    by_id = {m["id"]: m for m in forge.mutants(tasks.repo_files(TASK))}

    def forged(bug_id, check):
        c = by_id[bug_id]
        return {"id": bug_id, "title": "Old", "difficulty": 2, "category": c["category"], "operator": c["operator"],
                "where": c["description"], "ticket": {"title": "Old ticket title", "body": "Old body"},
                "edits": c["edits"], "hidden_tests": [check], "visible_fails": False, "root_cause": "The old one.",
                "probes": ["Old?", "Older?"]}
    refund, store = "forge-refunds-boundary-421ae3", "forge-store-missing-guard-591149"
    (scratch / tasks.FORGE_FILE).write_text(json.dumps({"task": TASK, "bugs": [
        forged(refund, "test_refund_cannot_exceed_the_total"), forged(store, "test_unknown_orders_are_not_found")]}))
    monkeypatch.setattr(forge, "trial", lambda task_id, candidates, **kw: {
        refund: {**_obs(), "hidden": ["test_refund_cannot_exceed_the_total"]},
        store: {**_obs(), "hidden": ["test_some_other_check"]}})           # the code moved under it
    sent = []
    monkeypatch.setattr(forge, "_chat", _chat([GOOD], [FINE], sent))
    with pytest.raises(tasks.TaskError, match="Not bugs Bug Forge made for py-fastapi-orders: bulk-discount-threshold"):
        run(forge.reticket(TASK, ["bulk-discount-threshold"]))               # hand-written tickets stay as written

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent.parent / "scripts"))
    cli = importlib.import_module("bug_forge")
    proved = []
    monkeypatch.setattr(cli, "prove", lambda task, ladders: proved.append((task, ladders)) or {"ok": True})
    assert cli._reticket(argparse.Namespace(task=TASK, bugs=[refund, store], ladders=12)) == 0
    assert proved == [(TASK, 12)]                                            # new tickets: the task is proved again
    out = capsys.readouterr().out
    assert f"{refund}: new ticket “{GOOD['ticket_title']}”" in out
    assert f"{store}: kept its ticket (it no longer breaks the checks it was proved with: validate the task first)" in out
    ticket_call, notes_call = sent[0][1]["content"], sent[1][1]["content"]
    assert "def test_refund_cannot_exceed_the_total" in ticket_call and "refund(): <= → <" not in ticket_call
    assert "shop/refunds.py:15 in refund(): <= → <" in notes_call                 # only the notes see the bug

    record = json.loads((scratch / tasks.FORGE_FILE).read_text())
    new, kept = record["bugs"]
    assert new["ticket"] == {"title": GOOD["ticket_title"], "body": GOOD["ticket_body"]} and new["title"] == GOOD["title"]
    assert new["root_cause"] == GOOD["root_cause"] and new["probes"] == GOOD["probes"] and new["reticketed_at"]
    assert new["edits"] == by_id[refund]["edits"] and new["hidden_tests"] == ["test_refund_cannot_exceed_the_total"]
    assert kept == forged(store, "test_unknown_orders_are_not_found") and record["updated_at"] == new["reticketed_at"]

    assert cli._reticket(argparse.Namespace(task=TASK, bugs=[store], ladders=12)) == 1
    assert proved == [(TASK, 12)]                                            # nothing new: nothing to prove
