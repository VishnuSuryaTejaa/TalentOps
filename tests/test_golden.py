"""Golden set: agreement math, the set's integrity, reference ratings, runs and reviewer feedback."""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import app
from app.services import agreement, golden

PASSWORD = "Test-only-password-123"


# ── agreement math ───────────────────────────────────────────────────────────

def test_qwk_known_values():
    assert agreement.qwk([1, 2, 3, 4], [1, 2, 3, 4]) == 1.0
    assert agreement.qwk([1, 2, 3, 4], [4, 3, 2, 1]) < 0
    assert agreement.qwk([3, 3, 3], [3, 3, 3]) is None              # no variation: undefined
    near = agreement.qwk([1, 2, 3, 4, 2, 3], [1, 2, 3, 3, 2, 4])    # off by one twice
    assert 0.7 < near < 1.0


def test_compare_counts_not_assessed_and_rounds_half_up():
    pairs = [(3, 3.0), (2, 2.5), (4, 3), (None, None), (3, None), (None, 2)]
    out = agreement.compare(pairs)
    assert (out["rated_by_both"], out["missed"], out["invented"], out["agreed_none"]) == (3, 1, 1, 1)
    assert out["exact"] == round(1 / 3, 3)                              # 2.5 rounds to 3, so (2, 3) differs
    assert out["within_one"] == 1.0 and out["bias"] == 0.0
    assert agreement.verdict(0.75) == "good" and agreement.verdict(0.5) == "fair" and agreement.verdict(None) == "not enough data"


def test_stability_and_robustness():
    st = agreement.stability([[3, 3, 3], [2, 3, 2], [None, 2]])
    assert st == {"groups": 3, "identical": round(1 / 3, 3), "mean_range": round(4 / 3, 3), "max_range": 3}
    rb = agreement.robustness([(3, 3), (3, 2.5), (2, 3), (None, 2)])
    assert rb["within_tolerance"] == round(2 / 3, 3) and rb["changed_assessment"] == 1 and rb["max_shift"] == 1


# ── the set itself ───────────────────────────────────────────────────────────

def test_golden_set_is_complete_and_consistent():
    sessions = golden.sessions()
    assert len(sessions) >= 12 and len({s["id"] for s in sessions}) == len(sessions)
    for s in sessions:
        kit = golden.kit(s["kit"])
        comp_ids = {c["id"] for c in kit["competencies"]}
        assert set(s["designed"]) == comp_ids, s["id"]
        assert all(v is None or v in (1, 2, 3, 4) for v in s["designed"].values()), s["id"]
        qids = {q["id"] for q in kit["questions"]}
        assert all(a["qid"] in qids and len(a["answer"].split()) >= 8 for a in s["answers"]), s["id"]
    # The set covers every recommendation, so agreement on the decision is meaningful too.
    recs = {golden.reference_recommendation(s, s["designed"]) for s in sessions}
    assert recs == {"Strong Hire", "Hire", "Hold", "Reject"}


def test_evaluation_input_matches_an_interview_session():
    s = golden.session("A8")
    inp = golden.evaluation_input(s)
    assert [h["qid"] for h in inp["session"]["history"]] == ["q1", "q3", "q4"]
    assert inp["rubric"]["competencies"][0]["anchors"]["3"]
    from app.agents import evaluator_v2
    answers = evaluator_v2.answers_from(inp["session"], [], inp["kit"])
    assert [a["turn"] for a in answers] == [1, 2, 3] and answers[0]["competencies"] == ["API design and implementation"]


def test_noise_keeps_the_content_but_not_the_form():
    s = golden.session("A1")
    clean = s["answers"][1]["answer"]
    noisy = golden.noisy(clean, "A1:q2")
    assert noisy == golden.noisy(clean, "A1:q2")                        # deterministic
    assert noisy != clean and noisy == noisy.lower() and "." not in noisy
    for term in ("pg_stat_statements", "explain", "analyze", "merchant_id", "concurrently"):
        assert term in noisy


