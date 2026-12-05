"""The coding workspace's stages (docs/INTERVIEW_V2_PLAN.md §4): Fix, a ladder of bug tickets, and
Build, a small feature ticket.

Shared by interviews (state in the room's session) and staff practice (state in the document store).
A "fix" record holds the workspace (service.py), which bug sits behind each ticket, the feature once
the Build stage starts, and a log of test runs and submissions. The stage clocks and the ladder itself
live in the stage plan (stages.py). When Build follows Fix it continues in the same workspace: the
candidate builds the feature on the code as they left it (the task's validation proves the feature's
checks don't depend on which bugs are still there).

    open_fix()    a box with every ticket's bug injected; the first ticket opens (or, for a workspace
                  that opens at Build, the feature)
    view()        what the candidate sees: tickets (customer text only), the feature, the clock, recent runs
    run_tests()   the visible tests, as often as needed (rate-limited)
    submit()      Fix: "I've fixed this ticket": the ticket's hidden tests run in a separate, fresh box.
                  When they pass and nothing else broke, the next ticket opens. Hidden test names
                  never leave the server; the candidate only learns fixed / not yet / broke something.
                  Build: the feature's acceptance tests run the same way, once the candidate has written
                  a plan; they learn how many checks pass, never which.
    plan()        Build: the candidate's short plan for the feature (every version is kept)
    done()        the candidate ends the stage early (in Fix, Build then starts)
    finish()      keep the final files and diff, then delete the box (however the last stage ended)
    staff_view()  for observers: the same, plus the bug behind each ticket and the feature's plans

The restricted AI assistant (assistant.py) runs through the same entry point, perform().
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import secrets
import time
from typing import Any

from app.rooms import stages
from app.workspace import assistant, service, tasks
from app.workspace.runner import SandboxError

MIN_TEST_INTERVAL_S = 3
MIN_SUBMIT_INTERVAL_S = 10
RUNS_SHOWN = 12
FINAL_FILES_LIMIT = 300_000            # bytes of changed files kept with the interview; beyond that, the diff only
EVENTS_GRACE_SEC = 600                 # the browser's last event batch may arrive a little after the stage ends
WORK_TYPES = ("fix", "build")          # the stages that run in the workspace
MIN_PLAN_CHARS = 15
MAX_PLAN_CHARS = 800


class FixError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def fix_stage(flow: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in (flow or {}).get("stages") or [] if s["type"] == "fix"), None)


def build_stage(flow: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in (flow or {}).get("stages") or [] if s["type"] == "build"), None)


def work_stage(flow: dict[str, Any] | None) -> dict[str, Any] | None:
    """The coding stage the workspace is in: the current one while it runs, otherwise the last one that
    started (or, before any has, the first)."""
    current = stages.current(flow)
    if current and current["type"] in WORK_TYPES:
        return current
    work = [s for s in (flow or {}).get("stages") or [] if s["type"] in WORK_TYPES]
    started = [s for s in work if s.get("started_at")]
    return started[-1] if started else (work[0] if work else None)


def is_active(flow: dict[str, Any] | None) -> bool:
    current = stages.current(flow)
    return bool(current and current["type"] in WORK_TYPES)


def is_building(flow: dict[str, Any] | None) -> bool:
    current = stages.current(flow)
    return bool(current and current["type"] == "build")


def reached(flow: dict[str, Any] | None) -> list[str]:
    """The coding stages the candidate got to, in order ("fix", "build")."""
    return [s["type"] for s in (flow or {}).get("stages") or []
            if s["type"] in WORK_TYPES and s.get("started_at") and s.get("end_reason") != "not_available"]


def accepts_events(flow: dict[str, Any] | None, now: dt.datetime | None = None) -> bool:
    """The event log takes batches while a coding stage runs and for a short grace after the last one
    ends, counted from when it really ended: a stage whose time ran out long ago counts from its deadline
    even if nobody has looked since, so a page reopened hours later can't add to the log."""
    stage = work_stage(flow)
    if not stage or not stage.get("started_at"):
        return False
    end = stages.parse_time(stage.get("ended_at")) or stages.parse_time(stage.get("deadline"))
    return end is None or ((now or _now()) - end).total_seconds() <= EVENTS_GRACE_SEC


