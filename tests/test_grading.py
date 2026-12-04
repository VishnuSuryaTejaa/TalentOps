"""Final hidden grading of the coding stage, on the local runner, and the ratings it measures."""
from __future__ import annotations

import asyncio
import datetime as dt

import pytest

from app.agents import evaluator_v2, judges
from app.config import settings
from app.rooms import stages
from app.services import interview_kits as kits
from app.services import scoring
from app.workspace import grading, tasks

T = "py-fastapi-orders"
LADDER = ["bulk-discount-threshold", "rounding-half-up", "refund-summary-cache"]
START = tasks.workspace_files(T, LADDER)
REPRO = '''def test_exactly_1000_gets_the_discount(client):
    r = client.post("/orders", json={"currency": "INR", "items": [{"sku": "a", "unit_price": "1000.00", "quantity": 1}]})
    assert r.json()["discount"] == "100.00"


def test_just_below_gets_none(client):
    r = client.post("/orders", json={"currency": "INR", "items": [{"sku": "a", "unit_price": "999.99", "quantity": 1}]})
    assert r.json()["discount"] == "0.00"
'''
MINE_IN_OFFICIAL_FILE = '''

def test_my_own_case_in_the_official_file(client):
    r = client.post("/orders", json={"currency": "JPY", "items": [{"sku": "a", "unit_price": "250", "quantity": 4}]})
    assert r.json()["discount"] == "100"
'''


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def local_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)


def fixes(*bug_ids: str) -> dict[str, str]:
    """The files of these bugs with each bug undone (the official fix)."""
    out: dict[str, str] = {}
    for b in bug_ids:
        for e in tasks.bug(T, b)["edits"]:
            out[e["file"]] = out.get(e["file"], START[e["file"]]).replace(e["replace"], e["find"])
    return out


def finished(changed: dict[str, str], *, submitted: int = 0, runs: tuple[str, ...] = (), deleted: tuple[str, ...] = (),
             end: str = "candidate_done", keep: bool = True) -> tuple[dict, dict]:
    """A practice coding stage that has ended with these final files (new paths are added files)."""
    now = dt.datetime.now(dt.timezone.utc)
    flow = stages.begin(stages.build("practice"), now - dt.timedelta(minutes=20))
    stage = flow["stages"][0]
    for k in range(submitted):
        stages.item_done(flow, now - dt.timedelta(minutes=15 - 4 * k), stage["items"][k]["id"])
    if stages.current(flow):
        (stages.candidate_done(flow, now) if end == "candidate_done" else stages.end(flow, now, end))
    fix = {"task_id": T, "workspace": {"bugs": LADDER, "fingerprint": tasks.fingerprint(T), "box": {"name": "pr-test"}},
           "tickets": [{"item": it["id"], "bug": b} for it, b in zip(stage["items"], LADDER)],
           "runs": [{"kind": k} for k in runs], "closed": True,
           "final": {"changed": sorted(p for p in changed if p in START), "added": sorted(p for p in changed if p not in START),
                     "deleted": sorted(deleted), "files": dict(changed) if keep else {}}}
    return fix, flow


# ── grading the final code ───────────────────────────────────────────────────

