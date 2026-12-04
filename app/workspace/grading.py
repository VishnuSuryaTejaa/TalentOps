"""Final hidden grading of the coding stage (docs/INTERVIEW_V2_PLAN.md §5.3 step 2, C7).

When the stage is over, the candidate's final code is rebuilt from what was kept as their box closed
(controller.finish): the starting files, minus the files they deleted, plus every file they changed
or added. It runs in a fresh box with the official test files and test settings restored and the
hidden tests added, so nothing the candidate did in their own box can reach this run, and the same
stored files always give the same result.

The result is facts, not ratings (app/services/scoring.py turns them into ratings):

    tickets      per ticket: fixed (every hidden test for its bug passes), partly fixed (some pass:
                 the symptom, not the root cause) or not fixed; whether it was submitted and verified
                 during the stage; the minutes spent on it
    regressions  official tests that fail on the final code and that no remaining bug explains (the
                 task's validation proof lists the tests each injected bug breaks)
    starts       whether the service still starts
    own tests    the candidate's new test files: how many pass on their final code, and which ones
                 reproduce a bug (fail with an assertion on the starting code, pass on the final code)
    activity     how often they ran the tests and submitted a fix

It is stored with the stage (fix["grading"]) and computed once.
"""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import secrets
from typing import Any

from app.rooms import stages
from app.workspace import service, tasks
from app.workspace.runner import SandboxError

VERSION = 1
LISTED = 20                      # failing tests listed by name
OUTPUT_KEPT = 2000               # characters of test output kept when the code didn't run
FINISHED = ("time_up", "candidate_done", "required_done")      # stage endings that are the candidate's own


def _fix_stage(flow: dict[str, Any] | None) -> dict[str, Any]:
    return next((s for s in (flow or {}).get("stages") or [] if s["type"] == "fix"), {})


def final_files(fix: dict[str, Any]) -> dict[str, str] | None:
    """The candidate's code as the stage ended, or None when it wasn't kept (the box couldn't be read
    as it closed, or the changes were too large and only the diff was stored)."""
    final = fix.get("final") or {}
    if not final or final.get("error"):
        return None
    kept = final.get("files") or {}
    if (final.get("changed") or final.get("added")) and not kept:
        return None
    start = tasks.workspace_files(fix["task_id"], fix["workspace"]["bugs"], require_validated=False)
    deleted = set(final.get("deleted") or [])
    return {**{p: t for p, t in start.items() if p not in deleted}, **kept}