def choose_ladder(task_id: str, seed: str, n: int) -> list[str]:
    """One of the task's usable ladders (validated, no retired bug), picked by the seed (the room), so each
    interview gets its own and a leaked answer doesn't carry over to the next candidate. Ladders whose bugs
    still play at their tickets' difficulties come first (tasks.usable_ladders)."""
    ladders = [x for x in tasks.usable_ladders(task_id) if len(x) >= n]
    if not ladders:
        raise FixError(503, "This coding task doesn't have enough validated bugs for the stage.")
    want = tasks.slots(task_id)[:n]
    fitting = [x for x in ladders if [tasks.level(task_id, b) for b in x[:n]] == want] or ladders
    return fitting[int(hashlib.sha256(f"{task_id}:{seed}".encode()).hexdigest(), 16) % len(fitting)][:n]


def tickets_for(task_id: str, stage: dict[str, Any], seed: str = "") -> list[dict[str, str]]:
    """One bug per work item of the stage, from the ladder chosen for this interview. The choice is kept in
    the stage, so the Read stage and the Fix stage agree; it's made again only if the task changed since
    and the kept ladder is no longer validated."""
    kept = stage.get("ladder") or []
    if len(kept) < len(stage["items"]) or not set(kept) <= set(tasks.validated_bugs(task_id)):
        stage["ladder"] = choose_ladder(task_id, seed, len(stage["items"]))
    return [{"item": item["id"], "bug": b} for item, b in zip(stage["items"], stage["ladder"])]


def planned_tickets(task_id: str, flow: dict[str, Any], seed: str = "") -> list[dict[str, str]]:
    """The bug tickets the workspace holds: the Fix stage's, unless that stage already ended without one
    (a workspace that couldn't open in Fix and opens at Build has no bugs)."""
    stage = fix_stage(flow)
    return tickets_for(task_id, stage, seed) if stage and stage["status"] in ("pending", "active") else []


def feature_for(task_id: str) -> str:
    """The Build stage's feature: the first validated one, in the task's order."""
    m = tasks.manifest(task_id)
    order = ((m.get("stages") or {}).get("build") or {}).get("features") or [f["id"] for f in m.get("features") or []]
    proven = set(tasks.validated_features(task_id))
    found = next((f for f in order if f in proven), None)
    if found is None:
        raise FixError(503, "This coding task doesn't have a validated feature for the Build stage.")
    return found


def sync_work(fix: dict[str, Any], flow: dict[str, Any]) -> bool:
    """When the Build stage has started, hand out its feature ticket (once) and switch the assistant to
    Build's rules. A task without a validated feature (it changed since the interview was scheduled)
    skips the stage. Returns whether anything changed."""
    stage = stages.current(flow)
    if not stage or stage["type"] != "build" or fix.get("feature"):
        return False
    now = _now()
    try:
        feature_id = feature_for(fix["task_id"])
    except (FixError, tasks.TaskError):
        stages.complete(flow, now, "not_available")
        return True
    fix["feature"] = {"id": feature_id, "item": stage["items"][0]["id"], "n": len(fix["tickets"]) + 1, "plans": [],
                      "opened_at": now.isoformat()}
    assistant.enter_stage(assistant.record(fix, flow), fix["task_id"], stage)
    return True


