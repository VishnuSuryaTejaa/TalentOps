"""Adverse impact maths: Fisher's exact test, the four-fifths rule on the EEOC's own worked examples,
small groups (k-anonymity), and the made-up sample the Fairness page can show."""
from __future__ import annotations

from app.services import adverse_impact as ai


def g(key: str, entered: int, passed: int, **extra):
    return {"key": key, "label": key.replace("_", " ").title(), "entered": entered, "passed": passed, **extra}


def unsaid(entered: int, passed: int):
    return {"key": ai.UNDISCLOSED, "label": "Not disclosed", "entered": entered, "passed": passed, "compare": False}


def row(table: dict, key: str) -> dict:
    return next(r for r in table["rows"] if r["key"] == key)


# ── Fisher's exact test ──────────────────────────────────────────────────────

def test_fisher_exact_matches_published_values():
    assert round(ai.fisher_exact(8, 2, 1, 5), 6) == 0.034965          # the example in SciPy's documentation
    assert round(ai.fisher_exact(3, 1, 1, 3), 6) == 0.485714          # Fisher's lady tasting tea
    assert ai.fisher_exact(5, 5, 5, 5) == 1.0
    assert ai.fisher_exact(0, 0, 3, 4) == 1.0                         # an empty group: nothing to test


# ── the four-fifths rule, on the EEOC's examples ─────────────────────────────

def test_eeoc_question_12_the_four_steps():
    # 48 of 80 white applicants hired (60%), 12 of 40 black applicants (30%): 30/60 = 50%.
    table = ai.stage_table([g("white", 80, 48), g("black", 40, 12)])
    assert table["reference"] == "white" and table["status"] == "flag"
    black = row(table, "black")
    assert (black["rate"], black["ratio"], black["significant"], black["flips"], black["verdict"]) == (0.3, 0.5, True, False, "flag")
    assert "below four-fifths" in black["text"] and "Review this stage" in black["text"]
    assert row(table, "white")["verdict"] == "reference" and row(table, "white")["ratio"] is None


def test_eeoc_question_21_one_more_person_changes_the_result():
    # 16 of 80 (20%) against 3 of 20 (15%) is 75%. One more hire from the second group instead of the
    # first makes it 4 of 20 (20%) against 15 of 80 (18.75%): no gap at all, so it is too small to conclude.
    black = row(ai.stage_table([g("white", 80, 16), g("black", 20, 3)]), "black")
    assert (black["ratio"], black["flips"], black["significant"]) == (0.75, True, False)
    assert (black["verdict"], black["reason"]) == ("review", "small_numbers")
    assert "one different decision would remove the gap" in black["text"]


def test_eeoc_question_20_too_few_selections():
    women = row(ai.stage_table([g("men", 20, 3), g("women", 10, 1)]), "women")       # 15% against 10%
    assert (women["ratio"], women["verdict"], women["reason"]) == (0.667, "review", "small_numbers")


def test_exactly_four_fifths_is_not_below():
    # EEOC Q&A 11's rates, with 100 people in each group: 60%, 45% (75%), 48% (80%), 51% (85%).
    table = ai.stage_table([g("white", 100, 60), g("american_indian", 100, 45), g("hispanic", 100, 48), g("black", 100, 51)])
    assert row(table, "hispanic")["ratio"] == 0.8 and row(table, "hispanic")["verdict"] == "ok"
    assert row(table, "black")["verdict"] == "ok"
    assert row(table, "american_indian")["ratio"] == 0.75 and row(table, "american_indian")["verdict"] == "flag"


def test_not_significant_below_four_fifths_is_a_review_not_a_flag():
    women = row(ai.stage_table([g("men", 127, 59), g("women", 79, 27)]), "women")
    assert (women["ratio"], women["flips"], women["significant"]) == (0.736, False, False)
    assert women["verdict"] == "review" and "not statistically significant (p = 0.110)" in women["text"]


def test_large_numbers_above_four_fifths_are_marked_for_review():
    b = row(ai.stage_table([g("a", 1000, 500), g("b", 1000, 450)]), "b")              # EEOC Q&A 22
    assert (b["ratio"], b["significant"], b["verdict"], b["reason"]) == (0.9, True, "review", "large_numbers")


def test_a_handful_of_people_is_not_the_comparison_group():
    # Five people at 60% would otherwise be the yardstick and hide the gap between the two large groups.
    table = ai.stage_table([g("women", 84, 31), g("men", 128, 65), g("non_binary", 5, 3)])
    assert table["reference"] == "men"
    assert row(table, "women")["ratio"] == 0.727 and row(table, "non_binary")["verdict"] == "ok"
    # With no large group at all, the highest rate among the shown groups is used.
    assert ai.stage_table([g("a", 12, 6), g("b", 9, 6)])["reference"] == "b"


def test_a_group_higher_than_the_comparison_group_is_fine():
    assert row(ai.stage_table([g("a", 40, 20), g("b", 10, 8)]), "b")["verdict"] == "ok"


# ── small groups ─────────────────────────────────────────────────────────────

