"""Agreement between the AI evaluator and reference ratings (people, or a session's designed levels).

Ratings use the 1–4 scale. AI ratings can be halves (the median of two judges); for these
statistics they are rounded half up (2.5 → 3).

Over pairs where both sides gave a rating:
  qwk         Cohen's quadratic weighted kappa: 1 = perfect agreement, 0 = no better than chance,
              below 0 = worse than chance. Bigger disagreements count more (quadratic weights).
  exact       share of pairs with the same rating
  within_one  share at most one point apart
  mae         mean absolute difference, in points
  bias        mean of (AI − reference): above 0 means the AI rates higher than the reference
Where one side gave no rating ("not assessed"):
  missed      the reference rated it, the AI said not assessed
  invented    the reference says not assessed, the AI rated it
  agreed_none both said not assessed
"""
from __future__ import annotations

import math
from typing import Any

QWK_TARGET = 0.7
LEVELS = 4


def to_level(rating: Any) -> int | None:
    if rating is None:
        return None
    return max(1, min(LEVELS, int(math.floor(float(rating) + 0.5))))


def qwk(a: list[int], b: list[int], k: int = LEVELS) -> float | None:
    """Quadratic weighted kappa for two raters on categories 1..k (None when undefined)."""
    n = len(a)
    if n < 2 or n != len(b):
        return None
    observed = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        observed[x - 1][y - 1] += 1
    rows = [sum(observed[i]) for i in range(k)]
    cols = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    num = den = 0.0
    for i in range(k):
        for j in range(k):
            w = (i - j) ** 2 / (k - 1) ** 2
            num += w * observed[i][j]
            den += w * rows[i] * cols[j] / n
    if den == 0:           # every rating on both sides is the same value: kappa is undefined
        return None
    return round(1 - num / den, 3)


def compare(pairs: list[tuple[Any, Any]]) -> dict[str, Any]:
    """Agreement statistics for (reference, ai) rating pairs."""
    both = [(to_level(r), to_level(a)) for r, a in pairs if r is not None and a is not None]
    out: dict[str, Any] = {
        "pairs": len(pairs), "rated_by_both": len(both),
        "missed": sum(1 for r, a in pairs if r is not None and a is None),
        "invented": sum(1 for r, a in pairs if r is None and a is not None),
        "agreed_none": sum(1 for r, a in pairs if r is None and a is None),
        "qwk": None, "exact": None, "within_one": None, "mae": None, "bias": None,
    }
    if both:
        diffs = [a - r for r, a in both]
        out.update(
            qwk=qwk([r for r, _ in both], [a for _, a in both]),
            exact=round(sum(1 for d in diffs if d == 0) / len(both), 3),
            within_one=round(sum(1 for d in diffs if abs(d) <= 1) / len(both), 3),
            mae=round(sum(abs(d) for d in diffs) / len(both), 3),
            bias=round(sum(diffs) / len(both), 3),
        )
    return out


def verdict(value: float | None) -> str:
    """Plain-language reading of a kappa value."""
    if value is None:
        return "not enough data"
    if value >= QWK_TARGET:
        return "good"
    if value >= 0.4:
        return "fair"
    return "poor"


def stability(groups: list[list[Any]]) -> dict[str, Any]:
    """How much repeated ratings of the same thing move. Each group = one competency's ratings
    across repeated runs of the same session."""
    usable = [[to_level(r) for r in g] for g in groups if len(g) >= 2]
    if not usable:
        return {"groups": 0, "identical": None, "mean_range": None, "max_range": None}
    ranges = []
    for g in usable:
        values = [v for v in g if v is not None]
        ranges.append((max(values) - min(values)) if len(values) == len(g) and values else (LEVELS - 1 if values else 0))
    return {"groups": len(usable), "identical": round(sum(1 for r in ranges if r == 0) / len(ranges), 3),
            "mean_range": round(sum(ranges) / len(ranges), 3), "max_range": max(ranges)}


def robustness(pairs: list[tuple[Any, Any]], tolerance: float = 0.5) -> dict[str, Any]:
    """Ratings on the original vs a rewritten (noisy) version of the same answers."""
    both = [(float(o), float(n)) for o, n in pairs if o is not None and n is not None]
    changed_assessment = sum(1 for o, n in pairs if (o is None) != (n is None))
    if not both:
        return {"pairs": len(pairs), "within_tolerance": None, "mean_shift": None, "max_shift": None,
                "changed_assessment": changed_assessment}
    shifts = [n - o for o, n in both]
    return {"pairs": len(pairs), "within_tolerance": round(sum(1 for s in shifts if abs(s) <= tolerance) / len(shifts), 3),
            "mean_shift": round(sum(shifts) / len(shifts), 3), "max_shift": max(abs(s) for s in shifts),
            "changed_assessment": changed_assessment}
