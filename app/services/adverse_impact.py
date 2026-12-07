"""Adverse impact on hiring stages: the four-fifths rule and the checks that go with it.

No app imports: plain numbers in, plain dicts out. app/services/fairness.py feeds it with real
applications; `sample_people()` feeds it with made-up ones so the page can be shown and tested.

For one stage of hiring (say "shortlisted after screening") and one way of grouping people (say
gender), `stage_table` gives each group's selection rate, its impact ratio against the group with
the highest rate, and a reading of it:

  reference     the group with the highest selection rate among the large groups (see _reference);
                the others are compared with it
  ok            the impact ratio is four-fifths (0.80) or more
  review        either below four-fifths but too few people to conclude (the gap is not statistically
                significant, or one different decision would remove it), or above four-fifths but
                statistically significant because the numbers are large
  flag          below four-fifths, statistically significant, and not down to one decision
  not_compared  shown for completeness, never compared (people who chose not to say; small groups
                shown together)

Sources: 29 CFR 1607.4(D) (the four-fifths rule and its small-numbers caveat); EEOC Uniform
Guidelines Q&A 12 (the four steps), 20 and 21 (small numbers, "one more person"), 22 (large numbers).
The four-fifths rule is a rule of thumb for where to look, not a legal finding.

Privacy (k-anonymity): a group with fewer than `k` people at a stage is never shown on its own and
never named. Its people are counted in one row together with the people who chose not to say
("Not disclosed, or in a group of fewer than 5"); if that row is itself under `k` it is not shown.
What can be worked out by subtraction is then only the size of that mixed remainder, never the size
or the pass rate of a named group. Groups of `k` or more are always kept, so the main comparison
survives a tiny third group. A stage with fewer than two groups of `k` or more shows its totals only:
there is nothing to compare, and one group's count beside the total would say how everyone else
answered (if all 20 applicants are in one group, the row "20" tells you each person's answer).
"""
from __future__ import annotations

import math
import random
from fractions import Fraction
from typing import Any

FOUR_FIFTHS = Fraction(4, 5)
ALPHA = 0.05                      # a gap is "statistically significant" when Fisher's p is below this
MIN_REFERENCE = 30                # the comparison group needs this many people (and 2% of the stage) when any group has
UNDISCLOSED = "undisclosed"
COMBINED = "combined"
SEVERITY = {"flag": 3, "review": 2, "ok": 1, "insufficient": 0}

STAGES: list[dict[str, str]] = [
    {"id": "screening", "label": "Shortlisted after screening",
     "counts": "Applications with a screening outcome: shortlisted or beyond, or rejected before an interview."},
    {"id": "interview", "label": "Recommended by the AI interview",
     "counts": "Evaluated interviews. Passed means the AI recommended Hire or Strong Hire."},
    {"id": "decision", "label": "Advanced by the hiring manager",
     "counts": "Interviews with a decision. Passed means Advance or Hire; On hold is left out."},
    {"id": "overall", "label": "Hired (the whole process)",
     "counts": "Applications with a final outcome: offer or hired against rejected."},
]

DIMENSIONS: list[dict[str, Any]] = [
    {"id": "gender", "label": "Gender", "source": "self_id", "stages": ["screening", "interview", "decision", "overall"],
     "values": [("woman", "Women"), ("man", "Men"), ("non_binary", "Non-binary"), ("self_described", "Self-described")]},
    {"id": "age_band", "label": "Age", "source": "self_id", "stages": ["screening", "interview", "decision", "overall"],
     "values": [("under_25", "Under 25"), ("25_34", "25 to 34"), ("35_44", "35 to 44"), ("45_plus", "45 and over")]},
    {"id": "answer_mode", "label": "How they answered", "source": "interview", "stages": ["interview", "decision"],
     "values": [("spoke", "Spoke their answers"), ("typed", "Typed their answers")]},
    {"id": "adjustments", "label": "Interview adjustments", "source": "interview", "stages": ["interview", "decision"],
     "values": [("none", "No adjustments"), ("used", "Used adjustments")]},
]


