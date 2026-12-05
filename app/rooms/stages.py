"""Stage engine: an interview as a sequence of timed stages (Talk → Read → Fix → Build → Defend → Close).

Pure, deterministic Python: no LLM, no I/O. Every function takes the current time, and the whole
state is one JSON-friendly dict kept in ``interview_rooms.metadata["session"]["stages"]``, so any
server instance can continue an interview after a refresh, a dropped connection or a restart.

Rules (docs/INTERVIEW_V2_PLAN.md §4, "Stage rules"):
  - Each stage has a time budget, an AI policy, the competencies it feeds and its required items.
  - A stage ends when its required items are done, when the candidate says they're done, or when
    its time runs out.
  - Unused time rolls over into the next stage, and the interview's total time is capped: when a
    stage starts it gets whatever time is left minus the budgets of the stages still to come.
  - Work stages (Fix, Build) are ladders: item 2 unlocks when item 1 is done or its time box ends,
    and how far the candidate gets is recorded.
  - Every transition is logged with its reason.
  - A candidate's extra time (an accommodation) multiplies every budget, so the time boxes too;
    ``minutes_of()`` still gives the minutes without it, which is what the questions are planned for.

Conversation stages (Talk, Read, Defend, Close) are advanced by the interview engine at turn boundaries,
so an answer is never cut off mid-sentence; work stages are advanced here, by ``tick()``. Read is a
conversation about code the candidate can see: its "items" are how many questions it asks.

A template is configuration, not code: a list of stages with their minutes. A template can only be
scheduled once this deployment has every capability its stages need (see ``CAPABILITIES``).
"""
from __future__ import annotations

import datetime as dt
from typing import Any

VERSION = 1
DEFAULT_TEMPLATE = "qa"
DEFAULT_MINUTES = 30
MIN_STAGE_SEC = 60            # a stage that starts late still gets at least this long (or its budget, if shorter)
FLEX_FIXED_SHARE = 0.15       # in a flexible-length template, fixed stages take at most this share of the time
MAX_TIME_FACTOR = 2.0         # the most extra time an accommodation gives: double (app/rooms/accommodations.py)

AI_POLICIES = {
    "off": "No assistant",
    "explain": "Assistant explains, never writes code",
    "pair": "Assistant may propose changes the candidate reviews",
    "agent": "Assistant may edit files and run visible tests",
}
# What a recruiter can choose for an interview's work stages (the agent mode isn't built). The choice
# can only make a stage stricter: the Read stage stays without AI, as the baseline of what the
# candidate does alone.
CHOOSABLE_AI_POLICIES = ("pair", "explain", "off")
_POLICY_RANK = {p: i for i, p in enumerate(AI_POLICIES)}

# mode: "conversation" stages are run turn by turn by the interview engine; "work" stages are
# item ladders in the coding workspace. `needs` are the capabilities a stage requires.
STAGE_TYPES: dict[str, dict[str, Any]] = {
    "talk": {"label": "Talk", "candidate_label": "Your experience", "mode": "conversation", "ai_policy": "off",
             "scored": True, "needs": ()},
    "read": {"label": "Read", "candidate_label": "Read the code", "mode": "conversation", "ai_policy": "off",
             "scored": True, "needs": ("read_tasks",)},
    "fix": {"label": "Fix", "candidate_label": "Fix a bug", "mode": "work", "ai_policy": "pair",
            "scored": True, "needs": ("workspace",)},
    "build": {"label": "Build", "candidate_label": "Build a feature", "mode": "work", "ai_policy": "pair",
              "scored": True, "needs": ("workspace", "build_tasks")},
    "defend": {"label": "Defend", "candidate_label": "Walk us through your work", "mode": "conversation",
               "ai_policy": "off", "scored": True, "needs": ("workspace", "probe_planner")},
    "close": {"label": "Close", "candidate_label": "Your questions", "mode": "conversation", "ai_policy": "off",
              "scored": False, "needs": ()},
}

