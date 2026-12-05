"""How the candidate worked in the coding stages (Fix, then Build), from their log, in plain code
(docs/INTERVIEW_V2_PLAN.md, §5.3 step 3): time per ticket and on the feature, every test run and
submission, how they tested, how they used the AI assistant, pastes and pauses.

Facts only, never a rating: the report shows them beside the ratings. Each one carries the moment it
happened (at_ms, on the replay's clock: milliseconds since the epoch on the server) so a reviewer can
open the replay at that moment.

  profile()   all of the above for the coding stages (None before the first has started)
"""
from __future__ import annotations

import re
from typing import Any

from app.rooms import stages
from app.workspace import tasks

PAUSE_MS = 120_000               # two minutes with nothing recorded counts as a pause
LISTED = 20                      # at most this many runs, pastes or pauses are listed
MATCH_MS = 10_000                # a run and its replay event are at most this far apart
# What counts as activity for pauses. Reading and scrolling aren't recorded, so a pause may be reading.
ACTIVITY = {"edit", "reload", "open", "create", "delete", "paste", "tests", "submit",
            "assistant", "hypothesis", "plan", "assistant_patch"}
WORK_TYPES = ("fix", "build")
_MODE_RANK = {"off": 0, "explain": 1}           # any other mode lets the assistant suggest changes
_TEST_NAME = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\(", re.M)


def _ms(iso: str | None) -> int | None:
    t = stages.parse_time(iso)
    return int(t.timestamp() * 1000) if t else None


def _minutes(span_ms: int | None) -> float | None:
    return round(span_ms / 60_000, 1) if span_ms is not None else None


def _runs(fix: dict[str, Any], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every test run and submission, with the names of the failing tests and the code at that moment
    (from the replay's matching event: the k-th run of a kind with the k-th event of that kind when the
    counts agree, else the nearest one)."""
    out = []
    for kind in ("tests", "submit"):
        runs = [r for r in fix.get("runs") or [] if r.get("kind") == kind]
        seen = [e for e in events if e.get("src") == "server" and e.get("type") == kind]
        for k, r in enumerate(runs):
            at = int(r["t"] * 1000) if r.get("t") else _ms(r.get("at"))
            if len(seen) == len(runs):
                e = seen[k]
            else:
                e = min(seen, key=lambda x: abs(x["at_ms"] - (at or 0)), default=None)
                e = e if e and at is not None and abs(e["at_ms"] - at) <= MATCH_MS else None
            row: dict[str, Any] = {"kind": kind, "at_ms": e["at_ms"] if e else at}
            if kind == "tests":
                row.update(passed=r.get("passed"), failed=r.get("failed"), total=r.get("total"),
                           timed_out=bool(r.get("timed_out")), failing=list((e or {}).get("failing") or []))
            elif r.get("feature") is not None:
                row.update(feature=r.get("feature"), accepted=bool(r.get("accepted")), checks=r.get("checks"),
                           of=r.get("of"), regressions=r.get("regressions") or 0, started=r.get("started", True))
            else:
                row.update(ticket=r.get("ticket"), fixed=bool(r.get("fixed")), bug_fixed=r.get("bug_fixed"),
                           regressions=r.get("regressions") or 0, started=r.get("started", True))
            row["snapshot"] = {k2: (e or {}).get(k2) for k2 in ("changed", "added", "deleted", "files")} if e and "files" in e else None
            out.append(row)
    return sorted(out, key=lambda r: r["at_ms"] or 0)


def _tickets(fix: dict[str, Any], stage: dict[str, Any], runs: list[dict[str, Any]], ended: int | None) -> list[dict[str, Any]]:
    items = {it["id"]: it for it in stage.get("items") or []}
    out = []
    for n, t in enumerate(fix.get("tickets") or [], start=1):
        item = items.get(t["item"]) or {}
        status = item.get("status") or "locked"
        if status in ("locked", "not_reached"):
            out.append({"n": n, "title": tasks.ticket(fix["task_id"], t["bug"])["title"], "status": "not_reached"})
            continue
        opened, closed = _ms(item.get("unlocked_at")), _ms(item.get("ended_at")) or ended
        inside = [r for r in runs if r["kind"] == "tests" and opened is not None and r["at_ms"] is not None
                  and opened <= r["at_ms"] <= (closed or r["at_ms"])]
        submits = [r for r in runs if r["kind"] == "submit" and r.get("ticket") == n]
        out.append({"n": n, "title": tasks.ticket(fix["task_id"], t["bug"])["title"], "status": status,
                    "fixed": status == "done", "opened_ms": opened, "closed_ms": closed,
                    "minutes": _minutes(closed - opened) if opened is not None and closed is not None else None,
                    "test_runs": len(inside), "first_run_ms": inside[0]["at_ms"] if inside else None,
                    "submits": len(submits), "fixed_ms": next((r["at_ms"] for r in submits if r["fixed"]), None)})
    return out


def _feature(fix: dict[str, Any], flow: dict[str, Any], runs: list[dict[str, Any]], ended: int | None) -> dict[str, Any] | None:
    """The Build stage's feature: how long it was open, when they first wrote a plan, their test runs and
    submissions while it was open, and when it was accepted. None when they never got a feature."""
    f = fix.get("feature")
    if not f:
        return None
    item = next((it for s in flow.get("stages") or [] for it in s.get("items") or [] if it["id"] == f["item"]), {})
    try:
        title = tasks.feature_ticket(fix["task_id"], f["id"])["title"]
    except Exception:                                   # a task that's gone from the bank
        title = f["id"]
    status = item.get("status") or "locked"
    if status in ("locked", "not_reached"):
        return {"n": f["n"], "title": title, "status": "not_reached"}
    opened, closed = _ms(item.get("unlocked_at")), _ms(item.get("ended_at")) or ended
    inside = [r for r in runs if r["kind"] == "tests" and opened is not None and r["at_ms"] is not None
              and opened <= r["at_ms"] <= (closed or r["at_ms"])]
    submits = [r for r in runs if r["kind"] == "submit" and r.get("feature") == f["n"]]
    plans = f.get("plans") or []
    first_plan = _ms(plans[0].get("at")) if plans else None
    return {"n": f["n"], "title": title, "status": status, "accepted": status == "done", "opened_ms": opened,
            "closed_ms": closed, "minutes": _minutes(closed - opened) if opened is not None and closed is not None else None,
            "plans": len(plans), "first_plan_ms": first_plan,
            "first_plan_min": _minutes(first_plan - opened) if first_plan is not None and opened is not None else None,
            "test_runs": len(inside), "first_run_ms": inside[0]["at_ms"] if inside else None, "submits": len(submits),
            "accepted_ms": next((r["at_ms"] for r in submits if r["accepted"]), None)}


def _own_test_names(fix: dict[str, Any], snaps: list[dict[str, Any]]) -> dict[str, str]:
    """{test name: file} of the tests they wrote: in test files they added, and new tests in test files
    they changed, from the code captured at each run."""
    try:
        start = tasks.workspace_files(fix["task_id"], (fix.get("workspace") or {}).get("bugs") or [], require_validated=False)
    except Exception:                                   # a task that's gone from the bank
        start = {}
    names: dict[str, str] = {}
    for r in snaps:
        s = r["snapshot"]
        for path, text in (s.get("files") or {}).items():
            if not tasks.is_test_file(path):
                continue
            before = set(_TEST_NAME.findall(start.get(path) or "")) if path in start else set()
            for name in _TEST_NAME.findall(text or ""):
                if name not in before:
                    names.setdefault(name, path)
    return names


def _base(name: str) -> str:
    return name.split("[", 1)[0]


def _testing(fix: dict[str, Any], runs: list[dict[str, Any]], began: int | None) -> dict[str, Any]:
    """How they tested, from the code captured at each run: whether they ran the tests before changing
    anything, whether a test of their own failed and then passed (they reproduced the bug first), and
    whether their final code is what they last tested."""
    tests = [r for r in runs if r["kind"] == "tests"]
    snaps = [r for r in runs if r["snapshot"] is not None]
    final = fix.get("final") or {}
    out: dict[str, Any] = {
        "runs": len(tests), "submits": sum(1 for r in runs if r["kind"] == "submit" and r.get("feature") is None),
        "feature_submits": sum(1 for r in runs if r["kind"] == "submit" and r.get("feature") is not None),
        "first_run_ms": tests[0]["at_ms"] if tests else None,
        "first_run_min": _minutes(tests[0]["at_ms"] - began) if tests and began and tests[0]["at_ms"] else None,
        "before_changing": None, "reproduced": None, "final_tested": None,
    }
    if tests and tests[0]["snapshot"] is not None:
        s = tests[0]["snapshot"]
        out["before_changing"] = not (s.get("changed") or s.get("added") or s.get("deleted"))
    # A test of their own failing on one run, then passing on a later one while its file is still there.
    own = _own_test_names(fix, snaps)
    red = next((r for r in tests if {_base(n) for n in r.get("failing") or []} & set(own)), None)
    if red is not None:
        names = sorted({_base(n) for n in red["failing"]} & set(own))
        path = own[names[0]]
        green = next((r for r in tests if (r["at_ms"] or 0) > (red["at_ms"] or 0) and r.get("total") and not r.get("timed_out")
                      and not {_base(n) for n in r.get("failing") or []} & set(names)
                      and (r["snapshot"] is None or path in (r["snapshot"].get("files") or {}))), None)
        out["reproduced"] = {"tests": names, "path": path, "failed_ms": red["at_ms"], "passed_ms": green["at_ms"] if green else None}
    # Whether their final code is what they last ran: the code captured at the last run against the kept files.
    kept = final.get("files") or {}
    touched = bool(final.get("changed") or final.get("added") or final.get("deleted"))
    if not final or final.get("error") or not touched or (not kept and (final.get("changed") or final.get("added"))):
        pass                                            # nothing changed, or the final code wasn't kept: unknown
    elif not runs:
        out["final_tested"] = {"tested": False, "at_ms": None}
    elif snaps:
        s = snaps[-1]["snapshot"]
        same = all(sorted(s.get(k) or []) == sorted(final.get(k) or []) for k in ("changed", "added", "deleted")) \
            and (s.get("files") or {}) == kept
        out["final_tested"] = {"tested": same, "at_ms": snaps[-1]["at_ms"], "by": snaps[-1]["kind"]}
    return out


def _added_lines(patch: str) -> list[str]:
    from app.agents.probe_planner import hunks
    return [row[1:].strip() for h in hunks(patch) for row in h["lines"] if row.startswith("+") and row[1:].strip()]


def _assistant(fix: dict[str, Any], stage: dict[str, Any], runs: list[dict[str, Any]], events: list[dict[str, Any]],
               exchanges: list[dict[str, Any]]) -> dict[str, Any]:
    st = fix.get("assistant") or {}
    modes = [p.get("mode") for p in [*(st.get("earlier") or []), st.get("policy") or {}] if p.get("mode")]
    mode = max(modes or [stage.get("ai_policy") or "off"], key=lambda x: _MODE_RANK.get(x, 2))
    asked = {e.get("ref"): e["at_ms"] for e in events if e.get("type") == "assistant"}
    patches = [(ex, p) for ex in exchanges for p in ex.get("patches") or []]
    count = {s: sum(1 for _, p in patches if p.get("status") == s) for s in ("applied", "dismissed", "offered", "stale")}
    count["undecided"] = count.pop("offered")
    checks = [r for r in runs if r["at_ms"] is not None]
    applied = []
    decided = [e for e in events if e.get("type") == "assistant_patch" and e.get("action") == "applied"]
    for e in decided:
        after = next((r for r in checks if r["at_ms"] > e["at_ms"]), None)
        applied.append({"ref": e.get("ref"), "at_ms": e["at_ms"], "path": e.get("path"), "lines": e.get("lines"),
                        "checked_ms": after["at_ms"] if after else None, "checked_by": after["kind"] if after else None})
    added = _added_lines((fix.get("final") or {}).get("patch") or "")
    suggested = {line.strip() for _, p in patches if p.get("status") == "applied"
                 for line in str(p.get("replace") or "").splitlines() if line.strip()}
    hyps = [h for entries in (st.get("hypotheses") or {}).values() for h in entries]
    return {
        "mode": mode, "asked": len(exchanges),
        "first_ask_ms": min(asked.values()) if asked else (_ms(exchanges[0].get("at")) if exchanges else None),
        "hypotheses": len(hyps), "held_back": sum(1 for ex in exchanges if ex.get("withheld")),
        "suggested": len(patches), **count,
        "applied_changes": applied, "applied_checked": sum(1 for a in applied if a["checked_ms"]),
        "lines": {"from_assistant": sum(1 for line in added if line in suggested), "added": len(added)} if added else None,
        "exchanges": [{"ref": ex.get("label"), "at_ms": asked.get(ex.get("label")) or _ms(ex.get("at")), "ticket": ex.get("ticket"),
                       "stage": ex.get("stage") or "fix",
                       "message": " ".join(str(ex.get("message") or "").split())[:140]} for ex in exchanges][:LISTED],
    }


PASTE_SOURCES = ("outside", "assistant", "workspace")


def _pastes(events: list[dict[str, Any]], classified: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Pastes into the editor. `classified`: the same pastes with where each one's text came from
    (app/rooms/integrity.py inserts()): outside the workspace, the assistant's replies, or their own code."""
    if classified is not None:
        pastes = [{k: p.get(k) for k in ("at_ms", "path", "chars", "lines", "source")} for p in classified]
    else:
        pastes = [{"at_ms": e["at_ms"], "path": e.get("path"), "chars": int(e.get("chars") or 0), "lines": int(e.get("lines") or 0)}
                  for e in events if e.get("type") == "paste"]
    return {"count": len(pastes), "chars": sum(p["chars"] for p in pastes),
            "largest": max(pastes, key=lambda p: p["chars"], default=None), "items": pastes[:LISTED],
            "sources": {k: sum(1 for p in pastes if p.get("source") == k) for k in PASTE_SOURCES} if classified is not None else None}


def _hidden_spans(events: list[dict[str, Any]], end: int) -> list[tuple[int, int]]:
    spans, hidden = [], None
    for e in events:
        if e.get("type") != "focus":
            continue
        if e.get("state") == "hidden" and hidden is None:
            hidden = e["at_ms"]
        elif e.get("state") == "visible" and hidden is not None:
            spans.append((hidden, e["at_ms"]))
            hidden = None
    if hidden is not None:
        spans.append((hidden, end))
    return spans


def _pauses(events: list[dict[str, Any]], began: int, ended: int) -> dict[str, Any]:
    """Stretches of two minutes or more with nothing recorded (no edits, file opens, runs or assistant
    use), with how long the tab was hidden during each."""
    times = sorted(e["at_ms"] for e in events if e.get("type") in ACTIVITY and began <= e["at_ms"] <= ended)
    points = [began, *times, ended]
    hidden = _hidden_spans(events, ended)
    gaps = []
    for a, b in zip(points, points[1:]):
        if b - a >= PAUSE_MS:
            away = sum(max(0, min(b, h1) - max(a, h0)) for h0, h1 in hidden)
            gaps.append({"from_ms": a, "to_ms": b, "minutes": _minutes(b - a), "hidden_min": _minutes(away) if away else 0})
    return {"threshold_min": PAUSE_MS // 60_000, "count": len(gaps), "minutes": round(sum(g["minutes"] for g in gaps), 1),
            "gaps": sorted(gaps, key=lambda g: -g["minutes"])[:LISTED]}


def profile(fix: dict[str, Any] | None, flow: dict[str, Any] | None, events: list[dict[str, Any]],
            exchanges: list[dict[str, Any]] | None = None, pastes: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """How they worked in the coding stages, from the start of the first to the end of the last they
    reached. `events` is the replay's timeline (events.timeline()), `exchanges` the assistant's log
    (assistant.exchanges()) and `pastes` the pastes with where their text came from (app/rooms/integrity.py
    inserts())."""
    if not fix or not flow:
        return None
    work = [s for s in flow.get("stages") or [] if s["type"] in WORK_TYPES and s.get("started_at")
            and s.get("end_reason") != "not_available"]
    began = _ms(work[0].get("started_at")) if work else None
    if began is None:
        return None
    stage = next((s for s in flow.get("stages") or [] if s["type"] == "fix"), None) or work[0]
    times = [e["at_ms"] for e in events]
    ended = _ms(work[-1].get("ended_at")) or max([began, *times])
    runs = _runs(fix, events)
    return {
        "began_ms": began, "ended_ms": ended, "minutes": _minutes(ended - began), "stages": [s["type"] for s in work],
        "tickets": _tickets(fix, stage, runs, ended),
        "feature": _feature(fix, flow, runs, ended),
        "runs": [{k: v for k, v in r.items() if k != "snapshot"} for r in runs][:LISTED * 2],
        "testing": _testing(fix, runs, began),
        "assistant": _assistant(fix, stage, runs, events, exchanges or []),
        "pastes": _pastes(events, pastes),
        "pauses": _pauses(events, began, ended),
        "editor_events": sum(1 for e in events if e.get("src") == "client" and e.get("type") in ("edit", "reload")),
    }