# ── the statistics ───────────────────────────────────────────────────────────

def fisher_exact(a: int, b: int, c: int, d: int) -> float:
    """Two-sided Fisher's exact test for the table [[a, b], [c, d]] (passed, did not pass; two groups):
    the chance, if both groups really had the same pass rate, of a split at least as lopsided as this."""
    n1, n2, passed, n = a + b, c + d, a + c, a + b + c + d
    if n1 == 0 or n2 == 0:
        return 1.0
    total = math.comb(n, passed)

    def prob(x: int) -> float:
        return math.comb(n1, x) * math.comb(n2, passed - x) / total

    observed = prob(a)
    return min(1.0, sum(p for p in (prob(x) for x in range(max(0, passed - n2), min(n1, passed) + 1))
                        if p <= observed * (1 + 1e-9)))


def _rate(passed: int, entered: int) -> float | None:
    return round(passed / entered, 3) if entered else None


def _pct(value: float | Fraction | None) -> str:
    return "—" if value is None else f"{round(float(value) * 100)}%"


def _fold_small(groups: list[dict[str, Any]], k: int) -> tuple[list[dict[str, Any]], dict[str, Any] | None, bool]:
    """k-anonymity. Returns (groups shown on their own, the row for everyone else or None, any group hidden?)."""
    live = [g for g in groups if g["entered"] > 0]
    shown = [g for g in live if g.get("compare", True) and g["entered"] >= k]
    rest = [g for g in live if not (g.get("compare", True) and g["entered"] >= k)]
    small = [g for g in rest if g.get("compare", True)]            # named groups under k
    if not rest:
        return shown, None, False
    entered, passed = sum(g["entered"] for g in rest), sum(g["passed"] for g in rest)
    if entered < k:
        return shown, None, bool(small)                            # too few even together: no row at all
    unsaid = next((g for g in rest if not g.get("compare", True)), None)
    if not small:
        return shown, dict(unsaid), False
    label = f"{unsaid['label']}, or in a group of fewer than {k}" if unsaid else f"Groups of fewer than {k}, together"
    return shown, {"key": COMBINED, "label": label, "compare": False, "entered": entered, "passed": passed}, True


def stage_table(groups: list[dict[str, Any]], k: int = 5) -> dict[str, Any]:
    """One stage, one grouping. groups: [{"key", "label", "entered", "passed", "compare" (default True)}]."""
    shown, combined, hidden = _fold_small(groups, k)
    entered, passed = sum(g["entered"] for g in groups), sum(g["passed"] for g in groups)
    out: dict[str, Any] = {"entered": entered, "passed": passed, "rate": _rate(passed, entered), "rows": [],
                           "reference": None, "status": "insufficient", "hidden_small_groups": hidden, "message": ""}
    comparable = [g for g in shown if g.get("compare", True)]
    if len(comparable) < 2:                                            # nothing to compare: the totals only
        out["message"] = f"Needs at least two groups of {k} or more people who reached this stage."
        return out
    ref: dict[str, Any] | None = _reference(comparable, entered)
    if ref["passed"] == 0:
        ref = None
        out["message"] = "Nobody has passed this stage yet."

    for g in shown + ([combined] if combined else []):
        row: dict[str, Any] = {"key": g["key"], "label": g["label"], "entered": g["entered"], "passed": g["passed"],
                               "rate": _rate(g["passed"], g["entered"]), "ratio": None, "p_value": None,
                               "significant": None, "flips": None, "verdict": "not_compared", "reason": None, "text": ""}
        if ref is not None and g.get("compare", True):
            if g is ref:
                row["verdict"] = "reference"
            else:
                row.update(_compare(g, ref))
        out["rows"].append(row)

    if ref is not None:
        out["reference"] = ref["key"]
        verdicts = [r["verdict"] for r in out["rows"] if r["verdict"] in SEVERITY]
        out["status"] = max(verdicts, key=SEVERITY.get) if verdicts else "ok"
    return out