# What this build can run: the coding workspace (build items 6–8), the Defend probe planner (item 12), and
# the Read stage's questions and the Build stage's feature tickets (item 17). Whether a sandbox runner is
# configured, and whether the format's task has enough validated bugs, features and questions, is checked
# when scheduling.
CAPABILITIES: frozenset[str] = frozenset({"workspace", "probe_planner", "read_tasks", "build_tasks"})
CAPABILITY_NAMES = {"workspace": "the coding workspace", "probe_planner": "the Defend stage",
                    "read_tasks": "the Read stage", "build_tasks": "the Build stage", "sandbox": "Vercel Sandbox"}

# minutes=None: the template fits any scheduled length, and its one stage without minutes takes the rest.
TEMPLATES: dict[str, dict[str, Any]] = {
    "qa": {
        "name": "Q&A interview",
        "summary": "The interview kit's questions by voice, then time for the candidate's own questions.",
        "minutes": None, "recommended_for": "Any round",
        "stages": [{"type": "talk"}, {"type": "close", "minutes": 2}],
    },
    "screen_30": {
        "name": "Screen · 30 min",
        "summary": "Kit questions, a ladder of bug tickets in a small real codebase with the AI assistant, then "
                   "questions about their own fix, then the candidate's questions.",
        "minutes": 30, "recommended_for": "First round", "task": "py-fastapi-orders",
        "stages": [{"type": "talk", "minutes": 7}, {"type": "fix", "minutes": 15, "items": 3},
                   {"type": "defend", "minutes": 6}, {"type": "close", "minutes": 2}],
    },
    "standard_60": {
        "name": "Standard · 60 min",
        "summary": "Kit questions, reading the code, a bug-fix ladder, a small feature, then defending the work.",
        "minutes": 60, "recommended_for": "Final technical round", "task": "py-fastapi-orders",
        "stages": [{"type": "talk", "minutes": 10}, {"type": "read", "minutes": 6, "items": 2},
                   {"type": "fix", "minutes": 18, "items": 3}, {"type": "build", "minutes": 14, "items": 1},
                   {"type": "defend", "minutes": 9}, {"type": "close", "minutes": 3}],
    },
    # Interim coding formats from before Defend existed (build item 12), replaced by Screen 30 and Demo 15.
    # Retired: no longer offered or scheduled, but interviews already scheduled with them still run.
    "coding_30": {
        "name": "Coding screen · 30 min",
        "summary": "Kit questions, then a ladder of bug tickets in a small real codebase with the AI assistant, "
                   "then the candidate's questions. Defend arrives with a later build.",
        "minutes": 30, "recommended_for": "First round", "task": "py-fastapi-orders", "retired": "screen_30",
        "stages": [{"type": "talk", "minutes": 8}, {"type": "fix", "minutes": 19, "items": 3},
                   {"type": "close", "minutes": 3}],
    },
    "coding_15": {
        "name": "Coding demo · 15 min",
        "summary": "A short coding interview for presenting the format: a few questions and one bug ticket, "
                   "with the AI assistant.",
        "minutes": 15, "recommended_for": "Presentations", "task": "py-fastapi-orders", "retired": "demo_15",
        "stages": [{"type": "talk", "minutes": 3}, {"type": "fix", "minutes": 10, "items": 1},
                   {"type": "close", "minutes": 2}],
    },
    # Staff trying a task from the Coding tasks page; never scheduled.
    "practice": {
        "name": "Practice", "summary": "Try a coding task as a candidate would.", "minutes": 30, "internal": True,
        "stages": [{"type": "fix", "minutes": 30, "items": 3}],
    },
    "practice_build": {
        "name": "Practice · feature", "summary": "Try a coding task's feature as a candidate would.", "minutes": 15,
        "internal": True, "stages": [{"type": "build", "minutes": 15, "items": 1}],
    },
    "demo_15": {
        "name": "Demo · 15 min",
        "summary": "A short version of the screen, for presenting the format: a few kit questions, one bug ticket "
                   "with the AI assistant, then questions about the fix.",
        "minutes": 15, "recommended_for": "Presentations", "task": "py-fastapi-orders",
        "stages": [{"type": "talk", "minutes": 3}, {"type": "fix", "minutes": 7, "items": 1},
                   {"type": "defend", "minutes": 4}, {"type": "close", "minutes": 1}],
    },
}


# ── time helpers ─────────────────────────────────────────────────────────────

def _iso(d: dt.datetime) -> str:
    return d.isoformat()


def _parse(iso: str | None) -> dt.datetime | None:
    if not iso:
        return None
    d = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


