"""Accommodations and the pre-flight check (docs/INTERVIEW_V2_PLAN.md §3 principle 7, "fair by design").

Accommodations are set by the recruiter when scheduling, or afterwards until the interview starts (the
invitation tells candidates to reply to ask for one):
  - extra time: every stage's clock runs longer by this factor (1.25, 1.5 or 2). It stretches the clock,
    not the interview: the same questions, follow-ups and stages, with more time for each. The engine makes
    its time-based choices on the time left divided by the factor (paced()), so a candidate with extra time
    is asked exactly what a candidate without it would be asked.
  - typed answers: the candidate types instead of speaking. The questions are still spoken, and shown.

A candidate whose microphone doesn't work can choose typed answers in the lobby too; the hiring team sees
why they typed. Typed answers are rated like spoken ones: the judges only ever see the words (delivery and
accent are never scored). Text pasted into a typed answer from outside the interview goes to the integrity
monitor (app/rooms/integrity.py), like text pasted into the code editor.

The pre-flight check runs in the lobby before the candidate joins: the microphone, the speaker, the browser
and the screens, a one-minute tour of the coding workspace in coding formats, and consent, with the AI rules.
What it found is sent with the start of the interview (preflight()) and shown to the hiring team.
"""
from __future__ import annotations

import math
from typing import Any

EXTRA_TIME = (1.25, 1.5, 2.0)
NOTE_MAX = 300
ANSWER_MODES = ("voice", "typed")
TYPED_REASONS = ("accommodation", "no_microphone")
PREFLIGHT = {                                    # each check's possible results; the first unknown one is the default
    "mic": ("ok", "denied", "unsupported", "not_checked"),
    "speaker": ("heard", "not_heard", "not_checked"),
    "voice": ("supported", "unsupported", "not_checked"),
    "screens": ("one", "extended", "unknown"),
    "fullscreen": ("supported", "unsupported", "not_needed"),
    "window": ("ok", "small", "not_needed"),
    "tour": ("done", "skipped", "not_offered"),
}
DEFAULTS = {"mic": "not_checked", "speaker": "not_checked", "voice": "not_checked", "screens": "unknown",
            "fullscreen": "not_needed", "window": "not_needed", "tour": "not_offered"}
BROWSER_MAX = 40
PASTE_SOURCES = ("outside", "interview")         # where pasted text came from: this interview's own text, or not
PASTE_KINDS = ("paste", "drop")
PASTES_MAX = 50


# ── accommodations ───────────────────────────────────────────────────────────

def clean(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the recruiter set, checked. None when there's nothing to accommodate."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError("Accommodations must be an object.")
    extra = raw.get("extra_time")
    if extra in (None, "", 0, 1, 1.0, "1"):
        extra = None
    else:
        try:
            extra = float(extra)
        except (TypeError, ValueError):
            raise ValueError("Extra time must be 1.25, 1.5 or 2 (25%, 50% or double).")
        if extra not in EXTRA_TIME:
            raise ValueError("Extra time must be 1.25, 1.5 or 2 (25%, 50% or double).")
    typed = raw.get("typed_answers")
    if typed not in (None, True, False):
        raise ValueError("typed_answers must be true or false.")
    note = " ".join(str(raw.get("note") or "").split())
    if len(note) > NOTE_MAX:
        raise ValueError(f"The note is too long (at most {NOTE_MAX} characters).")
    if not extra and not typed and not note:
        return None
    return {"extra_time": extra, "typed_answers": bool(typed), "note": note}


def of(meta: dict[str, Any]) -> dict[str, Any]:
    return meta.get("accommodations") if isinstance(meta.get("accommodations"), dict) else {}


def factor(meta: dict[str, Any]) -> float:
    """How much longer the interview's clock runs (1.0: no extra time)."""
    f = of(meta).get("extra_time")
    return float(f) if f in EXTRA_TIME else 1.0


def length_minutes(meta: dict[str, Any], base_minutes: int) -> int:
    """The interview's real length: the format's, with the extra time."""
    return int(math.ceil(int(base_minutes) * factor(meta)))


def extra_label(f: float | None) -> str | None:
    if not f or f <= 1:
        return None
    return "double time" if f == 2 else f"{round((f - 1) * 100)}% extra time"


def labels(acc: dict[str, Any] | None) -> list[str]:
    """In words, for the hiring team and the candidate: ["50% extra time", "typed answers"]."""
    acc = acc or {}
    return [x for x in (extra_label(acc.get("extra_time")), "typed answers" if acc.get("typed_answers") else None) if x]


def public(meta: dict[str, Any]) -> dict[str, Any]:
    """What the candidate's page may know (not the recruiter's note)."""
    acc = of(meta)
    return {"extra_time": acc.get("extra_time"), "typed_answers": bool(acc.get("typed_answers")), "labels": labels(acc)}


def staff_view(meta: dict[str, Any], base_minutes: int) -> dict[str, Any] | None:
    acc = of(meta)
    if not acc:
        return None
    return {"extra_time": acc.get("extra_time"), "typed_answers": bool(acc.get("typed_answers")),
            "note": acc.get("note") or "", "labels": labels(acc), "set_by": acc.get("set_by"), "set_at": acc.get("set_at"),
            "length_minutes": length_minutes(meta, base_minutes)}


def paced(seconds: int | None, time_factor: float | None) -> int | None:
    """Time left as a candidate without extra time would have it (see the module's docstring)."""
    if seconds is None:
        return None
    f = float(time_factor or 1)
    return int(seconds / f) if f > 1 else seconds


# ── the pre-flight check and the answer mode ─────────────────────────────────

def preflight(raw: dict[str, Any] | None) -> dict[str, Any]:
    """The lobby's checks, as sent with the start of the interview. Unknown values become the default."""
    raw = raw if isinstance(raw, dict) else {}
    out = {k: (raw.get(k) if raw.get(k) in values else DEFAULTS[k]) for k, values in PREFLIGHT.items()}
    out["browser"] = " ".join(str(raw.get("browser") or "").split())[:BROWSER_MAX] or None
    return out


def answer_mode(meta: dict[str, Any], requested: str | None) -> tuple[str, str | None]:
    """The mode the candidate joins with, and why they type (None for voice). A candidate given typed answers
    may still speak; one without them types only when their microphone can't be used."""
    if requested != "typed":
        return "voice", None
    return "typed", "accommodation" if of(meta).get("typed_answers") else "no_microphone"


def pastes(raw: list[Any] | None) -> list[dict[str, Any]]:
    """Text pasted or dropped into a typed answer: its size and where it came from (never the text)."""
    out = []
    for p in (raw or [])[:PASTES_MAX]:
        p = p if isinstance(p, dict) else {}
        try:
            chars, lines = max(0, int(p.get("chars") or 0)), max(0, int(p.get("lines") or 0))
        except (TypeError, ValueError):
            continue
        if chars:
            out.append({"chars": chars, "lines": lines or 1,
                        "src": p.get("src") if p.get("src") in PASTE_SOURCES else "outside",
                        "how": p.get("how") if p.get("how") in PASTE_KINDS else "paste"})
    return out