def files_hash(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(sorted(files.items()), ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _minutes(item: dict[str, Any]) -> float | None:
    start, end = stages.parse_time(item.get("unlocked_at")), stages.parse_time(item.get("ended_at"))
    return round((end - start).total_seconds() / 60, 1) if start and end else None


def _test_names(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    return {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name.startswith("test")}


def their_tests(task_id: str, files: dict[str, str], start: dict[str, str]) -> tuple[dict[str, str], dict[str, set[str] | None]]:
    """The candidate's own tests: new test files, plus tests they added to an official test file.
    Grading restores the official files, so a changed one is also run under a name of its own, where
    only the tests the official file doesn't have count as theirs.
    Returns (files to add to the box, {module: their test names, or None for all of them})."""
    extra: dict[str, str] = {}
    own: dict[str, set[str] | None] = {}
    for path in sorted(files):
        if path not in start and tasks.is_test_file(path) and not path.startswith(f"{tasks.HIDDEN_DIR}/"):
            own[tasks.module_of(path)] = None
    for path, official in tasks.visible_tests(task_id).items():
        theirs = files.get(path)
        if tasks.is_test_file(path) and theirs is not None and theirs != official:
            new = _test_names(theirs) - _test_names(official)
            if new:
                copy = path[:-3] + "__candidate.py"
                extra[copy] = theirs
                own[tasks.module_of(copy)] = new
    return extra, own


def _reproduces(case: dict[str, Any] | None) -> bool:
    """A test that failed on an assertion: it checked the behaviour and found it wrong (not a test
    that merely couldn't import something the candidate added later)."""
    return bool(case) and not case["passed"] and not case["skipped"] and not case.get("error") \
        and (case.get("message") or "").lower().startswith("assert")


async def grade(fix: dict[str, Any], flow: dict[str, Any] | None, runner: Any = None) -> dict[str, Any]:
    """Grade a finished coding stage. Never raises for the candidate's code; a sandbox failure gives
    status "error" (grading can be tried again later)."""
    task_id, ws = fix["task_id"], fix["workspace"]
    stage = _fix_stage(flow)
    runs = fix.get("runs") or []
    out: dict[str, Any] = {
        "version": VERSION, "graded_at": dt.datetime.now(dt.timezone.utc).isoformat(), "task_id": task_id,
        "task_changed": tasks.fingerprint(task_id) != ws.get("fingerprint"),
        "end_reason": stage.get("end_reason"),
        "test_runs": sum(1 for r in runs if r["kind"] == "tests"),
        "submissions": sum(1 for r in runs if r["kind"] == "submit"),
    }
    if not fix.get("closed"):
        return {**out, "status": "not_graded", "reason": "The coding stage hasn't ended yet."}
    files = final_files(fix)
    if files is None:
        error = (fix.get("final") or {}).get("error")
        return {**out, "status": "not_graded",
                "reason": f"The workspace couldn't be read when the stage ended ({error})." if error
                else "The final code is too large to keep, so only its diff was stored."}

    start = tasks.workspace_files(task_id, ws["bugs"], require_validated=False)
    added = {p: t for p, t in files.items() if p not in start}
    copies, own = their_tests(task_id, files, start)
    own_files = sorted([p for p in added if tasks.module_of(p) in own] + list(copies))
    elsewhere = [p for p in own_files if not p.startswith(f"{tasks.VISIBLE_DIR}/")]   # the test folders run anyway
    box = (ws.get("box") or {}).get("name") or "box"
    try:
        result = await service.run_suite(task_id, tasks.grading_files(task_id, {**files, **copies}),
                                         [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR, *elsewhere],
                                         name=f"grd-{box}-{secrets.token_hex(3)}", runner=runner)
        before = None
        if own_files:   # their tests on the starting code (with everything they added, so imports still work)
            before = await service.run_suite(task_id, tasks.grading_files(task_id, {**start, **added, **copies}),
                                             own_files, name=f"grd-{box}-{secrets.token_hex(3)}", runner=runner)
    except SandboxError as exc:
        return {**out, "status": "error", "reason": f"The grading sandbox failed: {exc}"[:300]}

    cases = result["cases"]
    ran = bool(result["started"] and not result["timed_out"] and cases)
    official = tasks.official_results(task_id, cases)
    items = {it["id"]: it for it in stage.get("items") or []}
    tickets = []
    for n, t in enumerate(fix["tickets"], start=1):
        b = tasks.bug(task_id, t["bug"])
        passed = sum(1 for name in b["hidden_tests"] if official.get(name))
        item = items.get(t["item"]) or {}
        state = ("unknown" if not ran else "fixed" if passed == len(b["hidden_tests"])
                 else "partly" if passed else "not_fixed")
        tickets.append({"n": n, "bug": t["bug"], "title": b["title"], "ticket_title": b["ticket"]["title"],
                        "difficulty": int(b.get("difficulty") or 1), "state": state,
                        "tests_passed": passed if ran else None, "tests_total": len(b["hidden_tests"]),
                        "status": item.get("status"), "submitted": item.get("status") == "done",
                        "minutes": _minutes(item)})

    # Tests a remaining bug explains aren't regressions: the validation proof says which tests each
    # injected bug breaks (its hidden tests and, for some, a visible one).
    proof = {b["id"]: b for b in (tasks.validation(task_id) or {}).get("bugs") or []}
    explained: set[str] = set()
    for tk in tickets:
        if tk["state"] != "fixed":
            p = proof.get(tk["bug"]) or {}
            explained |= set(tasks.bug(task_id, tk["bug"])["hidden_tests"]) | set(p.get("hidden_failing") or []) \
                | set(p.get("visible_failing") or [])
    failing = sorted(name for name, ok in official.items() if not ok)
    regressions = [name for name in failing if name not in explained] if ran else []

    def theirs(case: dict[str, Any]) -> bool:
        module = case["module"] if case["module"] in own else case["module"].rsplit(".", 1)[0]   # Test* classes
        return module in own and (own[module] is None or case["name"].split("[", 1)[0] in own[module])

    own_cases = [c for c in cases if theirs(c)]
    earlier = {(c["module"], c["name"]): c for c in (before or {}).get("cases") or []}
    checked = before is not None and not before["timed_out"] and bool(before["cases"])
    reproducing = [c["name"] for c in own_cases if c["passed"] and _reproduces(earlier.get((c["module"], c["name"])))]

    return {
        **out, "status": "graded", "files_hash": files_hash(files),
        "started": bool(result["started"]), "timed_out": bool(result["timed_out"]), "ran": ran,
        "tickets": tickets,
        "suite": {"passed": sum(official.values()), "total": len(official), "failing": failing[:LISTED] if ran else []},
        "regressions": regressions[:LISTED], "regression_count": len(regressions),
        "own_tests": {"files": [p.replace("__candidate.py", ".py") for p in own_files], "total": len(own_cases),
                      "passed": sum(1 for c in own_cases if c["passed"]),
                      "failing": [c["name"] for c in own_cases if not c["passed"]][:LISTED],
                      "reproducing": reproducing, "checked": checked if own_files else None},
        "output": "" if ran else result.get("output", "")[-OUTPUT_KEPT:],
        "stage_cut_short": bool(stage.get("end_reason")) and stage.get("end_reason") not in FINISHED,
    }


def current(fix: dict[str, Any] | None) -> dict[str, Any] | None:
    """The stored grading, when it's final: from this version of the grader, for a stage that has
    ended, and not a sandbox failure (that one is worth trying again)."""
    g = (fix or {}).get("grading")
    ok = g and fix.get("closed") and g.get("version") == VERSION and g.get("status") in ("graded", "not_graded")
    return g if ok else None


async def ensure(fix: dict[str, Any] | None, flow: dict[str, Any] | None, runner: Any = None) -> dict[str, Any] | None:
    """Grade a finished stage once; later calls return the stored result. Sets fix["grading"].
    None when there's no coding stage, or it hasn't ended."""
    if not fix or not fix.get("closed"):
        return None
    g = current(fix)
    if g is None:
        g = fix["grading"] = await grade(fix, flow, runner)
    return g