parse_time = _parse                      # the plan's timestamps, for other modules


def _secs(a: dt.datetime, b: dt.datetime) -> int:
    return int(round((b - a).total_seconds()))


# ── templates ────────────────────────────────────────────────────────────────

def missing_capabilities(template_id: str) -> list[str]:
    t = TEMPLATES[template_id]
    needed = {need for spec in t["stages"] for need in STAGE_TYPES[spec["type"]]["needs"]}
    return sorted(needed - CAPABILITIES)


def is_available(template_id: str) -> bool:
    return template_id in TEMPLATES and not missing_capabilities(template_id)


def missing_text(missing: list[str]) -> str:
    """What a format is waiting for, in words: "the Read stage and the Build stage"."""
    names = [CAPABILITY_NAMES.get(m, m) for m in missing]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


def replaced_by(template_id: str) -> str | None:
    """A retired format's replacement (None for a format that's still offered)."""
    return (TEMPLATES.get(template_id) or {}).get("retired")


def stage_minutes(template_id: str, duration_min: int | None = None) -> list[tuple[str, int]]:
    """[(stage type, minutes)] for this template at this length (fixed templates ignore the length)."""
    t = TEMPLATES[template_id]
    total = int(t["minutes"] or duration_min or DEFAULT_MINUTES)
    specs = t["stages"]
    if t["minutes"] is not None:
        return [(s["type"], int(s["minutes"])) for s in specs]
    cap = max(1, int(total * FLEX_FIXED_SHARE))
    fixed = {i: min(int(s["minutes"]), cap) for i, s in enumerate(specs) if s.get("minutes")}
    rest = max(1, total - sum(fixed.values()))
    return [(s["type"], fixed.get(i, rest)) for i, s in enumerate(specs)]


def has_assistant(template_id: str) -> bool:
    """Whether any of the template's stages can have the AI assistant (so its mode can be chosen)."""
    return any(STAGE_TYPES[spec["type"]]["mode"] == "work"
               and (spec.get("ai_policy") or STAGE_TYPES[spec["type"]]["ai_policy"]) != "off"
               for spec in TEMPLATES[template_id]["stages"])


def stage_policy(default: str, chosen: str | None) -> str:
    """A work stage's assistant mode: the one chosen when scheduling, when it's stricter than the stage's own."""
    if not chosen or _POLICY_RANK.get(chosen, 99) > _POLICY_RANK.get(default, 0):
        return default
    return chosen


def work_items(template_id: str) -> int:
    """How many tickets the template's work stages hand out (0: a format without the coding workspace)."""
    return sum(int(spec.get("items") or 1) for spec in TEMPLATES[template_id]["stages"]
               if STAGE_TYPES[spec["type"]]["mode"] == "work")


def items_of(template_id: str, stage_type: str) -> int:
    """How many items the template's stages of this type have: bug tickets (Fix), features (Build),
    questions (Read)."""
    return sum(int(spec.get("items") or 1) for spec in TEMPLATES[template_id]["stages"]
               if spec["type"] == stage_type)


def uses_task(template_id: str) -> bool:
    """Whether the format uses a coding task: its workspace, or code shown in the Read stage."""
    return any(spec["type"] in ("read", "fix", "build") for spec in TEMPLATES[template_id]["stages"])


def resolve(template_id: str | None) -> str:
    """The template an interview will actually run: the one asked for, if this deployment can run it."""
    wanted = template_id or DEFAULT_TEMPLATE
    return wanted if is_available(wanted) else DEFAULT_TEMPLATE


def planned(template_id: str | None, duration_min: int | None, ai_policy: str | None = None,
            time_factor: float = 1.0) -> list[dict[str, Any]]:
    """The stages an interview will have, before it starts (for the lobby and observers)."""
    return timeline(build(resolve(template_id), duration_min, ai_policy, time_factor))


def duration_of(template_id: str, requested_min: int | None) -> int:
    """The interview length: a fixed template's own minutes, otherwise what was requested."""
    t = TEMPLATES.get(template_id) or TEMPLATES[DEFAULT_TEMPLATE]
    return int(t["minutes"] or requested_min or DEFAULT_MINUTES)


