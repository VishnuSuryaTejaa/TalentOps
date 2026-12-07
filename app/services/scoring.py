"""Deterministic scoring: turns independent judge ratings into the final evaluation.

Every number a hiring manager sees is computed here, in plain code with documented rules, never
written by a language model:

* Per competency, the rating is the median of the judges who cited verifiable evidence. How far
  apart they were (the spread) and how many of them found evidence give the confidence.
* The overall rating is the weighted average of the rated competencies (the kit's weights,
  re-normalised over competencies that have a rating).
* The recommendation comes from must-have gates and thresholds, and always lists its reasons.

Ratings use the kit's 1–4 anchored scale: 1 = no or incorrect evidence, 2 = partial with clear
gaps, 3 = meets the bar, 4 = exceeds it.

With coding stages, the competencies their tests can measure join the scorecard with ratings measured
from the final hidden grading (app/workspace/grading.py): Debugging after Fix, Building after Build,
Testing after either, by the rules in measure_debugging(), measure_building() and measure_testing().
The coding task then carries CODING_SHARE of the overall rating and the kit's competencies the rest.

With a Defend stage, the task judges also rate the candidate's answers about their own work
(app/agents/evaluator_v2.py). A competency both measured and defended blends them: MEASURED_SHARE
for the tests, the rest for Defend, at the lower of the two confidences; when the two are
EXPLANATION_GAP or more apart, a person should look (defend_review). Judgment with AI, which no test
measures, joins the scorecard from Defend alone, when a Defend question asked about it.

With a Read stage, the read judges rate Code reading from the candidate's answers about code they read
without AI. When Defend also asked about it, the two blend: READ_SHARE for Read, the rest for Defend.
"""
from __future__ import annotations

import statistics
from typing import Any

STRONG_HIRE_AVG = 3.4
HIRE_AVG = 2.8
REJECT_AVG = 2.0
MUST_HAVE_BAR = 3.0
MIN_EVIDENCED_WEIGHT = 0.6            # below this share of the kit's weight, the evidence is too thin
CONFLICT_SPREAD = 2                   # judges this far apart → a human should look
CODING_SHARE = 0.5                    # with a graded coding stage, its share of the overall rating
CODING_PREFIX = "task."               # scorecard ids of the coding task's competencies ("task.debugging")
MEASURED_SHARE = 0.6                  # a competency both measured and defended: the tests' share (plan §5.3)
READ_SHARE = 0.5                      # code reading rated from both the Read and the Defend answers: Read's share
STRONG_TESTS = 0.6                    # their tests catch at least this share of the seeded bugs: Testing 4
MIN_SEEDED = 3                        # …out of at least this many
EXPLANATION_GAP = 2                   # tests and Defend this far apart on a competency → a person should look
CONFIDENCE_ORDER = ("none", "low", "medium", "high")

GENERIC_ANCHORS = {
    "1": "No relevant evidence, or what was said is incorrect.",
    "2": "Partial evidence with clear gaps or errors.",
    "3": "Solid, specific evidence that meets the bar for the role.",
    "4": "Strong, specific evidence that clearly exceeds the bar.",
}


def to_percent(rating: float | None) -> int | None:
    """1–4 rating → 0–100 (1 → 0, 4 → 100), for lists that show a single score."""
    return None if rating is None else round((rating - 1) / 3 * 100)


