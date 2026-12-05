"""The integrity monitor (docs/INTERVIEW_V2_PLAN.md §6, component C11).

What it looks at, with no camera and no screen recording:
  - the interview page, for the whole interview (record()): when the candidate leaves the page or the
    window, leaves full screen during the coding stage, and whether a second screen is connected;
  - the coding stage's event log (app/workspace/events.py, inserts()): text pasted into the editor from
    outside the workspace, text that appeared without typing or a paste, and typing faster than people type;
  - typed answers (app/rooms/accommodations.py): text pasted into an answer that didn't come from the
    interview itself (the question, their earlier answers);
  - the evaluation: work the tests rated strong that the candidate couldn't explain in Defend.

Rules in plain code turn these into flags, low, medium or high (build()). A flag goes to a person: it
never changes a rating or the recommendation. An open medium or high flag keeps the report in "needs
review" until a reviewer marks it "not a concern" or "a concern" (review()). A decision belongs to the
flag as it was then: if the flag changes afterwards, it's open again.

Storage: the document store. "integrity_events" holds the browser's batches (one document per batch,
as in the coding stage's log) and "integrity_reviews" the reviewers' decisions.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from app.services import doc_store
from app.workspace import events

EVENTS = "integrity_events"
REVIEWS = "integrity_reviews"
CLIENT_TYPES = ("focus", "fullscreen", "screen")
FULLSCREEN_STATES = ("on", "off", "refused", "unavailable")
EVENTS_GRACE_SEC = 120          # the last batch, sent as the page closes just after the interview ended

AWAY_MIN_MS = 3_000             # shorter absences (a notification, a stray click) aren't counted
AWAY_FLAG_MS = 10_000           # a stage with this much time away is flagged, low;
AWAY_LONG_MS = 30_000           # medium when one absence lasts this long
AWAY_TOTAL_MS = 120_000         # or they add up to this
FULLSCREEN_MIN_MS = 3_000       # out of full screen this long counts (not an Esc pressed by mistake)
FULLSCREEN_MEDIUM_MS = 15_000   # medium from this much time out of full screen in all
PASTE_MIN_CHARS = 40            # smaller pastes from outside (a name, a number) aren't flagged
PASTE_FLAG_CHARS = 200          # medium from this size
PASTE_FLAG_LINES = 5            # or this many lines
PASTE_LINK_MS = 1_500           # the browser reports a paste just after the edit that inserted it
INSERT_MIN_CHARS = 60           # text this long that appeared without typing or a paste
BURST_WINDOW_MS = 10_000
BURST_CHARS = 150               # typed within the window: 15 a second, faster than people type code
REMOVED_MIN = 20                # removed text is kept to match later inserts (an undo) from this length
EXPLAINED_MIN = 3               # "strong work": the tests rated it this or more
LISTED = 12                     # items listed per flag
SEVERITY = ("low", "medium", "high")
DECISIONS = ("cleared", "confirmed")


class IntegrityError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _ms(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        d = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return int((d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)).timestamp() * 1000)


def duration(ms: int) -> str:
    """"45 s", "2 min 5 s"."""
    s = max(0, round(ms / 1000))
    return f"{s} s" if s < 60 else f"{s // 60} min" + (f" {s % 60} s" if s % 60 else "")


def _times(n: int) -> str:
    return "once" if n == 1 else "twice" if n == 2 else f"{n} times"


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


# ── the browser's events ─────────────────────────────────────────────────────

def _clean(event: Any) -> dict[str, Any]:
    if not isinstance(event, dict) or event.get("type") not in CLIENT_TYPES:
        raise events.EventError(422, "Unknown event type.")
    kind = event["type"]
    out: dict[str, Any] = {"type": kind, "t": events._int(event.get("t"))}
    if kind == "focus":
        if event.get("state") not in events.FOCUS_STATES:
            raise events.EventError(422, "A focus event has an invalid state.")
        out["state"] = event["state"]
    elif kind == "fullscreen":
        if event.get("state") not in FULLSCREEN_STATES:
            raise events.EventError(422, "A full-screen event has an invalid state.")
        out["state"] = event["state"]
    else:                                        # screen: is the display extended to a second screen?
        out["extended"] = event["extended"] if isinstance(event.get("extended"), bool) else None
    return out


def accepts(session: dict[str, Any], now: dt.datetime | None = None) -> bool:
    """Batches come in while the interview runs, and for a short grace after it ended."""
    if session.get("state") == "ACTIVE":
        return True
    ended = _ms(session.get("ended_at"))
    return ended is not None and ((now or _now()).timestamp() * 1000 - ended) <= EVENTS_GRACE_SEC * 1000


async def _row(room_id: str) -> dict[str, Any]:
    from app.services.database import db
    rows = await db.query("interview_rooms", room_id=room_id)
    if not rows:
        raise IntegrityError(404, "This interview link is not valid.")
    return rows[0]


async def record(room_id: str, client_id: str, seq: int, sent_at_ms: int, batch: list[Any]) -> dict[str, Any]:
    """A batch from the candidate's interview page."""
    session = ((await _row(room_id)).get("metadata") or {}).get("session") or {}
    if session.get("state") not in ("ACTIVE", "ENDED"):
        raise IntegrityError(409, "The interview hasn't started.")
    if not accepts(session):
        raise IntegrityError(410, "The interview has ended.")
    return events.record_batch("iv", room_id, client_id, seq, sent_at_ms, batch, collection=EVENTS, clean=_clean)