async def open_fix(name: str, task_id: str, flow: dict[str, Any], *, prefix: str = "iv", runner: Any = None,
                   seed: str | None = None) -> dict[str, Any]:
    """Open the workspace when the first coding stage starts. It lasts through every coding stage that follows.
    `seed` picks the interview's ladder of bugs (the room id, by default `name`)."""
    stage = stages.current(flow)
    if not stage or stage["type"] not in WORK_TYPES:
        raise FixError(409, "The coding stage isn't running.")
    tickets = planned_tickets(task_id, flow, seed or name)
    if stage["type"] == "build":
        feature_for(task_id)                              # before a box is made for nothing
    left = stages.time_left(flow, _now()) or stage["budget_s"]
    later = sum(s["budget_s"] for s in flow["stages"][flow["index"] + 1:] if s["type"] in WORK_TYPES)
    workspace = await service.open_workspace(name, task_id, [t["bug"] for t in tickets],
                                             minutes=(left + later) // 60 + 1, runner=runner, prefix=prefix)
    fix = {"task_id": task_id, "workspace": workspace, "tickets": tickets, "runs": [],
           "assistant": assistant.initial(task_id, stage),
           "token": secrets.token_urlsafe(24), "opened_at": _now().isoformat(), "closed": False}
    sync_work(fix, flow)
    return fix


def _ticket_number(fix: dict[str, Any], item_id: str) -> int:
    return next(n for n, t in enumerate(fix["tickets"], start=1) if t["item"] == item_id)


def _item(flow: dict[str, Any], item_id: str) -> dict[str, Any]:
    return next((it for s in flow.get("stages") or [] for it in s.get("items") or [] if it["id"] == item_id), {})


def feature_view(fix: dict[str, Any], flow: dict[str, Any]) -> dict[str, Any] | None:
    """The feature ticket as the candidate sees it, with their latest plan."""
    f = fix.get("feature")
    if not f:
        return None
    plans = f.get("plans") or []
    return {"n": f["n"], "status": _item(flow, f["item"]).get("status", "locked"),
            **tasks.feature_ticket(fix["task_id"], f["id"]),
            "plan": plans[-1]["text"] if plans else None, "plans": len(plans)}


def view(fix: dict[str, Any], flow: dict[str, Any], now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or _now()
    stage = work_stage(flow) or {}
    status = {it["id"]: it["status"] for it in (fix_stage(flow) or {}).get("items") or []}
    tickets = []
    for n, t in enumerate(fix["tickets"], start=1):
        state = status.get(t["item"], "locked")
        shown = state not in ("locked", "not_reached")
        tickets.append({"n": n, "status": state, **(tasks.ticket(fix["task_id"], t["bug"]) if shown else {})})
    m = tasks.manifest(fix["task_id"])
    active = is_active(flow)
    i = (flow or {}).get("index", -1)
    after = flow["stages"][i + 1] if active and 0 <= i < len(flow["stages"]) - 1 else None
    return {"task": {"id": m["id"], "title": m["title"], "summary": m.get("summary")},
            "tickets": tickets, "feature": feature_view(fix, flow),
            "stage": {"type": stage.get("type"), "label": stage.get("label"), "active": active,
                      "status": stage.get("status"), "end_reason": stage.get("end_reason"),
                      "remaining_s": stages.time_left(flow, now) if active else 0,
                      "minutes": int(stage.get("budget_s") or 0) // 60, "ai_policy": stage.get("ai_policy"),
                      "next": after["type"] if after and after["type"] in WORK_TYPES else None},
            "runs": [{k: v for k, v in r.items() if k != "t"} for r in fix["runs"][-RUNS_SHOWN:]],
            "assistant": assistant.summary(fix, flow),
            "closed": bool(fix.get("closed"))}


def staff_view(fix: dict[str, Any], flow: dict[str, Any]) -> dict[str, Any]:
    """For observers and reviewers: which bug is behind each ticket, the feature's plans, and how the
    candidate did."""
    out = view(fix, flow)
    for t, record in zip(out["tickets"], fix["tickets"]):
        b = tasks.bug(fix["task_id"], record["bug"])
        t.update(bug_title=b["title"], difficulty=b["difficulty"], ticket_title=b["ticket"]["title"])
    if out["feature"]:
        f = fix["feature"]
        out["feature"].update(id=f["id"], plan_history=[{"text": p["text"], "at": p["at"]} for p in f.get("plans") or []])
    final = fix.get("final") or {}
    out["final"] = {k: final.get(k) for k in ("changed", "added", "deleted", "error")} if final else None
    out["assistant"] = {**out["assistant"], **(assistant.staff_summary(fix) or {})}
    return out


def _require_active(flow: dict[str, Any]) -> None:
    if not is_active(flow):
        raise FixError(409, "The coding stage has ended.")


def _rate_limit(fix: dict[str, Any], kind: str, seconds: int) -> None:
    last = next((r for r in reversed(fix["runs"]) if r["kind"] == kind), None)
    if last and time.time() - last.get("t", 0) < seconds:
        raise FixError(429, "Give it a moment before trying again.")


async def run_tests(fix: dict[str, Any], flow: dict[str, Any], runner: Any = None) -> dict[str, Any]:
    _require_active(flow)
    _rate_limit(fix, "tests", MIN_TEST_INTERVAL_S)
    result = await service.run_tests(fix["workspace"], runner)
    fix["runs"].append({"kind": "tests", "at": _now().isoformat(), "t": time.time(), "passed": result["passed"],
                        "failed": result["failed"], "total": result["total"], "timed_out": result["timed_out"]})
    return result


async def submit(fix: dict[str, Any], flow: dict[str, Any], runner: Any = None) -> dict[str, Any]:
    """Check the open ticket with its hidden tests (or, in Build, the feature with its acceptance tests),
    in a fresh box that is deleted afterwards."""
    _require_active(flow)
    _rate_limit(fix, "submit", MIN_SUBMIT_INTERVAL_S)
    if is_building(flow):
        return await submit_feature(fix, flow, runner)
    stage = fix_stage(flow)
    item = next((it for it in stage["items"] if it["status"] == "active"), None)
    if item is None:
        raise FixError(409, "There's no open ticket.")
    n = _ticket_number(fix, item["id"])
    task_id = fix["task_id"]
    bug = tasks.bug(task_id, fix["tickets"][n - 1]["bug"])
    files = tasks.grading_files(task_id, await service.current_files(fix["workspace"], runner))
    box = fix["workspace"]["box"]["name"]
    out = await service.run_suite(task_id, files, [tasks.HIDDEN_DIR], name=f"chk-{box}-{secrets.token_hex(3)}",
                                  runner=runner)
    passed = tasks.official_results(task_id, out["cases"], hidden_only=True)
    ticket_tests = set(bug["hidden_tests"])
    every_bug_test = _workspace_bug_tests(fix)
    broken = sorted(name for name, ok in passed.items() if not ok and name not in every_bug_test)
    bug_fixed = out["started"] and bool(out["cases"]) and all(passed.get(t) for t in ticket_tests)
    fixed = bug_fixed and not broken
    fix["runs"].append({"kind": "submit", "at": _now().isoformat(), "t": time.time(), "ticket": n, "fixed": fixed,
                        "bug_fixed": bug_fixed, "regressions": len(broken), "started": out["started"]})
    if fixed:
        stages.item_done(flow, _now(), item["id"])
        more = n < len(fix["tickets"]) and (stages.current(flow) or {}).get("type") == "fix"
        message = f"Ticket {n} is fixed." + (f" Ticket {n + 1} is open." if more else
                                              " That was the last ticket. Next is a small feature: its ticket is "
                                              "on your screen." if is_building(flow) else " That was the last ticket.")
    elif not out["started"]:
        message = "The service doesn't start with your changes. Run the tests to see why."
    elif bug_fixed:
        message = "That fixes the problem in the ticket, but it breaks something else the service relies on."
    else:
        message = f"The problem in ticket {n} isn't fixed yet."
    return {"fixed": fixed, "ticket": n, "item": item["id"], "message": message}


def _workspace_bug_tests(fix: dict[str, Any]) -> set[str]:
    """The hidden tests this workspace's bugs break. Only these may fail without counting as something the
    candidate broke: another bug of the task may claim a test that, here, guards against regressions."""
    return {t for b in (fix.get("workspace") or {}).get("bugs") or [t["bug"] for t in fix.get("tickets") or []]
            for t in tasks.bug(fix["task_id"], b)["hidden_tests"]}


async def submit_feature(fix: dict[str, Any], flow: dict[str, Any], runner: Any = None) -> dict[str, Any]:
    """Check the feature: its acceptance tests and the hidden tests, in a fresh box. It's accepted when
    every check passes and nothing else broke (tests that fail because a Fix bug is still there don't
    count). The candidate learns how many checks pass, never which ones."""
    f = fix.get("feature")
    stage = stages.current(flow) or {}
    item = next((it for it in stage.get("items") or [] if it["status"] == "active"), None)
    if not f or item is None or item["id"] != f["item"]:
        raise FixError(409, "There's no open feature.")
    if not f.get("plans"):
        raise FixError(409, "Write your plan first: a few lines on what you'll change and how you'll test it.")
    task_id = fix["task_id"]
    files = tasks.grading_files(task_id, await service.current_files(fix["workspace"], runner), acceptance=True)
    box = fix["workspace"]["box"]["name"]
    out = await service.run_suite(task_id, files, [tasks.HIDDEN_DIR, tasks.ACCEPTANCE_DIR],
                                  name=f"chk-{box}-{secrets.token_hex(3)}", runner=runner)
    checks = tasks.acceptance_results(task_id, f["id"], out["cases"])
    hidden = tasks.official_results(task_id, out["cases"], hidden_only=True)
    every_bug_test = _workspace_bug_tests(fix)
    broken = sorted(name for name, ok in hidden.items() if not ok and name not in every_bug_test)
    passing = sum(1 for ok in checks.values() if ok)
    built = bool(out["started"] and out["cases"] and checks and all(checks.values()))
    accepted = built and not broken
    fix["runs"].append({"kind": "submit", "at": _now().isoformat(), "t": time.time(), "feature": f["n"],
                        "accepted": accepted, "checks": passing, "of": len(checks), "regressions": len(broken),
                        "started": out["started"]})
    if accepted:
        stages.item_done(flow, _now(), item["id"])
        message = "The feature works: every check passes."
    elif not out["started"]:
        message = "The service doesn't start with your changes. Run the tests to see why."
    elif built:
        message = "Every check of the feature passes, but something else the service relies on broke."
    else:
        message = f"{passing} of {len(checks)} checks pass. Compare what you built with each rule in the ticket."
    return {"accepted": accepted, "feature": f["n"], "item": item["id"], "checks": passing, "of": len(checks),
            "message": message}


def plan(fix: dict[str, Any], flow: dict[str, Any], where: tuple[str, str] | None,
         text: str) -> tuple[dict[str, Any], Any]:
    """The candidate's plan for the feature: what they'll change, where, and how they'll test it. They can
    revise it; every version is kept. Returns (result, commit), like the assistant's operations."""
    if not is_building(flow) or not fix.get("feature"):
        raise FixError(409, "There's no feature to plan.")
    lines = [" ".join(line.split()) for line in (text or "").splitlines()]
    text = "\n".join(line for line in lines if line)
    if len(text) < MIN_PLAN_CHARS:
        raise FixError(422, "Write a few lines: what you'll change, where, and how you'll test it.")
    text = text[:MAX_PLAN_CHARS]
    result: dict[str, Any] = {}

    def commit(fresh_fix: dict[str, Any], fresh_flow: dict[str, Any]) -> None:
        f = fresh_fix.get("feature")
        if not is_building(fresh_flow) or not f:
            raise FixError(409, "There's no feature to plan.")
        f.setdefault("plans", []).append({"text": text, "at": _now().isoformat()})
        if where:
            from app.workspace import events
            try:
                events.record_server(*where, {"type": "plan", "feature": f["n"], "text": text})
            except Exception:                        # the replay must never break the candidate's request
                pass
        result.update(plan=text, plans=len(f["plans"]))
    return result, commit


def done(fix: dict[str, Any], flow: dict[str, Any]) -> None:
    _require_active(flow)
    stages.candidate_done(flow, _now())


async def finish(fix: dict[str, Any], runner: Any = None) -> None:
    """Keep what the candidate changed, then delete their box. Safe to call more than once."""
    if fix.get("closed"):
        return
    try:
        changes = await service.changes(fix["workspace"], runner)
        files = changes["files"] if sum(len(t) for t in changes["files"].values()) <= FINAL_FILES_LIMIT else {}
        fix["final"] = {"changed": changes["changed"], "added": changes["added"], "deleted": changes["deleted"],
                        "patch": changes["patch"][:FINAL_FILES_LIMIT], "files": files}
    except SandboxError as exc:
        fix["final"] = {"error": str(exc)}
    try:
        await service.close_workspace(fix["workspace"], runner)
    except SandboxError:
        pass
    fix.update(closed=True, closed_at=_now().isoformat())


# ── files (the editor) ───────────────────────────────────────────────────────

async def list_files(fix: dict[str, Any], flow: dict[str, Any], runner: Any = None) -> list[dict[str, Any]]:
    _require_active(flow)
    return await service.list_files(fix["workspace"], runner)


async def read_file(fix: dict[str, Any], flow: dict[str, Any], path: str, runner: Any = None) -> dict[str, Any]:
    _require_active(flow)
    text = await service.read_file(fix["workspace"], path, runner)
    if text is None:
        raise FixError(404, "That file doesn't exist.")
    return {"path": path, "content": text, "hash": service.content_hash(text)}


async def save_file(fix: dict[str, Any], flow: dict[str, Any], path: str, content: str, base_hash: str | None = None,
                    runner: Any = None) -> dict[str, Any]:
    """Save a file. With base_hash (the version the editor started from), a file that changed somewhere
    else in the meantime isn't overwritten."""
    _require_active(flow)
    if base_hash:
        current = await service.read_file(fix["workspace"], path, runner)
        if current is not None and service.content_hash(current) != base_hash:
            raise FixError(409, "This file changed somewhere else. Reload it before saving.")
    await service.write_file(fix["workspace"], path, content, runner)
    return {"path": path, "hash": service.content_hash(content)}


async def delete_file(fix: dict[str, Any], flow: dict[str, Any], path: str, runner: Any = None) -> None:
    _require_active(flow)
    await service.delete_file(fix["workspace"], path, runner)


async def _record_run(where: tuple[str, str], op: str, result: dict[str, Any], fix: dict[str, Any]) -> None:
    """A test run or a submission for the replay, with a snapshot of the code at that moment."""
    from app.workspace import events
    try:
        changes = await service.changes(fix["workspace"])
        snapshot = {k: changes[k] for k in ("changed", "added", "deleted", "files")}
    except SandboxError:
        snapshot = {}
    if op == "tests":
        summary = {k: result.get(k) for k in ("passed", "failed", "total", "timed_out")}
        summary["failing"] = [t["name"] for t in result.get("tests") or [] if not t["passed"] and not t["skipped"]][:20]
    else:
        summary = {k: result.get(k) for k in ("ticket", "fixed", "feature", "accepted", "checks", "of", "message")
                   if result.get(k) is not None}
        last = (fix.get("runs") or [{}])[-1]
        if result.get("feature") is not None and last.get("feature") == result["feature"]:
            # Staff see what the candidate isn't told: whether it started, and how much else broke.
            summary.update({k: last[k] for k in ("started", "regressions") if k in last})
    try:
        events.record_server(*where, {"type": op, **summary, **snapshot})
    except Exception:                                # the replay must never break the candidate's request
        pass


# ── one entry point for every workspace request ──────────────────────────────

ASSISTANT_OPS = ("assistant", "ask", "hypothesis", "patch")


async def _assistant(fix: dict[str, Any], flow: dict[str, Any], op: str, where: tuple[str, str] | None,
                     args: dict[str, Any]) -> tuple[Any, Any]:
    """An assistant operation: its result, and the change to apply to the freshly loaded state (or None)."""
    try:
        if op == "assistant":
            return assistant.history(fix, flow, where), None
        if op == "ask":
            return await assistant.ask(fix, flow, where, **args)
        if op == "hypothesis":
            return assistant.hypothesis(fix, flow, where, args["text"])
        return assistant.decide(fix, flow, where, **args)
    except assistant.AssistantError as exc:
        raise FixError(exc.status, exc.message)


async def _settle(host: Any, fix: dict[str, Any], flow: dict[str, Any], ctx: dict[str, Any], save: bool = False) -> bool:
    """Apply the clock (Build starting after Fix gets its feature); when the last coding stage is over,
    keep the candidate's changes and delete the box."""
    moved = bool(stages.tick(flow, _now()))
    moved = sync_work(fix, flow) or moved
    ended = not is_active(flow)
    if ended and not fix.get("closed"):
        await finish(fix)
        moved = True
    if moved or save or ctx.get("dirty"):
        await host.save(fix, flow, ctx)
    return ended


async def perform(host: Any, op: str, **args: Any) -> dict[str, Any]:
    """Run one workspace operation for a host (an interview or a staff practice session).

    The slow part (the sandbox) runs on the state as loaded; any change to the record (a test run,
    a fixed ticket, "I'm done", a resumed sandbox session) is then applied to a freshly loaded copy,
    so two overlapping requests can't undo each other."""
    loaded_fix, loaded_flow, ctx = await host.load()
    ended = await _settle(host, loaded_fix, loaded_flow, ctx)
    if ended or op == "view":
        return {"result": None, "view": view(loaded_fix, loaded_flow), "stage_ended": ended}
    # The slow part works on a private copy: some stores (the in-memory development database) hand back
    # the very objects they hold, and the change must be applied exactly once, to the state as it is then.
    fix, flow = copy.deepcopy(loaded_fix), copy.deepcopy(loaded_flow)
    box_before = dict(fix["workspace"]["box"])
    runs_before = len(fix["runs"])
    commit = None
    if op == "files":
        result: Any = {"files": await list_files(fix, flow)}
    elif op == "read":
        result = await read_file(fix, flow, args["path"])
    elif op == "save":
        result = await save_file(fix, flow, args["path"], args["content"], args.get("base_hash"))
    elif op == "delete":
        await delete_file(fix, flow, args["path"])
        result = {"ok": True}
    elif op == "tests":
        result = await run_tests(fix, flow)
    elif op == "submit":
        result = await submit(fix, flow)
    elif op == "done":
        _require_active(flow)
        result = {"ok": True}
    elif op == "plan":
        _require_active(flow)
        result, commit = plan(fix, flow, getattr(host, "events", None), args.get("text") or "")
    elif op in ASSISTANT_OPS:
        result, commit = await _assistant(fix, flow, op, getattr(host, "events", None), args)
    else:
        raise FixError(400, f"Unknown operation: {op}")
    if op in ("tests", "submit") and getattr(host, "events", None):
        await _record_run(host.events, op, result, fix)
    new_runs = fix["runs"][runs_before:]
    box_moved = fix["workspace"]["box"] != box_before
    if commit or new_runs or box_moved or op in ("submit", "done"):
        fresh_fix, fresh_flow, fresh_ctx = await host.load()
        if box_moved:
            fresh_fix["workspace"]["box"] = fix["workspace"]["box"]
        fresh_fix["runs"].extend(new_runs)
        now = _now()
        if op == "submit" and (result.get("fixed") or result.get("accepted")):
            stage = stages.current(fresh_flow) or {}
            if any(it["id"] == result["item"] and it["status"] == "active" for it in stage.get("items") or []):
                stages.item_done(fresh_flow, now, result["item"])
        if op == "done" and is_active(fresh_flow):
            stages.candidate_done(fresh_flow, now)
        refused = None
        if commit:                  # the rules are checked again, on the state and clock as they are now
            stages.tick(fresh_flow, now)
            sync_work(fresh_fix, fresh_flow)
            try:
                commit(fresh_fix, fresh_flow)
            except (assistant.AssistantError, FixError) as exc:
                refused = FixError(exc.status, exc.message)
        ended = await _settle(host, fresh_fix, fresh_flow, fresh_ctx, save=True)
        if refused:
            raise refused
        fix, flow = fresh_fix, fresh_flow
    else:
        fix, flow = loaded_fix, loaded_flow
    if isinstance(result, dict):
        result.pop("item", None)
    return {"result": result, "view": view(fix, flow), "stage_ended": ended}