def combine(competency_ids: list[str], runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Merge the judges' verified ratings for each competency.

    `runs` are judge results ({"status": "ok", "ratings": {cid: {"rating", "evidence", ...}}});
    failed runs are ignored. Confidence:
      high    every judge (at least 3) rated it, and they agree exactly
      medium  at least 2 judges rated it, within 1 point of each other
      low     only one judge found evidence, or the judges are 2+ points apart
      none    no judge found verifiable evidence ("insufficient evidence")
    A single piece of evidence never gives high confidence.
    """
    ok = [r for r in runs if r.get("status") == "ok"]
    out: dict[str, dict[str, Any]] = {}
    for cid in competency_ids:
        votes = [(r.get("judge"), (r.get("ratings") or {}).get(cid) or {}) for r in ok]
        rated = [(judge, v) for judge, v in votes if v.get("rating")]
        ratings = sorted(int(v["rating"]) for _, v in rated)
        from app.services.evidence import distinct
        evidence: dict[str, dict[str, Any]] = {}
        for _, v in rated:
            for e in v.get("evidence") or []:
                evidence.setdefault(e["id"], e)
        evidence = {e["id"]: e for e in distinct(list(evidence.values()))}
        if not ratings:
            out[cid] = {"rating": None, "confidence": "none", "spread": None, "judges": len(ok), "rated_by": 0,
                        "votes": [{"judge": j, "rating": None} for j, _ in votes], "evidence": [], "rationale": ""}
            continue
        median = float(statistics.median(ratings))
        spread = ratings[-1] - ratings[0]
        if len(ratings) >= 3 and len(ratings) == len(ok) and spread == 0:
            confidence = "high"
        elif len(ratings) >= 2 and spread <= 1:
            confidence = "medium"
        else:
            confidence = "low"
        if confidence == "high" and len(evidence) < 2:
            confidence = "medium"
        # The rationale of the judge closest to the median explains the rating.
        closest = min(rated, key=lambda jv: abs(int(jv[1]["rating"]) - median))[1]
        out[cid] = {
            "rating": median, "confidence": confidence, "spread": spread, "judges": len(ok), "rated_by": len(ratings),
            "votes": [{"judge": j, "rating": v.get("rating")} for j, v in votes],
            "evidence": sorted(evidence.values(), key=lambda e: (e.get("turn") or 0, e.get("id"))),
            "rationale": closest.get("rationale", ""),
        }
    return out


def overall(results: dict[str, dict[str, Any]], competencies: list[dict[str, Any]]) -> dict[str, Any]:
    """Weighted average of rated competencies, and how much of the kit's weight has evidence."""
    weights = [max(0.0, float(c.get("weight") or 0)) for c in competencies]
    if not any(weights):                                  # no weights given: every competency counts equally
        weights = [1.0] * len(competencies)
    total = sum(weights) or 1.0
    weighted, used = 0.0, 0.0
    for c, w in zip(competencies, weights):
        r = results.get(c["id"], {}).get("rating")
        if r is not None and w > 0:
            weighted += w * r
            used += w
    if used == 0:
        return {"rating": None, "percent": None, "evidenced_weight": 0.0}
    rating = round(weighted / used, 2)
    return {"rating": rating, "percent": to_percent(rating), "evidenced_weight": round(used / total, 2)}


def recommend(results: dict[str, dict[str, Any]], competencies: list[dict[str, Any]],
              summary: dict[str, Any]) -> dict[str, Any]:
    """Strong Hire / Hire / Hold / Reject from must-have gates and thresholds, with the reasons."""
    def name(c: dict[str, Any]) -> str:
        return (c.get("name") or c["id"]) + (" (coding task)" if c.get("source") == "coding" else "")

    def fmt(r: float) -> str:
        return f"{r:g}/4"

    def measured(c: dict[str, Any]) -> bool:
        return str(results[c["id"]].get("basis") or "").startswith("tests")

    def how(c: dict[str, Any]) -> str:
        r = results[c["id"]]
        return {"tests": "measured by the tests", "tests+defend": "the tests and the Defend answers"}.get(
            r.get("basis"), f"{r['confidence']} confidence")

    must = [c for c in competencies if c.get("must_have")] or []
    avg = summary.get("rating")
    reasons: list[str] = []

    # A must-have rated below 2, agreed by the judges (or measured by the tests), is decisive.
    failed = [c for c in must if results[c["id"]].get("rating") is not None and results[c["id"]]["rating"] < 2
              and results[c["id"]]["confidence"] in ("high", "medium")]
    if failed:
        reasons += [f"Must-have “{name(c)}” rated {fmt(results[c['id']]['rating'])} ({how(c)})." for c in failed]
        return {"recommendation": "Reject", "reasons": reasons}

    missing = [c for c in must if results[c["id"]].get("rating") is None]
    unsure = [c for c in must if results[c["id"]]["confidence"] == "low"]
    if avg is None:
        return {"recommendation": "Hold", "reasons": ["No competency has verifiable evidence in the transcript."]}
    for c in missing:
        reasons.append(f"Must-have “{name(c)}” couldn't be measured: {results[c['id']].get('caveat') or 'not graded'}."
                       if measured(c) else f"No verifiable evidence for must-have “{name(c)}”.")
    for c in unsure:
        reasons.append(f"Must-have “{name(c)}” is uncertain: {why_unsure(results[c['id']])}.")
    if summary.get("evidenced_weight", 1) < MIN_EVIDENCED_WEIGHT:
        reasons.append(f"Only {round(summary['evidenced_weight'] * 100)}% of the scorecard's weight has evidence.")
    if reasons:
        return {"recommendation": "Hold", "reasons": reasons}

    if avg < REJECT_AVG:
        return {"recommendation": "Reject", "reasons": [f"Overall {fmt(avg)} is below {REJECT_AVG:g}/4."]}
    below = [c for c in must if results[c["id"]]["rating"] < MUST_HAVE_BAR]
    if below:
        return {"recommendation": "Hold", "reasons": [f"Must-have “{name(c)}” is below the bar at "
                                                      f"{fmt(results[c['id']]['rating'])}." for c in below]}
    if avg >= STRONG_HIRE_AVG:
        return {"recommendation": "Strong Hire",
                "reasons": [f"Every must-have meets the bar and the overall rating is {fmt(avg)} (≥ {STRONG_HIRE_AVG:g})."]}
    if avg >= HIRE_AVG:
        return {"recommendation": "Hire",
                "reasons": [f"Every must-have meets the bar and the overall rating is {fmt(avg)} (≥ {HIRE_AVG:g})."]}
    return {"recommendation": "Hold", "reasons": [f"Overall {fmt(avg)} is below the hire threshold of {HIRE_AVG:g}/4."]}


def judges_unsure(r: dict[str, Any]) -> str:
    """Why the judges' rating of a competency has low confidence: they disagree, or only one of them
    found evidence for it."""
    rated = [str(v["rating"]) for v in r.get("votes") or [] if v.get("rating")]
    if len(rated) > 1:
        return f"the judges disagree ({' · '.join(rated)})"
    judges = int(r.get("judges") or len(r.get("votes") or []))
    return f"only {len(rated)} of {_n(judges, 'judge')} found evidence" + (f" (rated {rated[0]})" if rated else "")


def why_unsure(r: dict[str, Any]) -> str:
    """Why a rating has low confidence, in words: the grader's caveat when the tests couldn't measure the
    work cleanly, otherwise what the judges did. A rating blended from tests and answers can be uncertain
    because of the judges alone, so this never returns nothing."""
    return r.get("caveat") or judges_unsure(r)


def needs_human_review(results: dict[str, dict[str, Any]], competencies: list[dict[str, Any]],
                       recommendation: str, runs: list[dict[str, Any]]) -> list[str]:
    """Why a person should look closely before deciding (empty list = nothing unusual)."""
    why: list[str] = []
    if recommendation == "Hold":
        why.append("The evidence doesn't support a clear recommendation.")
    for c in competencies:
        r = results.get(c["id"], {})
        label = (c.get("name") or c["id"]) + (" (Defend answers)" if c.get("source") == "coding" else "")
        if r.get("spread") is not None and r["spread"] >= CONFLICT_SPREAD:
            why.append(f"Judges are {r['spread']} points apart on “{label}”.")
        elif c.get("must_have"):
            # One point apart, but on both sides of the bar: the decision rests on one judge, and the
            # golden set showed such a call can flip between identical runs. Say so. For a competency
            # blended with the tests, it's the blended rating that has to land on both sides.
            votes = [v["rating"] for v in r.get("votes") or [] if v.get("rating")]
            tests = (r.get("parts") or {}).get("tests")
            outcomes = [blend(tests, v) for v in votes] if tests is not None else votes
            if outcomes and min(outcomes) < MUST_HAVE_BAR <= max(outcomes):
                why.append(f"Judges split on whether must-have “{c.get('name') or c['id']}” meets the bar "
                           f"({' · '.join(str(v) for v in votes)}"
                           + (f", blended with the tests' {tests:g}" if tests is not None else "") + ").")
    failed = [r.get("judge") for r in runs if r.get("status") != "ok"]
    if failed:
        why.append(f"{len(failed)} of {len(runs)} judges couldn't run.")
    return why


# ── the coding stage: ratings measured by the tests ──────────────────────────
#
# The final hidden grading gives facts (app/workspace/grading.py); these rules turn them into ratings
# on the task's own anchors (app/tasks/<task>/manifest.json). A measured rating needs no judges: the
# same final code always gives the same rating.

def _n(count: int, word: str, plural: str | None = None) -> str:
    return f"{count} {word if count == 1 else (plural or word + 's')}"


def _times(count: int) -> str:
    return {1: "once", 2: "twice"}.get(count, f"{count} times")


def _tickets(ts: list[dict[str, Any]]) -> str:
    return ", ".join(f"ticket {t['n']}" for t in ts)


def why_uncertain(g: dict[str, Any]) -> str | None:
    """Why a measured rating can't be fully trusted (None when it can)."""
    if g.get("status") != "graded":
        reason = (g.get("reason") or "the coding task wasn't graded").rstrip(".")
        return reason[0].lower() + reason[1:]
    if not g.get("ran"):
        return ("their final code doesn't start" if not g.get("started") else
                "the tests time out on their final code" if g.get("timed_out") else
                "the tests report no results on their final code")
    if g.get("stage_cut_short"):
        return f"the coding stage was cut short ({str(g.get('end_reason') or '').replace('_', ' ')})"
    if g.get("task_changed"):
        return "the coding task has changed since the interview"
    return None


def measure_debugging(g: dict[str, Any]) -> dict[str, Any]:
    """Debugging, from the hidden tests on the final code.

    Each bug counts by its difficulty (1–3). A bug is fixed when every hidden test for it passes, and
    partly fixed when some do (the symptom, not the root cause).
      4  every bug fixed, and one of the candidate's own tests reproduces a bug (guards against it
         coming back)
      3  at least half of the bugs fixed, weighted by difficulty (or all of them, without such a test)
      2  something fixed or partly fixed
      1  nothing fixed
    Every official test their changes broke takes a point off (never below 1). When the final code
    doesn't run, only the fixes verified when submitted count."""
    tickets = g.get("tickets") or []
    ran = bool(g.get("ran"))
    fixed = [t for t in tickets if (t["state"] == "fixed" if ran else t.get("submitted"))]
    partly = [t for t in tickets if ran and t["state"] == "partly"]
    total = sum(t["difficulty"] for t in tickets) or 1
    share = sum(t["difficulty"] for t in fixed) / total
    guards = bool((g.get("own_tests") or {}).get("reproducing"))
    if tickets and len(fixed) == len(tickets) and guards:
        base = 4
    elif share >= 0.5:
        base = 3
    elif fixed or partly:
        base = 2
    else:
        base = 1
    broke = int(g.get("regression_count") or 0)
    facts = []
    if not ran:
        facts.append(f"The final code couldn't be tested ({why_uncertain(g)}), so only the fixes verified when "
                     f"submitted count: {len(fixed)} of {_n(len(tickets), 'ticket')}.")
    else:
        n = len(tickets)
        facts.append("The coding stage had no tickets." if not n else
                     f"Fixed the bug in the final code ({_tickets(fixed)})." if n == 1 and fixed else
                     "Didn't fix the bug in the final code." if n == 1 else
                     f"Fixed all {n} bugs in the final code." if len(fixed) == n else
                     f"Fixed {len(fixed)} of {n} bugs in the final code ({_tickets(fixed)}), "
                     f"{sum(t['difficulty'] for t in fixed)} of {total} difficulty points." if fixed else
                     f"Fixed none of the {n} bugs in the final code.")
        facts += [f"Ticket {t['n']} is partly fixed: {t['tests_passed']} of {t['tests_total']} hidden tests pass "
                  f"(the symptom, not the root cause)." for t in partly]
        facts += [f"Ticket {t['n']} passed its tests when submitted but fails them in the final code."
                  for t in tickets if t.get("submitted") and t["state"] != "fixed"]
        unsent = [t for t in tickets if t["state"] == "fixed" and not t.get("submitted")]
        if unsent:
            facts.append(f"Fixed but never submitted: {_tickets(unsent)}.")
    if broke:
        facts.append(f"Their changes broke {_n(broke, 'test')} that passed before: "
                     f"{', '.join(g.get('regressions') or [])} (−{broke}).")
    if base == 4:
        own = g.get("own_tests") or {}
        facts.append(("Their own test reproduces" if int(own.get("total") or 0) == 1 else "One of their own tests reproduces"
                      if len(own.get("reproducing") or []) == 1 else "Their own tests reproduce")
                     + " a bug, guarding against it coming back.")
    return {"rating": float(max(1, base - broke)), "facts": facts}


def _strong(strength: dict[str, Any]) -> bool:
    return bool(strength.get("checked")) and strength.get("score") is not None \
        and int(strength.get("seeded") or 0) >= MIN_SEEDED and float(strength["score"]) >= STRONG_TESTS


def measure_testing(g: dict[str, Any]) -> dict[str, Any]:
    """Testing, from how they used and wrote tests.
      4  their tests are strong: run against the reference solution with bugs seeded into it one at a
         time (the bugs of the tickets they reached and, after Build, the feature's), they catch at least
         STRONG_TESTS of at least MIN_SEEDED seeded bugs
      3  one of their own tests reproduces a bug (it fails with an assertion on the starting code and
         passes on their final code), or checks the new feature (it catches one of its seeded bugs)
      2  they ran the tests, or wrote tests that don't reproduce a bug
      1  they never ran or wrote a test
    Without the seeded-bug check (a grading from before it existed), the measured rating stops at 3."""
    own = g.get("own_tests") or {}
    strength = g.get("test_strength") or {}
    runs = int(g.get("test_runs") or 0)
    checks_feature = int(strength.get("mutants_caught") or 0) > 0
    rating = (4 if _strong(strength) else 3 if own.get("reproducing") or checks_feature
              else 2 if (runs or own.get("files")) else 1)
    facts = [f"Ran the tests {_times(runs)}." if runs else "Never ran the tests."]
    files = ", ".join(own.get("files") or [])
    total, passed, repro = int(own.get("total") or 0), int(own.get("passed") or 0), own.get("reproducing") or []
    if not own.get("files"):
        facts.append("Wrote no tests of their own.")
    elif not g.get("ran"):
        facts.append(f"Added tests ({files}), but they couldn't run on their final code.")
    elif not total:
        facts.append(f"Added {files}, but no test in it ran.")
    else:
        outcome = (("it passes" if passed else "it fails") if total == 1 else
                   "both pass" if total == passed == 2 else "all pass" if passed == total else
                   "none passes" if not passed else f"{passed} pass")
        facts.append(f"Wrote {_n(total, 'test')} ({files}); {outcome} on their final code.")
        lead = "It reproduces" if total == 1 else "One of them reproduces"
        if len(repro) > 1:
            facts.append(f"{len(repro)} of them reproduce a bug: {', '.join(repro)} fail on the starting code "
                         f"and pass after the fix.")
        elif repro:
            facts.append(f"{lead} a bug: {repro[0]} fails on the starting code and passes after the fix.")
        elif own.get("checked") is False:
            facts.append("Couldn't check whether their tests reproduce a bug.")
        elif not checks_feature:
            facts.append(("It doesn't reproduce a bug (it" if total == 1 else "None of them reproduces a bug (each")
                         + " passes on the starting code too, or fails for another reason).")
    facts += strength_facts(strength)
    if rating == 3 and not strength:
        facts.append("A 4 (focused tests for the edge cases) needs a person's judgment, so the measured rating stops at 3.")
    return {"rating": float(rating), "facts": facts}


def strength_facts(strength: dict[str, Any]) -> list[str]:
    """How strong their own tests are, in words (empty without the check)."""
    if not strength:
        return []
    if not strength.get("checked") or strength.get("score") is None:
        return [f"Couldn't measure how strong their tests are: {str(strength.get('reason') or 'no result').rstrip('.')}."]
    seeded, caught = int(strength["seeded"]), int(strength["caught"])
    missed = [b["title"] for b in strength.get("bugs") or [] if not b.get("caught")]
    out = [f"Against the reference solution with bugs seeded into it, their tests caught {caught} of {seeded} "
           f"({round(100 * caught / seeded)}%)" + (f"; they missed: {'; '.join(missed[:4])}." if missed else ".")]
    if int(strength.get("invalid") or 0):
        out.append(f"{_n(int(strength['invalid']), 'test')} of theirs didn't pass on the reference solution, so "
                   f"{'it doesn' if int(strength['invalid']) == 1 else 'they don'}'t count.")
    if seeded < MIN_SEEDED:
        out.append(f"With only {seeded} seeded, that can't show strong tests (a 4 needs at least {MIN_SEEDED}).")
    return out


def measure_building(g: dict[str, Any]) -> dict[str, Any]:
    """Building, from the Build stage's feature on the final code.
      4  the feature is accepted (every acceptance check passes), they wrote a plan, and the linter
         finds nothing new in their changes (a language with no linter yet, such as JavaScript: the
         feature and the plan alone)
      3  the feature is accepted
      2  part of it works: some of the checks it needs pass
      1  not built
    When the final code doesn't run, a feature accepted when submitted counts as accepted (at most 3).
    Without a Fix stage, every official test their changes broke takes a point off (with one, Debugging
    takes it)."""
    f = g.get("feature") or {}
    ran = bool(g.get("ran"))
    lint = g.get("lint") or {}
    if not f:
        return {"rating": 1.0, "facts": ["They didn't get to the feature."]}
    accepted = f.get("state") == "accepted" if ran else bool(f.get("submitted"))
    unsupported = bool(lint.get("unsupported"))           # no linter for the task's language yet
    clean = unsupported or (bool(lint.get("checked")) and not int(lint.get("count") or 0))
    base = 4 if accepted and f.get("plan") and clean and ran else 3 if accepted else 2 if ran and f.get("state") == "partly" else 1
    facts = []
    if not ran:
        facts.append(f"The final code couldn't be tested ({why_uncertain(g)}), so only a feature accepted when "
                     f"submitted counts: {'it was' if accepted else 'it was not'}.")
    elif accepted:
        facts.append(f"Built “{f.get('ticket_title') or f.get('title')}”: all {f.get('tests_total')} acceptance checks pass "
                     f"on the final code.")
    else:
        facts.append(f"“{f.get('ticket_title') or f.get('title')}”: {f.get('tests_passed') or 0} of {f.get('tests_total')} "
                     f"acceptance checks pass on the final code" + (" (part of it works)." if base == 2 else "."))
    if f.get("submitted"):
        facts.append(f"Submitted it {_times(int(f.get('submissions') or 1))}; it was accepted during the stage.")
    elif f.get("submissions"):
        facts.append(f"Submitted it {_times(int(f['submissions']))}; it wasn't accepted during the stage.")
    facts.append(f"Wrote a plan first ({_n(int(f.get('plans') or 1), 'version')})." if f.get("plan") else "Wrote no plan.")
    if lint.get("checked"):
        n = int(lint.get("count") or 0)
        facts.append("The linter finds nothing new in their changes." if not n else
                     f"The linter finds {_n(n, 'new warning')} in their changes: "
                     + "; ".join(f"{w['path']}: {w['message']}" for w in (lint.get("new") or [])[:3]) + ".")
    elif unsupported:
        facts.append("There's no linter for this task's language yet, so a 4 rests on the feature and the plan.")
    else:
        facts.append("The linter couldn't run, so a 4 can't be confirmed.")
    broke = 0 if "fix" in (g.get("work_stages") or ["fix"]) else int(g.get("regression_count") or 0)
    if broke:
        facts.append(f"Their changes broke {_n(broke, 'test')} that passed before: "
                     f"{', '.join(g.get('regressions') or [])} (−{broke}).")
    return {"rating": float(max(1, base - broke)), "facts": facts}


MEASURED = {"debugging": measure_debugging, "testing": measure_testing, "building": measure_building}
MEASURED_IN = {"debugging": ("fix",), "testing": ("fix", "build"), "building": ("build",)}   # the stages that show it


def blend(tests: float, defend: float) -> float:
    """A competency both measured by the tests and rated from the Defend answers."""
    return round(MEASURED_SHARE * tests + (1 - MEASURED_SHARE) * defend, 2)


def lower_confidence(a: str, b: str) -> str:
    return min(a, b, key=CONFIDENCE_ORDER.index)


def _rated(r: dict[str, Any] | None) -> bool:
    return bool(r) and r.get("rating") is not None


def judged_only(defend: dict[str, Any] | None, read: dict[str, Any] | None) -> dict[str, Any]:
    """A competency no test measures, from the Read answers, the Defend answers, or both (READ_SHARE for
    Read, at the lower confidence)."""
    common = {"facts": [], "caveat": None}
    if _rated(read) and _rated(defend):
        return {**read, **common, "basis": "read+defend",
                "rating": round(READ_SHARE * read["rating"] + (1 - READ_SHARE) * defend["rating"], 2),
                "confidence": lower_confidence(read["confidence"], defend["confidence"]),
                "spread": max(read.get("spread") or 0, defend.get("spread") or 0),
                "votes": [*(read.get("votes") or []), *(defend.get("votes") or [])],
                "evidence": [*(read.get("evidence") or []), *(defend.get("evidence") or [])],
                "defend_rationale": defend.get("rationale") or "",
                "parts": {"read": read["rating"], "defend": defend["rating"]}}
    if read is not None and (_rated(read) or not _rated(defend)):
        return {**read, **common, "basis": "read", "parts": {"read": read.get("rating")},
                **({"defend_rationale": "The Defend answers gave no verifiable evidence for this."} if defend else {})}
    return {**(defend or {}), **common, "basis": "defend", "parts": {"defend": (defend or {}).get("rating")}}


def coding_part(grading: dict[str, Any] | None, task_competencies: list[dict[str, Any]],
                defended: dict[str, dict[str, Any]] | None = None, asked: set[str] | None = None,
                read: dict[str, dict[str, Any]] | None = None, work_stages: list[str] | None = None
                ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """The coding task's competencies as scorecard rows ("task.<id>", weights within the coding part), with
    their results.

    Only what the reached coding stages measure joins the scorecard from the tests (`work_stages`, by
    default the grading's: Debugging after Fix, Building after Build, Testing after either). Without
    Defend (`defended` None), code reading and judgment with AI aren't added, so they can't make the
    evidence look thin. `defended` is the task judges' combined ratings of the Defend answers (combine(),
    keyed by the task's own ids) and `asked` the competencies Defend's answered questions were about: a
    measured competency then blends the two (blend()), and one no test measures joins from Defend alone,
    when Defend asked about it. `read` is the read judges' combined ratings of the Read answers (Code
    reading), which joins from Read, or from Read and Defend blended (judged_only())."""
    grading = grading or {"status": "not_graded", "reason": "the coding task hasn't been graded"}
    defended, asked, read = defended or {}, asked or set(), read or {}
    reached = set(work_stages if work_stages is not None else grading.get("work_stages") or ["fix"])

    def measured(cid: str | None) -> bool:
        return cid in MEASURED and bool(reached & set(MEASURED_IN[cid]))

    included = [c for c in task_competencies if measured(c.get("id")) or c.get("id") in read
                or (c.get("id") in asked and c.get("id") in defended)]
    weights = [max(0.0, float(c.get("weight") or 0)) for c in included]
    total = sum(weights)
    caveat = why_uncertain(grading)
    rows: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    for c, w in zip(included, weights):
        cid = CODING_PREFIX + c["id"]
        rows.append({"id": cid, "name": c.get("name") or c["id"].capitalize(), "description": c.get("description") or "",
                     "weight": w / total if total else 1 / len(included), "must_have": bool(c.get("must_have")),
                     "anchors": c.get("anchors") if all((c.get("anchors") or {}).get(k) for k in "1234") else dict(GENERIC_ANCHORS),
                     "source": "coding"})
        judged = defended.get(c["id"]) if c["id"] in asked else None
        if not measured(c["id"]):                         # code reading, judgment with AI: Read and/or Defend
            results[cid] = judged_only(judged, read.get(c["id"]))
            continue
        if grading.get("status") == "graded":
            m = MEASURED[c["id"]](grading)
        else:
            m = {"rating": None, "facts": [f"Not measured: {caveat}."]}
        confidence = "none" if m["rating"] is None else "low" if caveat else "high"
        r = {"rating": m["rating"], "confidence": confidence, "spread": None, "judges": 0, "rated_by": 0,
             "votes": [], "evidence": [], "rationale": " ".join(m["facts"]), "facts": m["facts"],
             "basis": "tests", "caveat": caveat}
        if judged is not None and judged.get("rating") is not None:
            r.update(votes=judged["votes"], spread=judged["spread"], judges=judged["judges"], rated_by=judged["rated_by"],
                     evidence=judged["evidence"], defend_rationale=judged.get("rationale") or "",
                     parts={"tests": m["rating"], "defend": judged["rating"]})
            if m["rating"] is None:                        # the tests couldn't measure it: Defend alone, unsure
                r.update(rating=judged["rating"], confidence="low", basis="defend")
            else:
                r.update(rating=blend(m["rating"], judged["rating"]), basis="tests+defend",
                         confidence=lower_confidence(confidence, judged["confidence"]))
        elif judged is not None:
            r["defend_rationale"] = "The Defend answers gave no verifiable evidence for this."
        results[cid] = r
    return rows, results


def defend_review(results: dict[str, dict[str, Any]], competencies: list[dict[str, Any]]) -> list[str]:
    """Where what the tests measured and what the candidate could explain disagree: a person should look."""
    why = []
    for c in competencies:
        parts = (results.get(c["id"]) or {}).get("parts") or {}
        t, d = parts.get("tests"), parts.get("defend")
        if t is not None and d is not None and abs(t - d) >= EXPLANATION_GAP:
            gist = ("they couldn't explain work the tests say is good" if t > d else
                    "they explained more than their final code shows")
            why.append(f"Explanation gap on “{c.get('name') or c['id']}” (coding task): the tests measured {t:g}/4, the "
                       f"Defend answers {d:g}/4; {gist}. Read the Defend answers and watch the replay before deciding.")
    return why


def with_coding(kit: list[dict[str, Any]], coding: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """All competencies with their final weights: the coding task carries CODING_SHARE of the overall
    rating and the kit's competencies the rest, each part in its own proportions."""
    if not coding:
        return kit
    weights = [max(0.0, float(c.get("weight") or 0)) for c in kit]
    total = sum(weights)
    out = [{**c, "weight": round((1 - CODING_SHARE) * (w / total if total else 1 / len(kit)), 4)}
           for c, w in zip(kit, weights)]
    return out + [{**c, "weight": round(CODING_SHARE * c["weight"], 4)} for c in coding]


def coding_review(grading: dict[str, Any] | None) -> list[str]:
    """Why a person should look at the coding stage before deciding."""
    if not grading:
        return []
    why = []
    caveat = why_uncertain(grading)
    if caveat:
        why.append(f"Coding task: {caveat[0].upper() + caveat[1:]}. Watch the replay before deciding.")
    if (grading.get("own_tests") or {}).get("checked") is False:
        why.append("Coding task: couldn't check whether the candidate's own tests reproduce a bug.")
    return why
