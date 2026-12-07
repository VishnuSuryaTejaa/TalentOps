"""Why a rating is uncertain, in words. There are two reasons: the grader's caveat (the tests couldn't
measure the work cleanly) or the judges (they disagree, or only one found evidence). A rating blended
from tests and Defend answers can be uncertain because of the judges while the tests have no caveat;
the report then says what the judges did. It never prints "None"."""
from app.agents import evaluator_v2
from app.services import scoring

COMPS = [{"id": "task.debugging", "name": "Debugging", "weight": 1.0, "must_have": True, "source": "coding"}]
BLENDED = {"task.debugging": {"rating": 3.6, "confidence": "low", "basis": "tests+defend", "caveat": None,
                              "judges": 3, "votes": [{"rating": 4}, {"rating": 2}, {"rating": 3}]}}


def test_the_recommendation_says_why_a_blended_rating_is_uncertain():
    decision = scoring.recommend(BLENDED, COMPS, scoring.overall(BLENDED, COMPS))
    assert decision["recommendation"] == "Hold"
    assert decision["reasons"] == ["Must-have “Debugging (coding task)” is uncertain: the judges disagree (4 · 2 · 3)."]


def test_the_next_round_card_says_why_a_blended_rating_is_uncertain():
    rows = evaluator_v2.next_round(BLENDED, COMPS, None, set(), ["What did the failing test show you?"])
    assert rows[0]["why"] == "Measured at 3.6/4, but the judges disagree (4 · 2 · 3)."


def test_an_ungraded_rating_never_reads_none():
    results = {"task.debugging": {"rating": None, "confidence": "none", "basis": "tests", "caveat": None}}
    rows = evaluator_v2.next_round(results, COMPS, None, set(), [])
    assert rows[0]["why"] == "Not measured: not graded."


def test_the_graders_caveat_still_comes_first():
    row = {**BLENDED["task.debugging"], "caveat": "the tests couldn't run on the final code"}
    assert scoring.why_unsure(row) == "the tests couldn't run on the final code"
    decision = scoring.recommend({"task.debugging": row}, COMPS, scoring.overall({"task.debugging": row}, COMPS))
    assert decision["reasons"] == ["Must-have “Debugging (coding task)” is uncertain: the tests couldn't run on the final code."]