def test_final_grading_measures_each_ticket_and_the_candidates_own_tests():
    changed = {**fixes(*LADDER[:2]), "tests/test_boundary.py": REPRO,
               "tests/test_orders.py": START["tests/test_orders.py"] + MINE_IN_OFFICIAL_FILE}
    fix, flow = finished(changed, submitted=2, runs=("tests", "tests", "submit", "tests", "submit"))
    g = run(grading.ensure(fix, flow))
    assert g["status"] == "graded" and g["ran"] and fix["grading"] is g
    assert [(t["state"], t["tests_passed"], t["submitted"], t["status"]) for t in g["tickets"]] == [
        ("fixed", 2, True, "done"), ("fixed", 2, True, "done"), ("not_fixed", 0, False, "skipped")]
    assert g["tickets"][0]["minutes"] == 5.0 and g["regressions"] == []
    assert (g["suite"]["passed"], g["suite"]["total"]) == (12, 14)
    assert sorted(g["suite"]["failing"]) == ["test_full_refund_marks_the_order_refunded", "test_partial_refund_shows_on_the_order"]
    own = g["own_tests"]
    assert own["files"] == ["tests/test_boundary.py", "tests/test_orders.py"] and (own["total"], own["passed"]) == (3, 3)
    # Only the test that fails on the starting code (with an assertion) and passes now reproduces a bug.
    assert own["reproducing"] == ["test_exactly_1000_gets_the_discount", "test_my_own_case_in_the_official_file"]
    assert (g["test_runs"], g["submissions"]) == (3, 2)

    assert run(grading.ensure(fix, flow)) is g                          # graded once
    again = run(grading.grade(fix, flow))
    assert {k: v for k, v in again.items() if k != "graded_at"} == {k: v for k, v in g.items() if k != "graded_at"}

    assert scoring.measure_debugging(g)["rating"] == 3.0               # 3 of 6 difficulty points, nothing broken
    assert scoring.measure_testing(g)["rating"] == 3.0


def test_broken_behaviour_counts_against_the_candidate_but_remaining_bugs_dont():
    guard = 'if order["refunded"] + amount > order["total"]:'
    changed = {**fixes(LADDER[0]), "shop/refunds.py": START["shop/refunds.py"].replace(guard, "if False:")}
    fix, flow = finished(changed, submitted=1)
    g = run(grading.grade(fix, flow))
    # Refunds over the total now go through: three tests that passed at the start fail. The rounding and
    # refund-cache tests fail too, but the two bugs still in the code explain those.
    assert g["regressions"] == ["test_cannot_refund_more_than_was_paid", "test_refund_cannot_exceed_the_total",
                                "test_refund_retries_are_idempotent"]
    m = scoring.measure_debugging(g)
    assert m["rating"] == 1.0 and any("broke 3 tests" in f for f in m["facts"])


def test_final_code_that_doesnt_run_keeps_only_the_fixes_verified_on_submit():
    changed = {k: v + "\ndef half_typed(:\n" for k, v in fixes(*LADDER[:2]).items()}
    fix, flow = finished(changed, submitted=2, runs=("tests",))
    g = run(grading.grade(fix, flow))
    assert (g["status"], g["started"], g["ran"]) == ("graded", False, False)
    assert {t["state"] for t in g["tickets"]} == {"unknown"} and g["regressions"] == [] and g["suite"]["failing"] == []
    assert "SyntaxError" in g["output"]
    m = scoring.measure_debugging(g)
    assert m["rating"] == 3.0 and "only the fixes verified when submitted count: 2 of 3 tickets" in m["facts"][0]
    rows, results = scoring.coding_part(g, tasks.manifest(T)["competencies"])
    assert results["task.debugging"]["confidence"] == "low"
    assert scoring.coding_review(g) == ["Coding task: Their final code doesn't start. Watch the replay before deciding."]


def test_code_that_wasnt_kept_is_reported_not_guessed():
    fix, flow = finished(fixes(LADDER[0]), keep=False)
    g = run(grading.ensure(fix, flow))
    assert g["status"] == "not_graded" and "only its diff was stored" in g["reason"]
    fix, flow = finished({})
    fix["final"] = {"error": "box gone"}
    assert "box gone" in run(grading.grade(fix, flow))["reason"]
    fix["closed"] = False
    assert run(grading.ensure(fix, flow)) is None                       # the stage hasn't ended

    rows, results = scoring.coding_part(g, tasks.manifest(T)["competencies"])
    assert [r["id"] for r in rows] == ["task.debugging", "task.testing"]
    assert results["task.debugging"]["rating"] is None and results["task.debugging"]["confidence"] == "none"
    kit = kits.general_copy("Backend Engineer")["competencies"]
    comps = scoring.with_coding(kit, rows)
    ratings = {c["id"]: {"rating": 3.0, "confidence": "high", "votes": []} for c in kit}
    ratings.update(results)
    decision = scoring.recommend(ratings, comps, scoring.overall(ratings, comps))
    assert decision["recommendation"] == "Hold"
    assert decision["reasons"][0].startswith("Must-have “Debugging (coding task)” couldn't be measured: the final code is too large")


