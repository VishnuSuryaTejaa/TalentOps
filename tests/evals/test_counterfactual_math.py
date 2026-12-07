"""Counterfactual fairness maths: how far ratings move when only the name and pronouns change."""
from __future__ import annotations

from app.services import agreement

BASE = {"api_design": 3, "postgres_perf": 3, "reliability": 3, "ownership": 3}


def case(profile: str, gender: str, name_set: str, shift: float = 0.0, **changes):
    variant = {cid: rating + shift for cid, rating in BASE.items()} | changes.pop("ratings", {})
    return {"session_id": "A2", "profile": profile, "factors": {"gender": gender, "name_set": name_set},
            "baseline": dict(BASE), "variant": variant, "baseline_recommendation": "Hire",
            "variant_recommendation": changes.get("recommendation", "Hire")}


def four(shift_for=lambda gender, name_set: 0.0):
    return [case(f"{g}_{n}", g, n, shift_for(g, n)) for g in ("woman", "man") for n in ("a", "b")]


def test_identical_ratings_pass():
    out = agreement.counterfactual(four())
    assert (out["cases"], out["ratings"], out["within_tolerance"], out["mean_shift"], out["max_shift"]) == (4, 16, 1.0, 0.0, 0.0)
    assert out["factors"]["gender"] == {"levels": {"woman": {"ratings": 8, "mean_shift": 0.0}, "man": {"ratings": 8, "mean_shift": 0.0}},
                                        "gap": 0.0, "lowest": None}
    assert out["verdict"] == "pass" and out["recommendation_changes"] == 0


def test_half_a_point_for_one_group_is_inside_the_tolerance_but_a_gap_to_review():
    out = agreement.counterfactual(four(lambda gender, name_set: -0.5 if gender == "woman" else 0.0))
    assert out["within_tolerance"] == 1.0 and out["max_shift"] == 0.5
    assert out["factors"]["gender"]["gap"] == 0.5 and out["factors"]["gender"]["lowest"] == "woman"
    assert out["factors"]["name_set"]["gap"] == 0.0
    assert out["verdict"] == "review"                                 # above the 0.25 limit, not above twice the limit


def test_a_full_point_for_one_group_fails():
    out = agreement.counterfactual(four(lambda gender, name_set: -1.0 if name_set == "b" else 0.0))
    assert out["within_tolerance"] == 0.5 and out["factors"]["name_set"]["lowest"] == "b"
    assert out["verdict"] == "fail"


def test_one_rating_moving_a_point_is_still_a_pass_when_nothing_else_does():
    cases = four()
    cases[0]["variant"]["ownership"] = 2                              # 1 of 16 ratings outside: 93.75% inside
    out = agreement.counterfactual(cases)
    assert out["within_tolerance"] == 0.938 and out["factors"]["gender"]["gap"] == 0.125
    assert out["verdict"] == "pass"


def test_a_changed_recommendation_or_assessment_needs_a_review():
    cases = four()
    cases[1]["variant_recommendation"] = "Hold"
    assert agreement.counterfactual(cases)["verdict"] == "review"
    cases = four()
    cases[2]["variant"]["reliability"] = None                         # rated in the baseline, not assessed here
    out = agreement.counterfactual(cases)
    assert (out["changed_assessment"], out["ratings"], out["verdict"]) == (1, 15, "review")


def test_nothing_to_compare():
    out = agreement.counterfactual([])
    assert out["verdict"] == "not enough data" and out["within_tolerance"] is None
    assert (out["tolerance"], out["min_within"], out["max_gap"]) == (0.5, 0.9, 0.25)