def catalog(duration_min: int | None = None) -> list[dict[str, Any]]:
    """Every template, for the scheduling screen: what it contains and whether it can run yet."""
    out = []
    for tid, t in TEMPLATES.items():
        if t.get("internal") or t.get("retired"):
            continue
        out.append({
            "id": tid, "name": t["name"], "summary": t["summary"], "recommended_for": t.get("recommended_for"),
            "minutes": t["minutes"], "flexible": t["minutes"] is None, "task": t.get("task"),
            "available": is_available(tid), "missing": missing_capabilities(tid),
            "waiting_for": missing_text(missing_capabilities(tid)) or None, "assistant": has_assistant(tid),
            "stages": [{"type": typ, "label": STAGE_TYPES[typ]["label"], "minutes": m,
                        "ai_policy": spec.get("ai_policy") or STAGE_TYPES[typ]["ai_policy"],
                        "scored": STAGE_TYPES[typ]["scored"]}
                       for spec, (typ, m) in zip(t["stages"], stage_minutes(tid, duration_min))],
        })
    return out


# ── building and starting ───────────────────────────────────────────────────

def build(template_id: str, duration_min: int | None = None, ai_policy: str | None = None,
          time_factor: float = 1.0) -> dict[str, Any]:
    """The stage plan for one interview (not started yet). `ai_policy` is the assistant mode chosen when
    the interview was scheduled; it applies to the work stages it makes stricter (stage_policy).
    `time_factor` is the candidate's extra time (app/rooms/accommodations.py): every stage's clock, and so
    each ticket's time box, runs that much longer."""
    if template_id not in TEMPLATES:
        raise ValueError(f"Unknown interview format: {template_id}")
    if ai_policy is not None and ai_policy not in CHOOSABLE_AI_POLICIES:
        raise ValueError(f"Unknown assistant mode: {ai_policy}")
    time_factor = float(time_factor or 1)
    if not 1 <= time_factor <= MAX_TIME_FACTOR:
        raise ValueError(f"Extra time must be between 1 and {MAX_TIME_FACTOR:g} times the format's length.")
    t = TEMPLATES[template_id]
    specs = t["stages"]
    seen: dict[str, int] = {}
    stages = []
    for spec, (typ, minutes) in zip(specs, stage_minutes(template_id, duration_min)):
        seen[typ] = seen.get(typ, 0) + 1
        sid = typ if seen[typ] == 1 else f"{typ}-{seen[typ]}"
        kind = STAGE_TYPES[typ]
        stage: dict[str, Any] = {
            "id": sid, "type": typ, "label": kind["label"], "candidate_label": kind["candidate_label"],
            "mode": kind["mode"], "ai_policy": spec.get("ai_policy") or kind["ai_policy"], "scored": kind["scored"],
            "budget_s": int(round(minutes * 60 * time_factor)), "status": "pending", "started_at": None, "deadline": None,
            "ended_at": None, "end_reason": None, "carry_s": 0,
        }
        if kind["mode"] == "work":
            stage["ai_policy"] = stage_policy(stage["ai_policy"], ai_policy)
            n = max(1, int(spec.get("items") or 1))
            stage["items"] = [{"id": f"{sid}-{k}", "status": "locked"} for k in range(1, n + 1)]
            stage["item_s"] = max(MIN_STAGE_SEC, stage["budget_s"] // n)
        elif spec.get("items"):
            stage["questions"] = max(1, int(spec["items"]))         # Read: how many questions it asks
        stages.append(stage)
    return {"version": VERSION, "template": template_id, "name": t["name"],
            "total_s": sum(s["budget_s"] for s in stages), "started_at": None, "deadline": None,
            "index": -1, "stages": stages, "log": [], **({"time_factor": time_factor} if time_factor > 1 else {})}


def _log(state: dict[str, Any], at: dt.datetime, event: str, stage: dict[str, Any] | None = None, **data: Any) -> None:
    entry = {"at": _iso(at), "event": event}
    if stage is not None:
        entry["stage"] = stage["id"]
    entry.update({k: v for k, v in data.items() if v is not None})
    state["log"].append(entry)


def begin(state: dict[str, Any], now: dt.datetime) -> dict[str, Any]:
    """Start the interview's clock and its first stage."""
    if state["index"] >= 0:
        return state
    state["started_at"] = _iso(now)
    state["deadline"] = _iso(now + dt.timedelta(seconds=state["total_s"]))
    _log(state, now, "interview_started", template=state["template"])
    _enter(state, 0, now)
    return state


def _enter(state: dict[str, Any], i: int, now: dt.datetime) -> None:
    stage = state["stages"][i]
    overall = _parse(state["deadline"])
    still_to_come = sum(s["budget_s"] for s in state["stages"][i + 1:])
    allotted = _secs(now, overall) - still_to_come            # time saved earlier rolls over into this stage
    seconds = max(min(stage["budget_s"], MIN_STAGE_SEC), allotted)
    deadline = min(now + dt.timedelta(seconds=seconds), overall)
    stage.update(status="active", started_at=_iso(now), deadline=_iso(deadline), carry_s=allotted - stage["budget_s"])
    state["index"] = i
    _log(state, now, "stage_started", stage, carry_s=stage["carry_s"] or None)
    if stage["mode"] == "work":
        _unlock_next(state, stage, now)


# ── reading the state ────────────────────────────────────────────────────────

def current(state: dict[str, Any] | None) -> dict[str, Any] | None:
    if not state:
        return None
    i = state.get("index", -1)
    return state["stages"][i] if 0 <= i < len(state["stages"]) else None


def finished(state: dict[str, Any] | None) -> bool:
    return bool(state) and state.get("index", -1) >= len(state["stages"])


def time_left(state: dict[str, Any] | None, now: dt.datetime) -> int | None:
    """Seconds left in the current stage."""
    stage = current(state)
    deadline = _parse(stage.get("deadline")) if stage else None
    return max(0, _secs(now, deadline)) if deadline else None


def total_left(state: dict[str, Any] | None, now: dt.datetime) -> int | None:
    deadline = _parse((state or {}).get("deadline"))
    return max(0, _secs(now, deadline)) if deadline else None


def minutes_of(state: dict[str, Any], stage_type: str) -> int:
    """Planned minutes of all stages of this type (e.g. how long the Talk part is), without the candidate's
    extra time: what the questions are planned for. Extra time gives more time for the same questions."""
    seconds = sum(s["budget_s"] for s in state["stages"] if s["type"] == stage_type)
    return int(seconds / float(state.get("time_factor") or 1)) // 60


def has_stage(state: dict[str, Any] | None, stage_type: str) -> bool:
    return any(s["type"] == stage_type for s in (state or {}).get("stages") or [])


# ── transitions ──────────────────────────────────────────────────────────────

def complete(state: dict[str, Any], now: dt.datetime, reason: str) -> dict[str, Any] | None:
    """End the current stage and start the next one. Returns the new current stage, or None when
    the last stage has ended. Reasons: required_done, candidate_done, time_up, not_available."""
    stage = current(state)
    if stage is None:
        return None
    _end_stage(state, stage, now, reason)
    i = state["index"] + 1
    if i < len(state["stages"]):
        _enter(state, i, now)
        return state["stages"][i]
    state["index"] = len(state["stages"])
    return None


def candidate_done(state: dict[str, Any], now: dt.datetime) -> dict[str, Any] | None:
    """The candidate says they're done with this stage (e.g. "I'm done with the bugs")."""
    return complete(state, now, "candidate_done")


def end(state: dict[str, Any], now: dt.datetime, reason: str) -> None:
    """The interview ended (completed, ended early, time up or abandoned): close every open stage."""
    if finished(state) or state.get("index", -1) < 0:
        if state.get("index", -1) < 0:
            for s in state["stages"]:
                s["status"] = "skipped"
            state["index"] = len(state["stages"])
        return
    stage = current(state)
    _end_stage(state, stage, now, reason)
    for s in state["stages"][state["index"] + 1:]:
        s.update(status="skipped", end_reason=reason)
    state["index"] = len(state["stages"])
    _log(state, now, "interview_ended", reason=reason)


def _end_stage(state: dict[str, Any], stage: dict[str, Any], now: dt.datetime, reason: str) -> None:
    deadline = _parse(stage.get("deadline"))
    stage.update(status="done", ended_at=_iso(now), end_reason=reason)
    for item in stage.get("items") or []:
        if item["status"] == "active":
            item.update(status="timed_out" if reason == "time_up" else "skipped", ended_at=_iso(now))
        elif item["status"] == "locked":
            item["status"] = "not_reached"
    early = _secs(now, deadline) if deadline else 0
    _log(state, now, "stage_ended", stage, reason=reason, unused_s=early if early > 0 else None)


# ── work stages: item ladders ────────────────────────────────────────────────

def _unlock_next(state: dict[str, Any], stage: dict[str, Any], now: dt.datetime) -> dict[str, Any] | None:
    items = stage.get("items") or []
    nxt = next((it for it in items if it["status"] == "locked"), None)
    if nxt is None:
        return None
    stage_deadline = _parse(stage["deadline"])
    is_last = nxt is items[-1]
    box = stage_deadline if is_last else min(now + dt.timedelta(seconds=stage["item_s"]), stage_deadline)
    nxt.update(status="active", unlocked_at=_iso(now), deadline=_iso(box))
    _log(state, now, "item_unlocked", stage, item=nxt["id"])
    return nxt


def item_done(state: dict[str, Any], now: dt.datetime, item_id: str) -> dict[str, Any] | None:
    """A work item was completed (e.g. a bug's hidden tests pass): unlock the next one, and end the
    stage when nothing is left. Returns the current stage afterwards (None when the interview is over)."""
    stage = current(state)
    if stage is None or stage["mode"] != "work":
        raise ValueError("No work stage is active.")
    item = next((it for it in stage["items"] if it["id"] == item_id), None)
    if item is None or item["status"] != "active":
        raise ValueError(f"Item {item_id} isn't the active item.")
    item.update(status="done", ended_at=_iso(now))
    _log(state, now, "item_done", stage, item=item_id)
    if _unlock_next(state, stage, now) is None:
        return complete(state, now, "required_done")
    return stage


def tick(state: dict[str, Any] | None, now: dt.datetime) -> list[dict[str, Any]]:
    """Apply timers: end work items whose time box ran out (unlocking the next) and work stages whose
    time ran out (starting the next stage at the moment it should have started). Returns the log
    entries this added. Conversation stages are left to the interview engine."""
    if not state or state.get("index", -1) < 0:
        return []
    before = len(state["log"])
    while True:
        stage = current(state)
        if stage is None or stage["mode"] != "work":
            break
        deadline = _parse(stage["deadline"])
        moved = False
        for item in stage["items"]:
            box = _parse(item.get("deadline"))
            if item["status"] == "active" and box and box <= now and box < deadline:
                item.update(status="timed_out", ended_at=_iso(box))
                _log(state, box, "item_timed_out", stage, item=item["id"])
                _unlock_next(state, stage, box)
                moved = True
                break
        if moved:
            continue
        if deadline <= now:
            complete(state, deadline, "time_up")
            continue
        break
    return state["log"][before:]


# ── views ────────────────────────────────────────────────────────────────────

def timeline(state: dict[str, Any] | None, now: dt.datetime | None = None) -> list[dict[str, Any]]:
    """The stages as the candidate, observers and the report show them."""
    out = []
    for s in (state or {}).get("stages") or []:
        started, ended = _parse(s.get("started_at")), _parse(s.get("ended_at"))
        view = {k: s.get(k) for k in ("id", "type", "label", "candidate_label", "ai_policy", "scored", "status",
                                     "started_at", "ended_at", "end_reason", "carry_s")}
        view["minutes"] = s["budget_s"] // 60
        view["used_s"] = _secs(started, ended or now) if started and (ended or now) else None
        view["remaining_s"] = max(0, _secs(now, _parse(s["deadline"]))) if (now and s["status"] == "active"
                                                                           and s.get("deadline")) else None
        if s.get("items"):
            view["items"] = [{"id": it["id"], "status": it["status"]} for it in s["items"]]
        out.append(view)
    return out


def current_view(state: dict[str, Any] | None, now: dt.datetime) -> dict[str, Any] | None:
    stage = current(state)
    if stage is None:
        return None
    return {"id": stage["id"], "type": stage["type"], "label": stage["label"],
            "candidate_label": stage["candidate_label"], "ai_policy": stage["ai_policy"],
            "remaining_s": time_left(state, now), "position": state["index"] + 1, "of": len(state["stages"])}