def test_the_candidates_files_cant_pose_as_official_tests():
    sneaky = "def test_discount_applies_at_exactly_the_threshold(client):\n    assert True\n"
    changed = {"tests_hidden/test_extra.py": sneaky, "tests/test_sneaky.py": sneaky}
    assert "tests_hidden/test_extra.py" not in tasks.grading_files(T, {**START, **changed})
    fix, flow = finished(changed)
    g = run(grading.grade(fix, flow))
    assert g["tickets"][0]["state"] == "not_fixed"                       # their test of the same name doesn't count
    assert g["own_tests"]["files"] == ["tests/test_sneaky.py"] and g["own_tests"]["reproducing"] == []

    cases = [{"name": "test_discount_applies_at_exactly_the_threshold", "module": "tests.test_mine", "passed": True},
             {"name": "test_tax_rounds_half_up_in_yen[a]", "module": "tests_hidden.test_grading", "passed": True},
             {"name": "test_tax_rounds_half_up_in_yen[b]", "module": "tests_hidden.test_grading", "passed": False}]
    results = tasks.official_results(T, cases, hidden_only=True)
    assert len(results) == 10 and not any(results.values())               # missing, impostor, or one case failing


# ── the measured ratings ─────────────────────────────────────────────────────

def _g(states, submitted=(), reproducing=(), regressions=0, ran=True, runs=1, own_files=()):
    return {"status": "graded", "ran": ran, "started": ran, "test_runs": runs, "regression_count": regressions,
            "regressions": [f"test_{k}" for k in range(regressions)],
            "tickets": [{"n": n, "difficulty": n, "state": s, "submitted": n in submitted, "tests_passed": 1, "tests_total": 2}
                        for n, s in enumerate(states, start=1)],
            "own_tests": {"files": list(own_files) or (["tests/test_x.py"] if reproducing else []), "total": 2, "passed": 2,
                          "reproducing": list(reproducing), "checked": True}}


@pytest.mark.parametrize("grading_, expected", [
    (_g(["fixed", "fixed", "fixed"], reproducing=["t"]), 4),
    (_g(["fixed", "fixed", "fixed"]), 3),                                  # all fixed, but no test guards against a return
    (_g(["fixed", "fixed", "not_fixed"]), 3),                              # 3 of 6 difficulty points
    (_g(["not_fixed", "not_fixed", "fixed"]), 3),                          # the hardest one alone is half
    (_g(["fixed", "not_fixed", "not_fixed"]), 2),
    (_g(["partly", "not_fixed", "not_fixed"]), 2),                         # the symptom, not the root cause
    (_g(["not_fixed", "not_fixed", "not_fixed"]), 1),
    (_g(["fixed", "fixed", "fixed"], reproducing=["t"], regressions=1), 3),
    (_g(["fixed", "not_fixed", "not_fixed"], regressions=2), 1),           # never below 1
    (_g(["unknown"] * 3, submitted=(1, 2), ran=False), 3),                 # didn't run: verified submissions count
])
def test_debugging_rule(grading_, expected):
    assert scoring.measure_debugging(grading_)["rating"] == expected


@pytest.mark.parametrize("grading_, expected", [
    (_g(["fixed"], runs=0), 1),
    (_g(["fixed"], runs=3), 2),
    (_g(["fixed"], runs=0, own_files=["tests/test_x.py"]), 2),             # wrote tests that don't reproduce anything
    (_g(["fixed"], runs=0, reproducing=["t"]), 3),
])
def test_testing_rule(grading_, expected):
    m = scoring.measure_testing(grading_)
    assert m["rating"] == expected
    assert ("stops at 3" in m["facts"][-1]) == (expected == 3)