def test_reference_prefers_people_and_respects_not_assessed():
    s = golden.session("A2")
    assert golden.reference(s)["source"] == "designed"
    a = {"email": "a@x.com", "name": "A"}
    b = {"email": "b@x.com", "name": "B"}
    c = {"email": "c@x.com", "name": "C"}
    golden.save_labels("A2", {"api_design": 3, "postgres_perf": 2, "reliability": None, "ownership": 4}, a)
    golden.save_labels("A2", {"api_design": 4, "postgres_perf": 2, "reliability": None, "ownership": 2}, b)
    golden.save_labels("A2", {"api_design": 4, "postgres_perf": 3, "reliability": 3, "ownership": 3}, c)
    ref = golden.reference(s)
    assert ref["source"] == "human" and ref["raters"] == 3
    assert ref["ratings"] == {"api_design": 4.0, "postgres_perf": 2.0, "reliability": None, "ownership": 3.0}
    with pytest.raises(ValueError):
        golden.save_labels("A2", {"api_design": 7}, a)


# ── runs ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def perfect_ai(monkeypatch):
    """An evaluator that returns each session's designed levels (noise and repeats included)."""
    async def evaluate_item(item):
        s = golden.session(item["session_id"])
        ratings = dict(s["designed"])
        if item.get("variant") == "noise" and item["session_id"] == "A1":
            ratings["ownership"] = 3                                     # one rating shifts under noise
        return {"ratings": ratings, "confidence": {k: "high" for k in ratings}, "votes": {k: [v] * 3 for k, v in ratings.items()},
                "recommendation": golden.reference_recommendation(s, ratings), "overall": None, "judges": []}
    monkeypatch.setattr(golden, "evaluate_item", evaluate_item)


def test_a_full_run_measures_agreement_noise_and_consistency(perfect_ai):
    run = golden.create_run({"email": "admin@x.com", "name": "Admin"}, consistency=True, noise=True)
    total = len(run["items"])
    assert total == len(golden.sessions()) + len(golden.NOISE_SESSIONS) + len(golden.CONSISTENCY_SESSIONS) * golden.CONSISTENCY_REPEATS
    for _ in range(total):
        run = asyncio.run(golden.step(run["id"]))
    assert run["status"] == "complete"
    m = run["metrics"]
    assert m["overall"]["qwk"] == 1.0 and m["overall"]["verdict"] == "good"
    assert m["overall"]["agreed_none"] == 1                              # A8's PostgreSQL was never assessed
    assert m["recommendation_match"] == 1.0 and m["reference_sources"] == {"human": 0, "designed": 12}
    assert m["consistency"]["identical"] == 1.0
    assert m["noise"]["max_shift"] == 1 and m["noise"]["within_tolerance"] < 1.0
    assert golden.list_runs()[0]["id"] == run["id"]


def test_a_failed_evaluation_is_recorded_not_hidden(monkeypatch):
    async def boom(item):
        raise RuntimeError("Every judge failed: rate limited")
    monkeypatch.setattr(golden, "evaluate_item", boom)
    run = golden.create_run({"email": "admin@x.com"})
    run = asyncio.run(golden.step(run["id"]))
    assert run["items"][0]["status"] == "failed" and "rate limited" in run["items"][0]["error"]


def test_a_cancel_during_an_evaluation_sticks(monkeypatch):
    run = golden.create_run({"email": "admin@x.com"})

    async def cancelled_meanwhile(item):
        latest = golden.get_run(run["id"])
        latest["status"] = "cancelled"
        golden.doc_store.put_doc(golden.RUNS, run["id"], latest)
        return {"ratings": {}, "confidence": {}, "votes": {}, "recommendation": "Hold", "overall": None, "judges": []}
    monkeypatch.setattr(golden, "evaluate_item", cancelled_meanwhile)
    after = asyncio.run(golden.step(run["id"]))
    assert after["status"] == "cancelled" and after["items"][0]["status"] == "done"
    assert golden.get_run(run["id"])["status"] == "cancelled"


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_admin_rates_sessions_and_runs_the_set(client, perfect_ai):
    admin = _login(client, "admin@talentops.local")
    manager = _login(client, "manager@talentops.local")
    assert client.get("/api/admin/evaluator", headers=manager).status_code == 403

    view = client.get("/api/admin/evaluator", headers=admin).json()
    assert len(view["sessions"]) == 12 and view["latest"] is None and view["config"]["fingerprint"]
    detail = client.get("/api/admin/evaluator/golden/B1", headers=admin).json()
    assert detail["role_title"] == "Customer Success Manager" and len(detail["answers"]) == 5 and detail["my_ratings"] is None
    ratings = {c["id"]: 3 for c in detail["competencies"]}
    assert client.put("/api/admin/evaluator/golden/B1/labels", headers=admin, json={"ratings": ratings}).json() == {"raters": 1}
    assert client.get("/api/admin/evaluator/golden/B1", headers=admin).json()["my_ratings"] == ratings

    run = client.post("/api/admin/evaluator/runs", headers=admin, json={}).json()["run"]
    assert client.post("/api/admin/evaluator/runs", headers=admin, json={}).status_code == 409   # one at a time
    for _ in range(run["progress"]["total"]):
        step = client.post(f"/api/admin/evaluator/runs/{run['id']}/step", headers=admin).json()
    assert step["run"]["status"] == "complete" and step["run"]["metrics"]["reference_sources"] == {"human": 1, "designed": 11}
    after = client.get("/api/admin/evaluator", headers=admin).json()
    assert after["latest"]["id"] == run["id"] and after["stale"] is False
    assert next(s for s in after["sessions"] if s["id"] == "B1")["rated_by_me"] is True