def test_small_groups_are_counted_with_people_who_did_not_say():
    table = ai.stage_table([g("women", 50, 25), g("men", 40, 18), g("non_binary", 3, 1), unsaid(9, 4)])
    assert [r["key"] for r in table["rows"]] == ["women", "men", ai.COMBINED]
    other = row(table, ai.COMBINED)
    assert (other["label"], other["entered"], other["passed"], other["verdict"]) == (
        "Not disclosed, or in a group of fewer than 5", 12, 5, "not_compared")
    assert table["hidden_small_groups"] is True and table["status"] == "ok"            # the main comparison survives
    assert "Non Binary" not in str(table)                                              # a small group is never named


def test_a_single_small_group_is_not_shown_at_all():
    table = ai.stage_table([g("women", 50, 25), g("men", 40, 18), g("non_binary", 3, 1)])
    assert [r["key"] for r in table["rows"]] == ["women", "men"] and table["hidden_small_groups"] is True
    assert (table["entered"], table["passed"]) == (93, 44)                             # the stage's totals still count everyone


def test_too_few_people_to_compare():
    table = ai.stage_table([g("women", 4, 2), g("men", 3, 1)])
    assert table["status"] == "insufficient" and table["reference"] is None
    assert table["rows"] == [] and (table["entered"], table["passed"]) == (7, 3)        # the totals, no rows
    assert "at least two groups of 5" in table["message"]
    assert ai.stage_table([g("women", 3, 1), unsaid(1, 0)])["rows"] == []
    assert ai.stage_table([g("women", 20, 0), g("men", 20, 0)])["message"] == "Nobody has passed this stage yet."


def test_one_group_alone_is_never_shown_beside_the_totals():
    # Everyone who reached the stage is in one group: its row would give away each person's answer.
    everyone = ai.stage_table([g("women", 20, 9)])
    assert everyone["rows"] == [] and everyone["status"] == "insufficient" and (everyone["entered"], everyone["passed"]) == (20, 9)
    # The same with a second group too small to show, and with people who did not say.
    assert ai.stage_table([g("women", 20, 9), g("men", 3, 1)])["rows"] == []
    assert ai.stage_table([g("women", 20, 9), unsaid(9, 4)])["rows"] == []


def test_k_is_a_parameter():
    groups = [g("women", 8, 4), g("men", 9, 5)]
    assert [r["key"] for r in ai.stage_table(groups)["rows"]] == ["women", "men"]
    assert ai.stage_table(groups, k=10)["rows"] == [] and ai.stage_table(groups, k=10)["status"] == "insufficient"


# ── people → tables ──────────────────────────────────────────────────────────

def test_analyse_leaves_out_people_a_stage_has_not_decided():
    def person(gender, screening, interview=None, mode=None):
        return {"groups": {"gender": gender, "answer_mode": mode}, "stages": {"screening": screening, "interview": interview}}
    people = ([person("woman", True, True, "spoke")] * 6 + [person("woman", False)] * 4 + [person("woman", None)] * 3
              + [person("man", True, False, "typed")] * 5 + [person("man", False)] * 5 + [person(None, True)] * 2)
    out = ai.analyse(people)
    screening = out["stages"][0]
    assert (screening["id"], screening["entered"], screening["passed"]) == ("screening", 22, 13)   # 3 undecided left out
    gender = next(d for d in out["dimensions"] if d["id"] == "gender")
    table = gender["stages"][0]
    assert [(r["key"], r["entered"], r["passed"]) for r in table["rows"]] == [("woman", 10, 6), ("man", 10, 5)]
    assert table["hidden_small_groups"] is False                                      # two people who did not say: no named group hidden
    mode = next(d for d in out["dimensions"] if d["id"] == "answer_mode")
    assert [t["stage"] for t in mode["stages"]] == ["interview", "decision"]          # known only once interviewed
    assert [(r["key"], r["entered"]) for r in mode["stages"][0]["rows"]] == [("spoke", 6), ("typed", 5)]


def test_sample_is_deterministic_and_shows_each_reading():
    people = ai.sample_people()
    assert people == ai.sample_people() and len(people) == 240
    out = ai.analyse(people)
    assert [(s["id"], s["entered"], s["passed"]) for s in out["stages"]] == [
        ("screening", 222, 94), ("interview", 89, 55), ("decision", 85, 44), ("overall", 198, 21)]
    by_id = {d["id"]: {t["stage"]: t for t in d["stages"]} for d in out["dimensions"]}
    typed = row(by_id["answer_mode"]["interview"], "typed")
    assert (typed["entered"], typed["passed"], typed["ratio"], typed["p_value"], typed["verdict"]) == (10, 2, 0.298, 0.0059, "flag")
    women = row(by_id["gender"]["screening"], "woman")
    assert (women["entered"], women["passed"], women["ratio"], women["verdict"]) == (79, 27, 0.736, "review")
    older = row(by_id["age_band"]["overall"], "45_plus")
    assert (older["entered"], older["passed"], older["flips"], older["verdict"]) == (17, 1, True, "review")
    assert row(by_id["gender"]["screening"], ai.COMBINED)["entered"] == 16            # non-binary applicants are in here, unnamed
    assert [d["status"] for d in out["dimensions"]] == ["review", "review", "flag", "ok"]
    assert [(f["verdict"], f["dimension"], f["stage"]) for f in out["findings"]] == [
        ("flag", "answer_mode", "interview"), ("review", "gender", "screening"),
        ("review", "age_band", "overall"), ("review", "answer_mode", "decision")]
    assert out["findings"][0]["text"].startswith("Typed their answers: 20% passed, against 67% in the comparison group (Spoke their answers).")