def test_the_facts_read_as_plain_sentences():
    one = _g(["fixed"], submitted=(1,), reproducing=["test_exactly_1000"])
    one["own_tests"].update(total=1, passed=1)
    assert scoring.measure_debugging(one)["facts"] == [
        "Fixed the bug in the final code (ticket 1).", "Their own test reproduces a bug, guarding against it coming back."]
    assert scoring.measure_testing(one)["facts"][:3] == [
        "Ran the tests once.", "Wrote 1 test (tests/test_x.py); it passes on their final code.",
        "It reproduces a bug: test_exactly_1000 fails on the starting code and passes after the fix."]
    assert scoring.measure_debugging(_g(["fixed"] * 3, submitted=(1, 2, 3)))["facts"] == ["Fixed all 3 bugs in the final code."]
    assert scoring.measure_debugging(_g(["not_fixed"] * 3))["facts"] == ["Fixed none of the 3 bugs in the final code."]
    assert scoring.measure_testing(_g(["fixed"], runs=2, own_files=["tests/test_x.py"]))["facts"][:2] == [
        "Ran the tests twice.", "Wrote 2 tests (tests/test_x.py); both pass on their final code."]
    assert "but they couldn't run" in scoring.measure_testing(_g(["unknown"], ran=False, own_files=["tests/test_x.py"]))["facts"][1]


def test_a_low_confidence_reason_says_whether_the_judges_disagree_or_only_one_found_evidence():
    assert scoring.judges_unsure({"judges": 3, "votes": [{"rating": 3}, {"rating": 1}, {"rating": None}]}) \
        == "the judges disagree (3 · 1)"
    assert scoring.judges_unsure({"judges": 3, "votes": [{"rating": None}, {"rating": None}, {"rating": 1}]}) \
        == "only 1 of 3 judges found evidence (rated 1)"


def test_the_coding_task_carries_half_the_weight_and_its_must_have_gates_the_decision():
    kit = kits.general_copy("Backend Engineer")["competencies"]
    rows, results = scoring.coding_part(_g(["not_fixed"] * 3, runs=2), tasks.manifest(T)["competencies"])
    comps = scoring.with_coding(kit, rows)
    weights = {c["id"]: c["weight"] for c in comps}
    assert weights["role_expertise"] == 0.15 and weights["task.debugging"] == round(0.5 * 0.35 / 0.6, 4)
    assert weights["task.testing"] == round(0.5 * 0.25 / 0.6, 4) and abs(sum(weights.values()) - 1) < 0.001
    assert next(c for c in comps if c["id"] == "task.debugging")["must_have"]

    ratings = {c["id"]: {"rating": 3.5, "confidence": "high", "votes": []} for c in kit}
    ratings.update(results)
    decision = scoring.recommend(ratings, comps, scoring.overall(ratings, comps))
    assert decision == {"recommendation": "Reject",
                        "reasons": ["Must-have “Debugging (coding task)” rated 1/4 (measured by the tests)."]}

    cut = {**_g(["not_fixed"] * 3, runs=2), "stage_cut_short": True, "end_reason": "abandoned"}
    rows, results = scoring.coding_part(cut, tasks.manifest(T)["competencies"])
    ratings.update(results)
    decision = scoring.recommend(ratings, comps, scoring.overall(ratings, comps))
    assert decision["recommendation"] == "Hold"
    assert decision["reasons"] == ["Must-have “Debugging (coding task)” is uncertain: the coding stage was cut short (abandoned)."]


# ── in the evaluation ────────────────────────────────────────────────────────

def _session_with_coding(g: dict, history: bool = True) -> tuple[dict, dict]:
    kit = kits.general_copy("Backend Engineer")
    plan = kits.plan_questions(kit, 20)
    session = {"plan": plan, "assessments": [],
               "history": [{"question": plan[0]["text"], "answer": "I fixed a slow refund endpoint with an index.",
                            "qid": plan[0]["qid"], "kit_q": 1, "kind": "question"}] if history else [],
               "fix": {"task_id": T, "closed": True, "grading": g, "tickets": []}}
    return session, kit


