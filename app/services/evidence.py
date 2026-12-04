"""Evidence from interview answers: verbatim quotes, and how well each competency is covered.

Every quote an AI agent cites must be found in what the candidate actually said. ``locate()``
finds a quote in an answer (exact words first, then a close fuzzy match, to absorb small
transcription or punctuation differences) and returns its character span. Evidence that can't
be located is dropped, never trusted, so a model can't invent support for a rating.

``coverage()`` summarises, per competency, how much evidence the interview has gathered:

  none    no evidence yet
  thin    only mentions or claims, without specifics                         (best strength 1)
  solid   at least one specific example of what they did                      (best strength 2)
  strong  a specific example with their own actions, reasoning and a result   (best strength 3)

It measures how well a competency has been *measured*, not how good the candidate is: the
evaluator rates the candidate later, using the kit's 1–4 anchors.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

LEVELS = ("none", "thin", "solid", "strong")
MIN_QUOTE_WORDS = 3
FUZZY_MIN_RATIO = 0.85

_WORD = re.compile(r"[\w]+(?:['’][\w]+)*", re.UNICODE)


def _tokens(text: str) -> list[tuple[str, int, int]]:
    """(lower-cased word, start, end) for every word in the text."""
    return [(m.group(0).lower().replace("’", "'"), m.start(), m.end()) for m in _WORD.finditer(text or "")]


def locate(quote: str | None, text: str | None) -> tuple[int, int] | None:
    """Character span of `quote` inside `text`, or None when it isn't really there.

    Matches on words, so case, punctuation and spacing differences don't matter. Falls back to
    the most similar run of words when it's at least FUZZY_MIN_RATIO alike (a word or two off).
    """
    q = _tokens(quote or "")
    t = _tokens(text or "")
    if len(q) < MIN_QUOTE_WORDS or len(t) < len(q) - 1:
        return None
    qw = [w for w, _, _ in q]
    tw = [w for w, _, _ in t]
    n = len(qw)
    for i in range(len(tw) - n + 1):                       # exact word sequence
        if tw[i:i + n] == qw:
            return t[i][1], t[i + n - 1][2]
    best, span = 0.0, None
    for size in {n - 1, n, n + 1}:                         # a word missing, extra or changed
        if size < MIN_QUOTE_WORDS:
            continue
        for i in range(len(tw) - size + 1):
            ratio = SequenceMatcher(None, qw, tw[i:i + size], autojunk=False).ratio()
            if ratio > best:
                best, span = ratio, (t[i][1], t[i + size - 1][2])
    return span if best >= FUZZY_MIN_RATIO else None


_ELLIPSIS = re.compile(r"\s*(?:\.{2,}|…|\[\s*\.{2,}\s*\]|\(\s*\.{2,}\s*\))\s*")


def locate_pieces(quote: str | None, text: str | None) -> list[tuple[int, int]]:
    """Spans for a quote that may be stitched from several phrases with "…" between them.

    Each phrase must itself be the candidate's exact words; phrases that can't be found are left
    out. A quote without "…" behaves like ``locate()``.
    """
    whole = locate(quote, text)
    if whole:
        return [whole]
    spans: list[tuple[int, int]] = []
    for piece in _ELLIPSIS.split(quote or ""):
        span = locate(piece, text)
        if span and span not in spans:
            spans.append(span)
    return spans


def distinct(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop evidence that merely contains a shorter, more specific quote from the same answer."""
    def bounds(e: dict[str, Any]) -> tuple[int, int, int]:
        if "start" in e and "end" in e:
            return int(e.get("turn") or 0), int(e["start"]), int(e["end"])
        found = re.match(r"T(\d+):(\d+)-(\d+)", str(e.get("id") or ""))
        return (int(found.group(1)), int(found.group(2)), int(found.group(3))) if found else (0, 0, 10 ** 9)

    kept: list[dict[str, Any]] = []
    for e in sorted(items, key=lambda e: bounds(e)[2] - bounds(e)[1]):
        turn, start, end = bounds(e)
        if any(bounds(k)[0] == turn and start <= bounds(k)[1] and bounds(k)[2] <= end for k in kept):
            continue
        kept.append(e)
    return sorted(kept, key=lambda e: bounds(e)[:2])


def coverage(assessments: list[dict[str, Any]], competencies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per competency (in kit order): level, best strength, count and the strongest quotes so far."""
    rows = {c["id"]: {"id": c["id"], "name": c.get("name") or c["id"], "must_have": bool(c.get("must_have")),
                      "level": "none", "best": 0, "count": 0, "evidence": []}
            for c in competencies or [] if c.get("id")}
    for a in assessments or []:
        for e in a.get("evidence") or []:
            row = rows.get(e.get("competency_id"))
            if row is None:
                continue
            strength = max(1, min(3, int(e.get("strength") or 1)))
            row["count"] += 1
            row["best"] = max(row["best"], strength)
            row["evidence"].append({"id": e.get("id"), "turn": a.get("turn"), "kit_q": a.get("kit_q"),
                                    "strength": strength, "quote": e.get("quote", "")})
    for row in rows.values():
        row["level"] = LEVELS[row["best"]]
        row["evidence"] = sorted(row["evidence"], key=lambda x: (-x["strength"], x.get("turn") or 0))[:3]
    return list(rows.values())