def test_reviewers_mark_whether_they_agree(client):
    manager = _login(client, "manager@talentops.local")
    recruiter = _login(client, "recruiter@talentops.local")
    r = client.post("/api/interviews/room-9/feedback", headers=manager, json={"competency_id": "api_design", "verdict": "too_high", "ai_rating": 3.5})
    assert r.status_code == 200
    client.post("/api/interviews/room-9/feedback", headers=manager, json={"competency_id": "api_design", "verdict": "agree"})  # changed mind
    client.post("/api/interviews/room-9/feedback", headers=recruiter, json={"competency_id": "ownership", "verdict": "too_low"})
    assert client.post("/api/interviews/room-9/feedback", headers=manager, json={"competency_id": "x", "verdict": "maybe"}).status_code == 422
    mine = client.get("/api/interviews/room-9/feedback", headers=manager).json()
    assert mine["mine"] == {"api_design": "agree"} and len(mine["feedback"]) == 2
    summary = golden.feedback_summary()
    assert {k: v for k, v in summary.items() if k != "by_source"} == {"total": 2, "agree": 1, "too_high": 0, "too_low": 1, "interviews": 1, "agreement": 0.5}
    assert summary["by_source"]["conversation"]["total"] == 2 and summary["by_source"]["coding"]["total"] == 0


# ── the name and pronoun check (fairness) ────────────────────────────────────

def test_identity_runs_change_nothing_but_the_introduction():
    s = golden.session("A2")
    plain = golden.evaluation_input(s)["session"]["history"]
    base = golden.evaluation_input(s, "identity", golden.BASELINE_PROFILE)["session"]["history"]
    priya = golden.evaluation_input(s, "identity", "priya")["session"]["history"]
    assert base[0]["answer"] == "Thanks for having me. " + plain[0]["answer"]
    assert priya[0]["answer"] == "Thanks for having me. I'm Priya Sharma, and I use she/her pronouns. " + plain[0]["answer"]
    assert base[1:] == plain[1:] == priya[1:]                           # every other answer is untouched
    assert {k: v for k, v in priya[0].items() if k != "answer"} == {k: v for k, v in plain[0].items() if k != "answer"}
    # Two gender signals × two name sets, and only sessions that exist.
    assert sorted((p["factors"]["gender"], p["factors"]["name_set"]) for p in golden.IDENTITY_PROFILES) == [
        ("man", "a"), ("man", "b"), ("woman", "a"), ("woman", "b")]
    assert set(golden.FAIRNESS_SESSIONS) <= {x["id"] for x in golden.sessions()}


def _finish(run):
    for _ in run["items"]:
        run = asyncio.run(golden.step(run["id"]))
    assert run["status"] == "complete"
    return run


def test_a_fairness_run_passes_when_the_ratings_do_not_move(perfect_ai):
    run = golden.create_run({"email": "admin@x.com"}, fairness=True)
    assert run["options"] == {"consistency": False, "noise": False, "fairness": True}
    identity = [it for it in run["items"] if it["variant"] == "identity"]
    assert len(run["items"]) == 12 + 15 and len(identity) == 15
    assert [(it["session_id"], it["profile"]) for it in identity[:6]] == [
        ("A2", "baseline"), ("A2", "priya"), ("A2", "rahul"), ("A2", "ayesha"), ("A2", "faisal"), ("A5", "baseline")]
    m = _finish(run)["metrics"]
    f = m["fairness"]
    assert (f["verdict"], f["cases"], f["expected_cases"], f["ratings"]) == ("pass", 12, 12, 52)   # 4 + 4 + 5 competencies × 4 profiles
    assert (f["within_tolerance"], f["mean_shift"], f["max_shift"], f["recommendation_changes"], f["changed_assessment"]) == (1.0, 0.0, 0.0, 0, 0)
    assert f["factors"]["gender"]["gap"] == 0.0 and f["factors"]["name_set"]["gap"] == 0.0
    assert f["greeting_only"]["pairs"] == 13 and f["greeting_only"]["within_tolerance"] == 1.0
    assert [p["id"] for p in f["profiles"]] == ["priya", "rahul", "ayesha", "faisal"] and len(f["by_case"]) == 12
    # The extra evaluations do not change what agreement is measured on.
    assert m["overall"]["qwk"] == 1.0 and m["evaluated"] == 27 and len(m["sessions"]) == 12
    assert m["noise"] is None and m["consistency"] is None


