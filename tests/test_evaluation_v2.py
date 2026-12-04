"""Evaluation v2: verified judge evidence, scores and recommendations computed in code."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.agents import evaluator_v2, judges
from app.services import interview_kits as kits
from app.services import scoring
from app.services.database import db

COMPS = [
    {"id": "api", "name": "API design", "weight": 0.5, "must_have": True},
    {"id": "sql", "name": "SQL performance", "weight": 0.3, "must_have": True},
    {"id": "comm", "name": "Communication", "weight": 0.2, "must_have": False},
]


def _run(judge: str, ratings: dict, status: str = "ok") -> dict:
    """A judge result: {cid: rating or None}; two evidence pieces per rating unless stated."""
    out = {}
    for cid, value in ratings.items():
        rating, n = (value if isinstance(value, tuple) else (value, 2))
        out[cid] = {"rating": rating, "rationale": f"{judge} on {cid}",
                    "evidence": [] if rating is None else [{"id": f"T{k}:0-10", "turn": k, "quote": "q"} for k in range(1, n + 1)]}
    return {"judge": judge, "status": status, "ratings": out}


# ── combining judges ─────────────────────────────────────────────────────────

def test_confidence_reflects_agreement_and_evidence():
    runs = [_run("a", {"api": 3, "sql": 3, "comm": 2}), _run("b", {"api": 3, "sql": 4, "comm": None}),
            _run("c", {"api": 3, "sql": 2, "comm": None})]
    r = scoring.combine(["api", "sql", "comm"], runs)
    assert (r["api"]["rating"], r["api"]["confidence"], r["api"]["spread"]) == (3.0, "high", 0)
    assert (r["sql"]["rating"], r["sql"]["confidence"]) == (3.0, "low")         # 2 · 3 · 4: two points apart
    assert (r["comm"]["rating"], r["comm"]["confidence"], r["comm"]["rated_by"]) == (2.0, "low", 1)
    assert [v["rating"] for v in r["sql"]["votes"]] == [3, 4, 2]


def test_single_quote_never_gives_high_confidence_and_failed_judges_are_ignored():
    runs = [_run("a", {"api": (3, 1)}), _run("b", {"api": (3, 1)}), _run("c", {"api": (3, 1)})]
    assert scoring.combine(["api"], runs)["api"]["confidence"] == "medium"
    runs = [_run("a", {"api": 2}), _run("b", {"api": 3}), {"judge": "c", "status": "failed"}]
    r = scoring.combine(["api"], runs)["api"]
    assert (r["rating"], r["confidence"], r["judges"]) == (2.5, "medium", 2)
    assert scoring.combine(["api"], [_run("a", {"api": None})])["api"]["confidence"] == "none"


def test_overall_renormalises_weights_over_rated_competencies():
    results = {"api": {"rating": 4.0}, "sql": {"rating": None}, "comm": {"rating": 2.0}}
    o = scoring.overall(results, COMPS)
    assert o == {"rating": round((0.5 * 4 + 0.2 * 2) / 0.7, 2), "percent": scoring.to_percent(round((0.5 * 4 + 0.2 * 2) / 0.7, 2)),
                 "evidenced_weight": 0.7}
    unweighted = [{"id": "x"}, {"id": "y"}]
    assert scoring.overall({"x": {"rating": 2.0}, "y": {"rating": 4.0}}, unweighted)["rating"] == 3.0
    assert scoring.overall({"x": {"rating": None}, "y": {"rating": None}}, unweighted)["rating"] is None


# ── recommendation rules ─────────────────────────────────────────────────────

def _decide(api, sql, comm=3.0, conf="high"):
    results = {k: {"rating": v, "confidence": conf if v is not None else "none", "votes": [{"rating": v}]}
               for k, v in (("api", api), ("sql", sql), ("comm", comm))}
    return scoring.recommend(results, COMPS, scoring.overall(results, COMPS))


@pytest.mark.parametrize("api,sql,comm,conf,expected", [
    (4.0, 3.5, 3.0, "high", "Strong Hire"),
    (3.0, 3.0, 3.0, "high", "Hire"),
    (3.5, 2.5, 3.0, "high", "Hold"),       # a must-have below the bar
    (1.0, 3.0, 3.0, "medium", "Reject"),   # a must-have failed, judges agree
    (1.0, 3.0, 3.0, "low", "Hold"),        # …but if they disagree, a person should check
    (3.0, None, 3.0, "high", "Hold"),      # no evidence for a must-have
    (2.5, 2.5, 3.0, "high", "Hold"),       # must-haves below the bar, overall 2.6
    (2.0, 2.0, 1.0, "high", "Reject"),     # overall 1.8/4 is below 2.0
])
def test_recommendation_rules(api, sql, comm, conf, expected):
    decision = _decide(api, sql, comm, conf)
    assert decision["recommendation"] == expected and decision["reasons"]


def test_a_must_have_split_across_the_bar_is_flagged_for_review():
    runs = [_run("a", {"api": 3, "sql": 3, "comm": 3}), _run("b", {"api": 2, "sql": 3, "comm": 2}),
            _run("c", {"api": 3, "sql": 3, "comm": 3})]
    results = scoring.combine(["api", "sql", "comm"], runs)
    decision = scoring.recommend(results, COMPS, scoring.overall(results, COMPS))
    assert decision["recommendation"] == "Hire"                          # the median still decides…
    why = scoring.needs_human_review(results, COMPS, decision["recommendation"], runs)
    assert why == ["Judges split on whether must-have “API design” meets the bar (3 · 2 · 3)."]   # …but it's flagged
    agreed = scoring.combine(["api", "sql", "comm"], [_run(j, {"api": 3, "sql": 3, "comm": 2}) for j in "abc"])
    assert scoring.needs_human_review(agreed, COMPS, "Hire", runs) == []  # not a must-have split: comm isn't one
    apart = scoring.combine(["api"], [_run("a", {"api": 4}), _run("b", {"api": 2}), _run("c", {"api": 3})])
    assert scoring.needs_human_review(apart, COMPS[:1], "Hold", runs)[1:] == ["Judges are 2 points apart on “API design”."]


def test_low_overall_is_rejected_and_thin_evidence_holds():
    weak = [{"id": "a", "name": "A", "weight": 1}, {"id": "b", "name": "B", "weight": 1}]
    res = {"a": {"rating": 1.5, "confidence": "high", "votes": []}, "b": {"rating": 2.0, "confidence": "high", "votes": []}}
    assert scoring.recommend(res, weak, scoring.overall(res, weak))["recommendation"] == "Reject"
    res = {"a": {"rating": 4.0, "confidence": "high", "votes": []}, "b": {"rating": None, "confidence": "none", "votes": []}}
    out = scoring.recommend(res, weak, scoring.overall(res, weak))
    assert out["recommendation"] == "Hold" and "50%" in out["reasons"][0]


# ── verifying judge output ───────────────────────────────────────────────────

ANSWERS = {1: "I built the refund API in FastAPI with twelve endpoints and contract tests.",
           2: "I added a composite index and p95 went from 900 milliseconds to 120."}
JCOMPS = [{"id": "api", "name": "API design"}, {"id": "sql", "name": "SQL performance"}]


def test_verify_keeps_real_quotes_fixes_wrong_answer_ids_and_drops_inventions():
    raw = {"ratings": [
        {"competency_id": "api", "rating": 3, "rationale": "Built a real API.",
         "evidence": [{"answer": "A1", "quote": "built the refund API in FastAPI"},
                      {"answer": "A1", "quote": "I designed the whole platform alone"}]},
        {"competency": "SQL performance", "rating": "4",
         "evidence": [{"answer": "A1", "quote": "added a composite index and p95 went from 900 milliseconds"}]},
        {"competency_id": "api", "rating": 1, "evidence": []},                    # duplicate: ignored
        {"competency_id": "leadership", "rating": 4, "evidence": []},             # not in the kit
    ]}
    ratings, dropped = judges.verify(raw, JCOMPS, ANSWERS)
    assert ratings["api"]["rating"] == 3 and [e["turn"] for e in ratings["api"]["evidence"]] == [1]
    assert ratings["sql"]["evidence"][0]["turn"] == 2                             # judge cited A1, it's in A2
    assert ratings["sql"]["evidence"][0]["id"].startswith("T2:")
    assert dropped == 1


def test_rating_without_verifiable_evidence_becomes_insufficient():
    raw = {"ratings": [{"competency_id": "api", "rating": 4, "evidence": [{"answer": "A1", "quote": "I led a team of forty engineers"}]},
                       {"competency_id": "sql", "rating": 7, "evidence": [{"answer": "A2", "quote": "added a composite index"}]}]}
    ratings, _ = judges.verify(raw, JCOMPS, ANSWERS)
    assert ratings["api"] == {**ratings["api"], "rating": None, "unsupported": True}
    assert ratings["sql"]["rating"] is None                                       # out of range


def test_transcript_block_labels_answers_by_turn():
    block = judges.transcript_block([{"turn": 3, "question": "Q?", "answer": "Ans", "kind": "question", "competencies": ["API design"]},
                                     {"turn": 4, "question": "More?", "answer": "Yes", "kind": "follow_up", "competencies": ["API design"]}])
    assert "Q [rates: API design]: Q?\nA3: Ans" in block and "Q (follow-up): More?\nA4: Yes" in block


# ── the pipeline ─────────────────────────────────────────────────────────────

def _session() -> tuple[dict, dict]:
    kit = kits.general_copy("Backend Engineer")
    plan = kits.plan_questions(kit, 20)
    history = [
        {"question": plan[0]["text"], "answer": "I fixed a slow refund endpoint by adding an index.", "qid": plan[0]["qid"], "kit_q": 1, "kind": "question"},
        {"question": "What was your part?", "answer": "I profiled it myself and shipped the index.", "qid": plan[0]["qid"], "kit_q": 1, "kind": "follow_up"},
        {"question": plan[1]["text"], "answer": "On the payouts queue I chose idempotency keys.", "qid": plan[1]["qid"], "kit_q": 2, "kind": "question"},
    ]
    assessments = [{"turn": 1, "status": "ok", "evidence": [{"id": "T1:0-10", "competency_id": "problem_solving", "strength": 2, "quote": "I fixed a slow"}],
                    "claims": [{"id": "T1:0-10", "claim": "fixed an endpoint", "quote": "I fixed a slow"}], "flags": []},
                   {"turn": 2, "status": "ok", "evidence": [], "claims": [], "flags": ["team_only"]}]
    return {"plan": plan, "history": history, "assessments": assessments}, kit


def _rubric(kit: dict) -> dict:
    return {"role_title": "Backend Engineer",
            "competencies": [{"competency_id": c["id"], "name": c["name"], "weight": c["weight"],
                              "must_have": c["must_have"], "anchors": c["anchors"]} for c in kit["competencies"]]}


@pytest.fixture
def fake_judges(monkeypatch):
    def install(per_model: dict, summary_fails: bool = False):
        calls = []

        async def run_judge(model, *, role_title, competencies, answers):
            calls.append((model, [a["turn"] for a in answers]))
            spec = per_model.get(model, "failed")
            if spec == "failed":
                return {"judge": model, "model": model, "status": "failed", "ratings": {}, "error": "boom"}
            return {**_run(model, spec), "model": model, "dropped": 0, "latency_ms": 5}

        async def write_summary(model, **kwargs):
            if summary_fails:
                raise RuntimeError("rate limited")
            return {"summary": "Solid on problem solving.", "strengths": [{"text": "Fixed a real issue", "evidence_ids": ["T1:0-10"]}],
                    "concerns": []}
        monkeypatch.setattr(judges, "run_judge", run_judge)
        monkeypatch.setattr(judges, "write_summary", write_summary)
        return calls
    return install


def test_pipeline_builds_a_scorecard_with_v2_details_and_compatible_fields(fake_judges, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")
    session, kit = _session()
    all_good = {"role_expertise": 3, "problem_solving": 3, "ownership": 3, "communication": None, "learning": None}
    calls = fake_judges({"m1": all_good, "m2": all_good, "m3": {**all_good, "ownership": 4}})
    out = asyncio.run(evaluator_v2.evaluate(role_title="Backend Engineer", rubric=_rubric(kit), session=session, turns=[], kit=kit))

    assert [c[1] for c in calls] == [[1, 2, 3]] * 3                       # every judge saw every answer
    rec, v2 = out["final_recommendation"], out["scorecard"]["v2"]
    assert rec["evaluator_version"] == "v2" and rec["overall_rating"] == 3.0 and rec["overall_suitability_score"] == 67
    assert rec["hiring_recommendation"] == "Hire" and rec["reasons"]
    assert out["behavioral_metrics"] == {}                                # delivery metrics are gone
    by_id = {c["competency_id"]: c for c in out["detailed_competencies"]}
    assert by_id["problem_solving"]["confidence"] == "high" and by_id["problem_solving"]["level_description"]
    assert by_id["communication"]["rating"] is None and by_id["communication"]["areas_for_improvement"]
    assert by_id["ownership"]["votes"] == [{"judge": "m1", "rating": 3}, {"judge": "m2", "rating": 3}, {"judge": "m3", "rating": 4}]
    assert [n["competency_id"] for n in v2["next_round"]] == ["communication", "learning"]
    assert v2["next_round"][0]["questions"]                               # questions from the kit
    assert [j["status"] for j in v2["judges"]] == ["ok"] * 3 and v2["kit"]["hash"] == kit["hash"]
    notes = out["full_transcript_evaluations"]
    assert notes[0]["evaluator_notes"] == "Evidence: Problem solving (solid)."
    assert "described the team's work" in notes[1]["evaluator_notes"]
    assert v2["claims"][0]["claim"] == "fixed an endpoint" and len(v2["inputs_fingerprint"]) == 64


def test_pipeline_survives_a_failed_judge_and_summary_but_not_all_judges(fake_judges, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")
    session, kit = _session()
    ok = {"role_expertise": 3, "problem_solving": 3}
    fake_judges({"m1": ok, "m2": ok, "m3": "failed"}, summary_fails=True)
    out = asyncio.run(evaluator_v2.evaluate(role_title="x", rubric=_rubric(kit), session=session, turns=[], kit=kit))
    assert out["scorecard"]["needs_human_review"] is True
    assert any("couldn't run" in r for r in out["scorecard"]["v2"]["review_reasons"])
    assert out["final_recommendation"]["executive_summary"].startswith("The candidate is rated")
    fake_judges({"m1": "failed", "m2": "failed", "m3": "failed"})
    with pytest.raises(RuntimeError, match="Every judge failed"):
        asyncio.run(evaluator_v2.evaluate(role_title="x", rubric=_rubric(kit), session=session, turns=[], kit=kit))


def test_older_transcripts_without_a_session_are_paired_up():
    answers = evaluator_v2.answers_from(None, [{"speaker": "interviewer", "text": "Q1?"}, {"speaker": "candidate", "text": "A one"},
                                               {"speaker": "candidate", "text": "A two"}, {"speaker": "interviewer", "text": "Q2?"},
                                               {"speaker": "candidate", "text": "A three"}], None)
    assert [(a["turn"], a["question"], a["answer"]) for a in answers] == [(1, "Q1?", "A one"), (2, "Q1?", "A two"), (3, "Q2?", "A three")]


def test_empty_rubric_falls_back_to_default_competencies_with_generic_anchors():
    comps = evaluator_v2.competencies_from({"competencies": [{"competency_id": "technical_depth", "keywords": ["design"]}]})
    assert comps[0]["anchors"] == scoring.GENERIC_ANCHORS and comps[0]["name"] == "Technical depth"


# ── stored scorecard ─────────────────────────────────────────────────────────

def test_evaluator_agent_stores_one_scorecard_per_interview(fake_judges, monkeypatch):
    from app.agents.evaluator_agent import EvaluatorAgent
    from app.config import settings
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")
    monkeypatch.setattr("app.agents.evaluator_agent._get_embedder", lambda: (_ for _ in ()).throw(RuntimeError("no embedder")))
    session, kit = _session()
    db._in_memory["interview_rooms"] = [{"room_id": "r1", "interview_id": "iv-1", "candidate_id": "c1",
                                         "metadata": {"session": session, "kit": kit, "role_title": "Backend Engineer"}}]
    good = {"role_expertise": 3, "problem_solving": 4, "ownership": 3}
    fake_judges({"m1": good, "m2": good, "m3": good})
    agent = EvaluatorAgent()
    first = asyncio.run(agent.evaluate_transcript("iv-1", "c1", rubric=_rubric(kit), transcript_turns=[{"speaker": "candidate", "text": "x"}]))
    asyncio.run(agent.evaluate_transcript("iv-1", "c1", rubric=_rubric(kit)))
    rows = db._in_memory["scorecards"]
    assert len(rows) == 1 and rows[0]["interview_id"] == "iv-1" and rows[0]["candidate_id"] == "c1"
    assert rows[0]["final_recommendation"]["evaluator_version"] == "v2"
    assert json.dumps(first, default=str)                                  # the payload is serialisable as stored


# ── stitched quotes and overlapping evidence ─────────────────────────────────

LONG = ("At Zentra Pay I owned the refund service in FastAPI, about twelve endpoints with Pydantic validation and contract "
        "tests. Under load it timed out, so I profiled it and added a composite index. p95 went from 900 milliseconds to 120.")


def test_stitched_quotes_are_split_into_real_phrases():
    from app.services import evidence
    spans = evidence.locate_pieces("owned the refund service in FastAPI… p95 went from 900 milliseconds to 120", LONG)
    assert [LONG[s:e] for s, e in spans] == ["owned the refund service in FastAPI", "p95 went from 900 milliseconds to 120"]
    half_made_up = evidence.locate_pieces("owned the refund service in FastAPI ... and I mentored twelve junior engineers", LONG)
    assert [LONG[s:e] for s, e in half_made_up] == ["owned the refund service in FastAPI"]


def test_judge_citing_a_stitched_quote_keeps_each_real_phrase():
    raw = {"ratings": [{"competency_id": "api", "rating": 3, "rationale": "r",
                        "evidence": [{"answer": "A1", "quote": "owned the refund service in FastAPI... p95 went from 900 milliseconds to 120"}]}]}
    ratings, dropped = judges.verify(raw, JCOMPS, {1: LONG})
    assert dropped == 0 and ratings["api"]["rating"] == 3
    assert [e["quote"] for e in ratings["api"]["evidence"]] == ["owned the refund service in FastAPI", "p95 went from 900 milliseconds to 120"]
    assert all("start" in e and "end" in e for e in ratings["api"]["evidence"])


def test_overlapping_evidence_keeps_the_specific_quote():
    from app.services import evidence
    whole = {"id": "T1:0-200", "turn": 1, "start": 0, "end": 200, "quote": "whole answer"}
    part = {"id": "T1:20-60", "turn": 1, "start": 20, "end": 60, "quote": "a part"}
    other = {"id": "T2:0-50", "turn": 2, "start": 0, "end": 50, "quote": "another answer"}
    assert [e["id"] for e in evidence.distinct([whole, part, other])] == ["T1:20-60", "T2:0-50"]
    runs = [{"judge": "a", "status": "ok", "ratings": {"api": {"rating": 3, "evidence": [whole, part]}}},
            {"judge": "b", "status": "ok", "ratings": {"api": {"rating": 3, "evidence": [whole, other]}}}]
    assert [e["id"] for e in scoring.combine(["api"], runs)["api"]["evidence"]] == ["T1:20-60", "T2:0-50"]