# ── the coding stage's editor: where pasted and inserted text came from ──────

def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _slice(text: str, offset: int, length: int) -> str:
    """The text at a browser offset (UTF-16 code units, as events.py counts them)."""
    return text.encode("utf-16-le")[offset * 2:(offset + length) * 2].decode("utf-16-le", errors="ignore")


class _Sources:
    """Where text could have come from inside the interview, to tell a copy within the workspace from
    text brought in from outside: their files as they were, the starting code, text they removed earlier
    (an undo brings it back), the tickets, and the assistant's replies and suggested changes."""

    def __init__(self, start: dict[str, str], tickets: list[str], assistant: list[tuple[int, str]]) -> None:
        self.inside = [_norm(t) for t in [*start.values(), *tickets] if t]
        self.assistant = [(at, _norm(t)) for at, t in assistant if t]

    def of(self, text: str, files: dict[str, str], at_ms: int) -> str:
        n = _norm(text)
        if not n or any(n in _norm(f) for f in files.values()) or any(n in t for t in self.inside):
            return "workspace"
        if any(n in t for at, t in self.assistant if at <= at_ms + 60_000):
            return "assistant"
        return "outside"


def inserts(start: dict[str, str], timeline: list[dict[str, Any]], *, tickets: list[str] | None = None,
            assistant: list[tuple[int, str]] | None = None) -> dict[str, list[dict[str, Any]]]:
    """Each paste into the editor, with where its text came from ("workspace", "assistant" or "outside");
    text from outside that appeared without typing or a paste (dragged in, or put there by another
    program); and bursts of typing faster than people type. `timeline` is events.timeline()'s events,
    `assistant` the assistant's replies and suggested changes as (epoch ms, text)."""
    sources = _Sources(start, tickets or [], assistant or [])
    files = dict(start)
    paste_events = [e for e in timeline if e.get("type") == "paste" and e.get("src") == "client"]
    used: set[int] = set()
    pastes: list[dict[str, Any]] = []
    appeared: list[dict[str, Any]] = []
    bursts: list[dict[str, Any]] = []
    typed: list[tuple[int, int, str]] = []        # (at_ms, characters, path) of keystrokes, for bursts
    for e in timeline:
        if e.get("src") != "client":
            continue
        kind, path = e["type"], e.get("path")
        if kind == "reload":
            files[path] = e.get("content") or ""
        elif kind == "create":
            files.setdefault(path, "")
        elif kind == "delete":
            if files.get(path):
                sources.inside.append(_norm(files[path]))
            files.pop(path, None)
        if kind != "edit":
            continue
        before = files.get(path, "")
        text = "".join(c["x"] for c in e["changes"])
        paste = next((i for i, p in enumerate(paste_events) if i not in used and p.get("path") == path
                      and 0 <= p["at_ms"] - e["at_ms"] <= PASTE_LINK_MS), None)
        if paste is not None:
            used.add(paste)
            p = paste_events[paste]
            pastes.append({"at_ms": e["at_ms"], "path": path, "chars": int(p.get("chars") or len(text)),
                           "lines": int(p.get("lines") or text.count("\n") + 1), "source": sources.of(text, files, e["at_ms"])})
        elif e.get("by") != "assistant" and not e.get("u"):
            if len(text) >= INSERT_MIN_CHARS:
                if sources.of(text, files, e["at_ms"]) == "outside":
                    appeared.append({"at_ms": e["at_ms"], "path": path, "chars": len(text), "lines": text.count("\n") + 1})
            elif len(e["changes"][0]["x"]) <= 3:          # a keystroke (one per cursor: count the first)
                n = sum(1 for ch in e["changes"][0]["x"] if not ch.isspace())
                if n:
                    typed.append((e["at_ms"], n, path))
                    while typed and e["at_ms"] - typed[0][0] > BURST_WINDOW_MS:
                        typed.pop(0)
                    if sum(t[1] for t in typed) >= BURST_CHARS:
                        bursts.append({"at_ms": typed[0][0], "to_ms": e["at_ms"], "chars": sum(t[1] for t in typed), "path": path})
                        typed.clear()
        for c in e["changes"]:
            if c["l"] >= REMOVED_MIN:
                gone = _norm(_slice(before, c["o"], c["l"]))
                if gone:
                    sources.inside.append(gone)
        try:
            files[path] = events._apply(before, e["changes"])
        except ValueError:
            continue
    for i, p in enumerate(paste_events):          # a paste whose edit wasn't recorded: where from is unknown
        if i not in used:
            pastes.append({"at_ms": p["at_ms"], "path": p.get("path"), "chars": int(p.get("chars") or 0),
                           "lines": int(p.get("lines") or 0), "source": "unknown"})
    pastes.sort(key=lambda p: p["at_ms"])
    return {"pastes": pastes, "appeared": appeared, "bursts": bursts}