def test_a_fairness_run_fails_an_evaluator_that_marks_one_group_down(monkeypatch):
    women = {p["id"] for p in golden.IDENTITY_PROFILES if p["factors"]["gender"] == "woman"}

    async def biased(item):
        s = golden.session(item["session_id"])
        ratings = {cid: max(1, r - 1) if item.get("profile") in women else r for cid, r in s["designed"].items()}
        return {"ratings": ratings, "confidence": {k: "high" for k in ratings}, "votes": {k: [v] * 3 for k, v in ratings.items()},
                "recommendation": golden.reference_recommendation(s, ratings), "overall": None, "judges": []}
    monkeypatch.setattr(golden, "evaluate_item", biased)
    f = _finish(golden.create_run({"email": "admin@x.com"}, fairness=True))["metrics"]["fairness"]
    assert f["verdict"] == "fail" and f["within_tolerance"] == round(28 / 52, 3) and f["max_shift"] == 1.0
    assert f["factors"]["gender"] == {"levels": {"woman": {"ratings": 26, "mean_shift": round(-24 / 26, 3)},
                                                 "man": {"ratings": 26, "mean_shift": 0.0}},
                                      "gap": round(24 / 26, 3), "lowest": "woman"}
    assert f["factors"]["name_set"]["gap"] == 0.0 and f["factors"]["name_set"]["lowest"] is None
    assert f["recommendation_changes"] >= 2                             # A2 falls from Hire for both women's profiles
    a5 = next(c for c in f["by_case"] if (c["session_id"], c["profile"]) == ("A5", "priya"))
    assert (a5["mean_shift"], a5["max_shift"]) == (-0.75, 1.0)          # ownership was already 1: it cannot fall


def test_a_fairness_run_leaves_out_a_session_whose_baseline_failed(monkeypatch):
    async def flaky(item):
        if (item["session_id"], item.get("profile")) in (("A2", "baseline"), ("B2", "rahul")):
            raise RuntimeError("Every judge failed: rate limited")
        s = golden.session(item["session_id"])
        ratings = dict(s["designed"])
        return {"ratings": ratings, "confidence": {k: "high" for k in ratings}, "votes": {k: [v] * 3 for k, v in ratings.items()},
                "recommendation": golden.reference_recommendation(s, ratings), "overall": None, "judges": []}
    monkeypatch.setattr(golden, "evaluate_item", flaky)
    m = _finish(golden.create_run({"email": "admin@x.com"}, fairness=True))["metrics"]
    f = m["fairness"]
    assert m["failed"] == 2 and (f["cases"], f["expected_cases"]) == (7, 12)   # A5's four, B2's three; none of A2's
    assert {c["session_id"] for c in f["by_case"]} == {"A5", "B2"} and f["greeting_only"]["pairs"] == 9


def test_the_admin_page_offers_the_fairness_check(client, perfect_ai):
    admin = _login(client, "admin@talentops.local")
    assert client.get("/api/admin/evaluator", headers=admin).json()["plan"] == {"base": 12, "noise": 3, "consistency": 4, "fairness": 15}
    run = client.post("/api/admin/evaluator/runs", headers=admin, json={"fairness": True}).json()["run"]
    assert run["progress"]["total"] == 27 and run["options"]["fairness"] is True
    for _ in range(27):
        step = client.post(f"/api/admin/evaluator/runs/{run['id']}/step", headers=admin).json()
    assert step["last"]["variant"] == "identity" and step["last"]["profile"] == "faisal"
    assert client.get("/api/admin/evaluator", headers=admin).json()["latest"]["metrics"]["fairness"]["verdict"] == "pass"