def _reference(comparable: list[dict[str, Any]], total: int) -> dict[str, Any]:
    """The group the others are compared with: the highest selection rate (29 CFR 1607.4(D)) among groups
    of MIN_REFERENCE or more people that are at least 2% of the stage (EEOC Q&A 16). A handful of people
    cannot be the yardstick: their rate moves too much with each decision, and it would hide a gap
    between the large groups. With no group that large, the highest rate among all shown groups."""
    def highest(pool: list[dict[str, Any]]) -> dict[str, Any]:
        return max(pool, key=lambda g: (Fraction(g["passed"], g["entered"]), g["entered"]))
    solid = [g for g in comparable if g["entered"] >= MIN_REFERENCE and g["entered"] * 50 >= total]
    return highest(solid or comparable)


def _compare(g: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    rate, ref_rate = Fraction(g["passed"], g["entered"]), Fraction(ref["passed"], ref["entered"])
    ratio = rate / ref_rate
    below = ratio < FOUR_FIFTHS
    p = fisher_exact(g["passed"], g["entered"] - g["passed"], ref["passed"], ref["entered"] - ref["passed"])
    significant = p < ALPHA
    # EEOC Q&A 21: would the gap survive one more person from this group passing instead of one from the reference group?
    flips = False
    if below and g["passed"] < g["entered"]:
        swapped_ref = Fraction(ref["passed"] - 1, ref["entered"])
        flips = swapped_ref == 0 or Fraction(g["passed"] + 1, g["entered"]) / swapped_ref >= FOUR_FIFTHS
    head = (f"{g['label']}: {_pct(rate)} passed, against {_pct(ref_rate)} in the comparison group ({ref['label']}). "
            f"The impact ratio is {float(ratio):.2f}")
    p_text = "p < 0.001" if p < 0.001 else f"p = {p:.3f}"
    if below and significant and not flips:
        verdict, reason = "flag", None
        text = (f"{head}, below four-fifths (0.80); the gap is statistically significant ({p_text}) and would "
                f"remain if one decision changed. Review this stage.")
    elif below:
        verdict, reason = "review", "small_numbers"
        why = ("one different decision would remove the gap" if flips
               else f"the gap is not statistically significant ({p_text})")
        text = f"{head}, below four-fifths (0.80), but the numbers are too small to conclude: {why}. Keep collecting data."
    elif significant and ratio < 1:
        verdict, reason = "review", "large_numbers"
        text = (f"{head}, above four-fifths, but with this many people the gap is statistically significant "
                f"({p_text}). Check whether it matters in practice.")
    else:
        verdict, reason, text = "ok", None, ""
    return {"ratio": round(float(ratio), 3), "p_value": round(p, 4), "significant": significant, "flips": flips,
            "verdict": verdict, "reason": reason, "text": text}


# ── people → tables ──────────────────────────────────────────────────────────

def analyse(people: list[dict[str, Any]], k: int = 5) -> dict[str, Any]:
    """people: [{"groups": {dimension_id: value_key}, "stages": {stage_id: True | False | None}}].
    A stage is True (passed), False (did not pass) or None (not reached or not decided: left out)."""
    stage_label = {s["id"]: s["label"] for s in STAGES}
    totals = []
    for s in STAGES:
        outcomes = [p["stages"].get(s["id"]) for p in people]
        entered, passed = sum(1 for o in outcomes if o is not None), sum(1 for o in outcomes if o)
        totals.append({**s, "entered": entered, "passed": passed, "rate": _rate(passed, entered)})

    dimensions, findings = [], []
    for dim in DIMENSIONS:
        fallback = "Not disclosed" if dim["source"] == "self_id" else "Not recorded"
        known = {key for key, _ in dim["values"]}
        tables = []
        for sid in dim["stages"]:
            counts: dict[str, list[int]] = {}
            for p in people:
                outcome = p["stages"].get(sid)
                if outcome is None:
                    continue
                value = p["groups"].get(dim["id"])
                cell = counts.setdefault(value if value in known else UNDISCLOSED, [0, 0])
                cell[0] += 1
                cell[1] += bool(outcome)
            groups = [{"key": key, "label": label, "entered": counts[key][0], "passed": counts[key][1]}
                      for key, label in dim["values"] if key in counts]
            if UNDISCLOSED in counts:
                groups.append({"key": UNDISCLOSED, "label": fallback, "compare": False,
                               "entered": counts[UNDISCLOSED][0], "passed": counts[UNDISCLOSED][1]})
            table = {"stage": sid, "stage_label": stage_label[sid], **stage_table(groups, k)}
            tables.append(table)
            findings += [{"dimension": dim["id"], "dimension_label": dim["label"], "stage": sid,
                          "stage_label": stage_label[sid], "group": r["label"], "verdict": r["verdict"],
                          "reason": r["reason"], "text": r["text"]}
                         for r in table["rows"] if r["verdict"] in ("flag", "review")]
        dimensions.append({"id": dim["id"], "label": dim["label"], "source": dim["source"], "stages": tables,
                           "status": max((t["status"] for t in tables), key=SEVERITY.get, default="insufficient")})
    findings.sort(key=lambda f: -SEVERITY[f["verdict"]])
    return {"k": k, "threshold": float(FOUR_FIFTHS), "alpha": ALPHA, "people": len(people), "stages": totals,
            "dimensions": dimensions, "findings": findings}


# ── made-up applicants, to show and test the page ────────────────────────────

SAMPLE_SEED = 307
SAMPLE_SIZE = 240


def sample_people(seed: int = SAMPLE_SEED, n: int = SAMPLE_SIZE) -> list[dict[str, Any]]:
    """Made-up applicants with a built-in pattern: people who typed their answers are recommended by the
    AI interview far less often, and women are shortlisted a little less often. Deterministic: only
    random() is used, whose sequence is the same on every Python 3 version."""
    rng = random.Random(seed)

    def pick(options: list[tuple[str | None, float]]) -> str | None:
        roll, upto = rng.random(), 0.0
        for value, share in options:
            upto += share
            if roll < upto:
                return value
        return options[-1][0]

    people = []
    for _ in range(n):
        gender = pick([("woman", 0.41), ("man", 0.52), ("non_binary", 0.02), (None, 0.05)])
        age = pick([("under_25", 0.26), ("25_34", 0.44), ("35_44", 0.19), ("45_plus", 0.07), (None, 0.04)])
        stages: dict[str, bool | None] = {"screening": None, "interview": None, "decision": None, "overall": None}
        groups: dict[str, str | None] = {"gender": gender, "age_band": age}
        if rng.random() < 0.94:                                           # the rest are still waiting
            stages["screening"] = rng.random() < (0.38 if gender == "woman" else 0.5)
        if stages["screening"] and rng.random() < 0.88:                   # interviewed and evaluated
            mode = "typed" if rng.random() < 0.26 else "spoke"
            groups["answer_mode"] = mode
            groups["adjustments"] = "used" if rng.random() < 0.15 else "none"
            stages["interview"] = rng.random() < (0.27 if mode == "typed" else 0.62)
            if rng.random() < 0.9:                                        # the manager has decided
                stages["decision"] = rng.random() < (0.8 if stages["interview"] else 0.15)
        if stages["screening"] is False:
            stages["overall"] = False
        elif stages["decision"] is False:
            stages["overall"] = False
        elif stages["decision"] and rng.random() < 0.7:
            stages["overall"] = rng.random() < 0.6
        people.append({"groups": groups, "stages": stages})
    return people