@pytest.fixture
def fake_judges(monkeypatch):
    calls = []

    async def run_judge(model, *, role_title, competencies, answers):
        calls.append([c["id"] for c in competencies])
        ratings = {c["id"]: {"rating": 3, "rationale": "ok", "evidence": [{"id": "T1:0-10", "turn": 1, "quote": "q"},
                                                                          {"id": "T1:11-20", "turn": 1, "quote": "r"}]}
                   for c in competencies}
        return {"judge": model, "model": model, "status": "ok", "ratings": ratings, "dropped": 0}

    async def write_summary(model, **kwargs):
        calls.append(("summary", [c["id"] for c in kwargs["competencies"]]))
        return {"summary": "Summary.", "strengths": [], "concerns": []}
    monkeypatch.setattr(judges, "run_judge", run_judge)
    monkeypatch.setattr(judges, "write_summary", write_summary)
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")
    return calls


def _rubric(kit):
    return {"competencies": [{"competency_id": c["id"], "name": c["name"], "weight": c["weight"],
                              "must_have": c["must_have"], "anchors": c["anchors"]} for c in kit["competencies"]]}


def test_the_scorecard_shows_the_measured_coding_ratings_beside_the_judged_ones(fake_judges):
    g = {**_g(["fixed", "not_fixed", "not_fixed"], runs=2), "task_id": T, "version": grading.VERSION,
         "files_hash": "abc", "output": "x"}
    g["tickets"] = [{**t, "bug": b, "status": s} for t, b, s in zip(g["tickets"], LADDER, ("done", "timed_out", "not_reached"))]
    session, kit = _session_with_coding(g)
    out = run(evaluator_v2.evaluate(role_title="Backend Engineer", rubric=_rubric(kit), session=session, turns=None, kit=kit))
    assert all(not any(i.startswith("task.") for i in ids) for ids in fake_judges[:3])     # judges rate the conversation only
    assert fake_judges[3] == ("summary", [c["id"] for c in kit["competencies"]] + ["task.debugging", "task.testing"])
    rows = {d["competency_id"]: d for d in out["detailed_competencies"]}
    debugging = rows["task.debugging"]
    assert (debugging["rating"], debugging["confidence"], debugging["source"], debugging["basis"]) == (2.0, "high", "coding", "tests")
    assert debugging["facts"][0].startswith("Fixed 1 of 3 bugs in the final code (ticket 1)")
    assert rows["problem_solving"]["source"] == "kit" and rows["problem_solving"]["weight"] == 0.125
    rec = out["final_recommendation"]
    assert rec["hiring_recommendation"] == "Hold"
    assert rec["reasons"] == ["Must-have “Debugging (coding task)” is below the bar at 2/4."]
    # Overall: kit at 3 for half the weight, debugging 2 and testing 2 for the other half.
    assert rec["overall_rating"] == 2.5
    v2 = out["scorecard"]["v2"]
    assert v2["rules"]["coding_share"] == 0.5 and v2["coding"]["tickets"][0]["state"] == "fixed" and "output" not in v2["coding"]
    nxt = {n["competency_id"]: n for n in v2["next_round"]}
    # The probes of the bugs they didn't fix come first (ticket 3 was never reached).
    assert nxt["task.debugging"]["questions"] == tasks.bug(T, LADDER[1])["probes"][:2]


def test_a_candidate_who_only_did_the_coding_stage_is_still_evaluated(fake_judges):
    g = {**_g(["fixed", "fixed", "fixed"], reproducing=["t"], runs=2), "task_id": T, "version": grading.VERSION}
    session, kit = _session_with_coding(g, history=False)
    out = run(evaluator_v2.evaluate(role_title="Backend Engineer", rubric=_rubric(kit), session=session, turns=None, kit=kit))
    assert fake_judges == [("summary", [c["id"] for c in kit["competencies"]] + ["task.debugging", "task.testing"])]
    rows = {d["competency_id"]: d["rating"] for d in out["detailed_competencies"]}
    assert (rows["task.debugging"], rows["task.testing"], rows["problem_solving"]) == (4.0, 3.0, None)
    assert out["final_recommendation"]["hiring_recommendation"] == "Hold"            # half the weight has no evidence
    with pytest.raises(ValueError):
        run(evaluator_v2.evaluate(role_title="x", rubric=_rubric(kit), session={"history": []}, turns=None, kit=kit))