def assistant_texts(exchanges: list[dict[str, Any]]) -> list[tuple[int, str]]:
    """What the assistant showed the candidate (its replies and suggested changes), with their times."""
    out = []
    for ex in exchanges or []:
        at = _ms(ex.get("at")) or 0
        out.append((at, ex.get("reply") or ""))
        out += [(at, p.get("replace") or "") for p in ex.get("patches") or []]
    return out


def coding_inputs(fix: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
    """The coding stages' starting files, and the text the workspace showed them: the tickets, the
    feature's ticket and their own plans for it."""
    from app.workspace import tasks
    start = tasks.workspace_files(fix["task_id"], [t["bug"] for t in fix["tickets"]], require_validated=False)
    bugs = {b["id"]: b for b in tasks.manifest(fix["task_id"]).get("bugs") or []}
    tickets = []
    for t in fix["tickets"]:
        ticket = (bugs.get(t["bug"]) or {}).get("ticket") or {}
        tickets.append(f"{ticket.get('title', '')}\n{ticket.get('body', '')}")
    feature = fix.get("feature")
    if feature:
        shown = tasks.feature_ticket(fix["task_id"], feature["id"])
        tickets.append(f"{shown['title']}\n{shown['body']}")
        tickets += [p["text"] for p in feature.get("plans") or [] if p.get("text")]
    return start, tickets


# ── rules ────────────────────────────────────────────────────────────────────

WORK_TYPES = ("fix", "build")                  # the coding stages: one workspace, one window


def _stage_at(stages: list[dict[str, Any]], ms: int | None, default: str = "fix") -> str:
    """The type of the stage running at a moment."""
    found = next((s["type"] for s in stages if ms is not None and s["from"] <= ms <= s["to"]), None)
    return found or default


def _stages(flow: dict[str, Any] | None, end_ms: int) -> list[dict[str, Any]]:
    out = []
    for s in (flow or {}).get("stages") or []:
        a = _ms(s.get("started_at"))
        if a is not None:
            out.append({"id": s.get("id"), "type": s["type"], "label": s.get("label") or s["type"].capitalize(),
                        "from": a, "to": _ms(s.get("ended_at")) or end_ms})
    return out


def _question_at(transcript: list[dict[str, Any]], ms: int) -> int | None:
    """The question on screen at a moment: the interviewer's last turn before it."""
    turn = None
    for t in transcript or []:
        at = _ms(t.get("at"))
        if t.get("speaker") == "interviewer" and at is not None and at <= ms:
            turn = t.get("turn")
    return turn


def _away_spans(room_events: list[dict[str, Any]], end_ms: int) -> list[tuple[int, int, bool]]:
    """Stretches when the page was hidden or the window wasn't focused: (from, to, still away at the end)."""
    spans, hidden, blurred, since = [], False, False, None
    for e in room_events:
        if e.get("type") != "focus":
            continue
        was = hidden or blurred
        state = e.get("state")
        if state == "hidden":
            hidden = True
        elif state == "visible":
            hidden = False
        elif state == "blur":
            blurred = True
        elif state == "focus":                   # a focused window is a visible one too
            blurred = hidden = False
        if not was and (hidden or blurred):
            since = e["at_ms"]
        elif was and not (hidden or blurred):
            spans.append((since, e["at_ms"], False))
            since = None
    if since is not None:
        spans.append((since, max(since, end_ms), True))
    return spans


def _away(room_events, stages, transcript, end_ms, live) -> list[dict[str, Any]]:
    by_stage: dict[str, list[tuple[int, int, bool]]] = {}
    for a, b, open_ in _away_spans(room_events, end_ms):
        for stage in stages:                     # an absence across a stage change counts in each stage
            x, y = max(a, stage["from"]), min(b, stage["to"])
            if y - x >= AWAY_MIN_MS:
                by_stage.setdefault(stage["type"], []).append((x, y, open_ and y == b))
    flags = []
    for stage in stages:
        spans = by_stage.get(stage["type"]) or []
        total = sum(b - a for a, b, _ in spans)
        longest = max((b - a for a, b, _ in spans), default=0)
        if total < AWAY_FLAG_MS:
            continue
        severity = "medium" if longest >= AWAY_LONG_MS or total >= AWAY_TOTAL_MS else "low"
        coding = stage["type"] in WORK_TYPES
        items = [{"at_ms": a, "ms": b - a, "text": f"{duration(b - a)} away" + (" so far" if open_ and live else ""),
                  **({} if coding else {"turn": _question_at(transcript, a)})} for a, b, open_ in spans]
        flags.append({"id": f"away-{stage['type']}", "type": "away", "severity": severity, "stage": stage["type"],
                      "title": f"Left the interview window during {stage['label']}",
                      "summary": f"{_times(len(spans)).capitalize()}, {duration(total)} in all; the longest {duration(longest)}",
                      "detail": "The page only knows it was hidden or lost focus, not what they did meanwhile.",
                      "items": items, "count": len(spans)})
    return flags


def _fullscreen(room_events, stages) -> tuple[list[dict[str, Any]], str | None]:
    """Spans out of full screen in the coding stages (from the start of the first to the end of the last),
    after they first entered it; and how full screen went."""
    work = [s for s in stages if s["type"] in WORK_TYPES]
    if not work:
        return [], None
    fix = {"from": work[0]["from"], "to": work[-1]["to"]}
    states = [(e["at_ms"], e["state"]) for e in room_events
              if e.get("type") == "fullscreen" and fix["from"] - 5_000 <= e["at_ms"] <= fix["to"]]
    if not states:
        return [], "not recorded"
    seen = {s for _, s in states}
    if "on" not in seen:
        return [], "refused" if "refused" in seen else "unavailable" if "unavailable" in seen else "never"
    spans, off, entered = [], None, False
    for at, s in states:
        if s == "on":
            if off is not None:
                spans.append((off, at))
            entered, off = True, None
        elif s == "off" and entered and off is None:
            off = at
    if off is not None:
        spans.append((off, fix["to"]))
    spans = [(a, b) for a, b in spans if b - a >= FULLSCREEN_MIN_MS]
    if not spans:
        return [], "used"
    total = sum(b - a for a, b in spans)
    return [{"id": "fullscreen", "type": "fullscreen", "severity": "medium" if total >= FULLSCREEN_MEDIUM_MS else "low",
             "stage": _stage_at(work, spans[0][0]), "title": "Left full screen during the coding exercise",
             "summary": f"{_times(len(spans)).capitalize()}, {duration(total)} out of full screen in all",
             "detail": "The workspace was covered until they returned; the timer kept running.",
             "items": [{"at_ms": a, "ms": b - a, "text": f"{duration(b - a)} out of full screen"} for a, b in spans],
             "count": len(spans)}], "used"


def _screen(room_events, end_ms) -> tuple[list[dict[str, Any]], str]:
    readings = [(e["at_ms"], e.get("extended")) for e in room_events if e.get("type") == "screen"]
    if not readings:
        return [], "not recorded"
    if all(x is None for _, x in readings):
        return [], "unsupported"
    spans, since = [], None
    for at, x in readings:
        if x is True and since is None:
            since = at
        elif x is False and since is not None:
            spans.append((since, at))
            since = None
    if since is not None:
        spans.append((since, max(since, end_ms)))
    if not spans:
        return [], "checked"
    first = readings[0][0]
    return [{"id": "screen", "type": "screen", "severity": "medium", "stage": None,
             "title": "A second screen was connected",
             "summary": "Their browser reported a display extended to a second screen"
                        + (" from the start" if spans[0][0] <= first else ""),
             "detail": "It can't tell what was on it.",
             "items": [{"at_ms": a, "ms": b - a, "text": f"{duration(b - a)} with a second screen"} for a, b in spans],
             "count": len(spans)}], "checked"


def _editor(ws: dict[str, list[dict[str, Any]]] | None, stages: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    if not ws:
        return []
    work = [s for s in stages or [] if s["type"] in WORK_TYPES]
    flags = []
    outside = [p for p in ws["pastes"] if p["source"] == "outside" and p["chars"] >= PASTE_MIN_CHARS]
    if outside:
        big = max(outside, key=lambda p: p["chars"])
        severity = "medium" if any(p["chars"] >= PASTE_FLAG_CHARS or p["lines"] >= PASTE_FLAG_LINES for p in outside) else "low"
        flags.append({"id": "paste", "type": "paste", "severity": severity, "stage": _stage_at(work, outside[0]["at_ms"]),
                      "title": "Pasted text from outside the workspace",
                      "summary": f"{_n(len(outside), 'paste')}, {sum(p['chars'] for p in outside)} characters in all; the largest "
                                 f"{_n(big['lines'], 'line')} into {big['path']}",
                      "detail": "The text matched nothing in their files, the starting code, the tickets or the assistant's replies.",
                      "items": [{"at_ms": p["at_ms"], "file": p["path"],
                                 "text": f"{_n(p['lines'], 'line')} ({p['chars']} characters) into {p['path']}"} for p in outside],
                      "count": len(outside)})
    appeared, bursts = ws["appeared"], ws["bursts"]
    if appeared or bursts:
        parts = ([f"{_n(len(appeared), 'insert')} of text from outside with no typing or paste"] if appeared else []) + \
                ([f"{_n(len(bursts), 'burst')} of typing faster than people type (15+ characters a second)"] if bursts else [])
        items = [{"at_ms": a["at_ms"], "file": a["path"], "text": f"{a['chars']} characters appeared at once in {a['path']}"} for a in appeared] + \
                [{"at_ms": b["at_ms"], "file": b["path"], "ms": b["to_ms"] - b["at_ms"],
                  "text": f"{b['chars']} characters typed in {duration(max(1000, b['to_ms'] - b['at_ms']))} in {b['path']}"} for b in bursts]
        first = min([a["at_ms"] for a in appeared] + [b["at_ms"] for b in bursts])
        flags.append({"id": "typing", "type": "typing", "severity": "medium", "stage": _stage_at(work, first),
                      "title": "Text that arrived faster than typing",
                      "summary": "; ".join(parts)[:1].upper() + "; ".join(parts)[1:],
                      "detail": "Auto-typing tools and text dragged in from elsewhere look like this.",
                      "items": sorted(items, key=lambda i: i["at_ms"]), "count": len(items)})
    return flags


def _typed(transcript: list[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], int]:
    """Text pasted into typed answers from outside the interview (the same sizes as in the editor); and how
    many answers were typed. Typing an answer is never a concern in itself."""
    typed = [t for t in transcript or [] if t.get("speaker") == "candidate" and t.get("mode") == "typed"]
    items, stages_seen = [], set()
    for t in typed:
        outside = [p for p in t.get("pastes") or [] if p.get("src") == "outside" and int(p.get("chars") or 0) >= PASTE_MIN_CHARS]
        if not outside:
            continue
        stages_seen.add(t.get("stage"))
        chars, lines = sum(int(p["chars"]) for p in outside), sum(int(p.get("lines") or 1) for p in outside)
        dropped = all(p.get("how") == "drop" for p in outside)
        items.append({"at_ms": _ms(t.get("at")), "turn": t.get("turn"), "answer": True, "chars": chars, "lines": lines,
                      "big": any(int(p["chars"]) >= PASTE_FLAG_CHARS or int(p.get("lines") or 1) >= PASTE_FLAG_LINES for p in outside),
                      "text": f"{chars} characters {'dropped' if dropped else 'pasted'} into the answer"
                              + (f" ({_n(len(outside), 'paste')})" if len(outside) > 1 else "")})
    if not items:
        return [], len(typed)
    total = sum(i["chars"] for i in items)
    flag = {"id": "typed-paste", "type": "paste", "severity": "medium" if any(i["big"] for i in items) else "low",
            "stage": next(iter(stages_seen)) if len(stages_seen) == 1 else None,
            "title": "Pasted text into typed answers",
            "summary": f"{_n(len(items), 'answer')} with text pasted from outside the interview, {total} characters in all",
            "detail": "Typing answers is fine; the pasted text matched neither the question nor their earlier answers. "
                      "Read the answer and compare it with the rest of the interview.",
            "items": [{k: v for k, v in i.items() if k not in ("chars", "lines", "big")} for i in items],
            "count": len(items)}
    return [flag], len(typed)


def _gap(detailed: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Work the tests rated strong that the Defend answers didn't explain (scoring.EXPLANATION_GAP apart)."""
    from app.services import scoring
    rows = [r for r in detailed or [] if str(r.get("competency_id") or "").startswith(scoring.CODING_PREFIX)]
    tests = [(r.get("parts") or {}).get("tests") for r in rows]
    best = max((t for t in tests if t is not None), default=None)
    items = []
    for r in rows:
        parts = r.get("parts") or {}
        d = parts.get("defend")
        t = parts.get("tests") if parts.get("tests") is not None else best
        if d is None or t is None or t < EXPLAINED_MIN or t - d < scoring.EXPLANATION_GAP:
            continue
        measured = "the tests measured" if parts.get("tests") is not None else "the tests' best rating was"
        items.append({"text": f"{r.get('name') or r['competency_id']}: {measured} {t:g}/4, the Defend answers {d:g}/4",
                      "section": "stage-defend"})
    if not items:
        return []
    return [{"id": "gap", "type": "gap", "severity": "high", "stage": "defend",
             "title": "Strong work they couldn't explain",
             "summary": "The tests rated their code well, but their answers about it in Defend didn't explain it",
             "detail": "This is the most telling signal: read the Defend answers and watch the replay.",
             "items": items, "count": len(items)}]


def build(*, flow: dict[str, Any] | None, transcript: list[dict[str, Any]] | None, room_events: list[dict[str, Any]],
          ws: dict[str, list[dict[str, Any]]] | None = None, detailed: list[dict[str, Any]] | None = None,
          end_ms: int | None = None) -> dict[str, Any]:
    """The flags and what was checked. `room_events`: the interview page's events (timeline order, server
    clock); `ws`: inserts() of the coding stage, if there was one; `detailed`: the evaluation's
    competencies, once it exists; `end_ms`: when the interview ended (None while it runs: now)."""
    live = end_ms is None
    end_ms = end_ms or int(_now().timestamp() * 1000)
    stages = _stages(flow, end_ms)
    away = _away(room_events, stages, transcript or [], end_ms, live)
    full, fullscreen = _fullscreen(room_events, stages)
    screen_flags, screen = _screen(room_events, end_ms)
    typed_flags, typed = _typed(transcript)
    flags = [*_gap(detailed), *away, *full, *screen_flags, *_editor(ws, stages), *typed_flags]
    for f in flags:
        f["more"] = max(0, len(f["items"]) - LISTED)
        f["items"] = f["items"][:LISTED]
        f["fingerprint"] = f"{f['severity']}:{f['count']}"
    flags.sort(key=lambda f: (-SEVERITY.index(f["severity"]), (f["items"][0].get("at_ms") or 0) if f["items"] else 0))
    focus_seen = any(e.get("type") == "focus" for e in room_events)
    return {"flags": flags, "checks": {
        "window": "recorded" if room_events else "not recorded",
        "fullscreen": fullscreen,
        "screen": screen,
        "editor": "checked" if ws is not None else None,
        "explanation": "checked" if detailed else None,
        "typed_answers": typed,
        "focus_events": focus_seen,
    }}


# ── reviewers ────────────────────────────────────────────────────────────────

def _reviews(room_id: str) -> dict[str, dict[str, Any]]:
    return {d["flag_id"]: d for d in doc_store.list_docs_with_prefix(REVIEWS, f"iv:{room_id}:") if d.get("flag_id")}


def _merge(flags: list[dict[str, Any]], reviews: dict[str, dict[str, Any]]) -> dict[str, Any]:
    for f in flags:
        r = reviews.get(f["id"])
        stale = bool(r) and r.get("fingerprint") != f["fingerprint"]
        f["review"] = {**{k: r.get(k) for k in ("decision", "note", "by", "at")}, "stale": stale} if r else None
        f["status"] = r["decision"] if r and not stale else "open"
    open_ = [f for f in flags if f["status"] == "open" and f["severity"] != "low"]
    return {"open": len(open_), "open_low": sum(1 for f in flags if f["status"] == "open" and f["severity"] == "low"),
            "confirmed": sum(1 for f in flags if f["status"] == "confirmed"), "needs_review": bool(open_)}


async def report(room_id: str) -> dict[str, Any]:
    """The integrity panel: every flag with its reviewer's decision, what was checked, and whether the
    report still needs a person's review. Works while the interview runs (for observers) and after."""
    from app.services.database import db
    from app.workspace import assistant
    row = await _row(room_id)
    meta = row.get("metadata") or {}
    session = meta.get("session") or {}
    live = session.get("state") == "ACTIVE"
    end_ms = None if live else _ms(session.get("ended_at")) or _ms(row.get("ended_at"))
    room_events = events.timeline("iv", room_id, collection=EVENTS)["events"]
    fix = session.get("fix")
    ws = None
    if fix:
        try:
            start, tickets = coding_inputs(fix)
            ws = inserts(start, events.timeline("iv", room_id)["events"], tickets=tickets,
                         assistant=assistant_texts(assistant.exchanges(("iv", room_id))))
        except Exception:                        # a task no longer in the bank: the editor can't be checked
            ws = None
    detailed = None
    if meta.get("evaluation_status") == "complete" and row.get("interview_id"):
        cards = await db.query("scorecards", interview_id=row["interview_id"])
        detailed = (cards[0].get("detailed_competencies") if cards else None) or None
    out = build(flow=session.get("stages"), transcript=session.get("transcript"), room_events=room_events,
                ws=ws, detailed=detailed, end_ms=end_ms)
    summary = _merge(out["flags"], _reviews(room_id))
    began = next((_ms(s.get("started_at")) for s in (session.get("stages") or {}).get("stages") or []
                  if s.get("type") in WORK_TYPES and s.get("started_at")), None)
    return {**out, "summary": summary, "live": live, "fix_began_ms": began,
            "rules": {"away_flag_s": AWAY_FLAG_MS // 1000, "away_long_s": AWAY_LONG_MS // 1000,
                      "paste_min_chars": PASTE_MIN_CHARS, "paste_flag_chars": PASTE_FLAG_CHARS,
                      "burst_chars_per_s": BURST_CHARS * 1000 // BURST_WINDOW_MS}}


async def review(room_id: str, flag_id: str, decision: str, note: str, user: dict[str, Any]) -> dict[str, Any]:
    """A reviewer's decision on a flag: "cleared" (not a concern), "confirmed" (a concern), or "open"
    (take the decision back). Returns the report as it now stands."""
    rep = await report(room_id)
    flag = next((f for f in rep["flags"] if f["id"] == flag_id), None)
    if flag is None:
        raise IntegrityError(404, "That flag isn't on this interview.")
    doc_id = f"iv:{room_id}:{flag_id}"
    if decision == "open":
        doc_store.delete_doc(REVIEWS, doc_id)
    elif decision in DECISIONS:
        doc_store.put_doc(REVIEWS, doc_id, {
            "id": doc_id, "flag_id": flag_id, "decision": decision, "note": (note or "").strip()[:500],
            "fingerprint": flag["fingerprint"], "at": _now().isoformat(),
            "by": {"name": user.get("name") or "A reviewer", "role": user.get("role")}})
    else:
        raise IntegrityError(422, "Unknown decision.")
    rep["summary"] = _merge(rep["flags"], _reviews(room_id))
    return rep
