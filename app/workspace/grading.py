"""Final hidden grading of the coding stages (docs/INTERVIEW_V2_PLAN.md §5.3 step 2, C7).

When the last coding stage is over, the candidate's final code is rebuilt from what was kept as their
box closed (controller.finish): the starting files, minus the files they deleted, plus every file they
changed or added. It runs in a fresh box with the official test files and test settings restored and
the hidden tests (and, when they reached Build, the feature's acceptance tests) added, so nothing the
candidate did in their own box can reach this run, and the same stored files always give the same
result.

The result is facts, not ratings (app/services/scoring.py turns them into ratings):

    work stages  which coding stages the candidate reached (Fix, Build)
    tickets      per ticket: fixed (every hidden test for its bug passes), partly fixed (some pass:
                 the symptom, not the root cause) or not fixed; whether it was submitted and verified
                 during the stage; the minutes spent on it
    feature      Build: accepted (every acceptance test passes), partly built or not built; whether it
                 was submitted and accepted during the stage; their plan; the minutes spent on it
    regressions  official tests that fail on the final code and that no remaining bug explains (the
                 task's validation proof lists the tests each injected bug breaks)
    starts       whether the service still starts
    own tests    the candidate's new test files: how many pass on their final code, and which ones
                 reproduce a bug (fail with an assertion on the starting code, pass on the final code)
    test strength  their own tests run against the reference solution with bugs seeded into it, one at
                 a time: the Fix bugs of the tickets they reached and, after Build, the feature's
                 mutants. A test counts when it passes on the reference; a seeded bug is caught when one
                 of those tests fails on it. The share caught is how strong their tests are.
    lint         new pyflakes warnings in the Python files they changed or added (warnings that were
                 already in the starting code don't count); not measured for a JavaScript task yet
    activity     how often they ran the tests and submitted a fix

It is stored with the workspace record (fix["grading"]) and computed once.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
from collections import Counter
from typing import Any

from app.rooms import stages
from app.workspace import service, stacks, tasks
from app.workspace.runner import SandboxError

VERSION = 2                      # 2: the Build stage's feature, test strength and lint (build item 17)
LISTED = 20                      # failing tests listed by name
OUTPUT_KEPT = 2000               # characters of test output kept when the code didn't run
LINT_LISTED = 10
FINISHED = ("time_up", "candidate_done", "required_done")      # stage endings that are the candidate's own
WORK_TYPES = ("fix", "build")


def _fix_stage(flow: dict[str, Any] | None) -> dict[str, Any]:
    return next((s for s in (flow or {}).get("stages") or [] if s["type"] == "fix"), {})


def _reached(flow: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The coding stages the candidate got to (a stage skipped because it couldn't run doesn't count)."""
    return [s for s in (flow or {}).get("stages") or [] if s["type"] in WORK_TYPES and s.get("started_at")
            and s.get("end_reason") != "not_available"]


def _item(flow: dict[str, Any] | None, item_id: str) -> dict[str, Any]:
    return next((it for s in (flow or {}).get("stages") or [] for it in s.get("items") or [] if it["id"] == item_id), {})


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


def _seconds_between(a: str | None, b: str | None) -> int | None:
    start, end = stages.parse_time(a), stages.parse_time(b)
    return int((end - start).total_seconds()) if start and end else None


def their_tests(task_id: str, files: dict[str, str], start: dict[str, str]) -> tuple[dict[str, str], dict[str, set[str] | None]]:
    """The candidate's own tests: new test files, plus tests they added to an official test file.
    Grading restores the official files, so a changed one is also run under a name of its own, where
    only the tests the official file doesn't have count as theirs.
    Returns (files to add to the box, {module: their test names, or None for all of them})."""
    lang = tasks.language(task_id)
    extra: dict[str, str] = {}
    own: dict[str, set[str] | None] = {}
    for path in sorted(files):
        if path not in start and tasks.is_test_file(path, lang) and not path.startswith(f"{tasks.HIDDEN_DIR}/"):
            own[tasks.module_of(path, lang)] = None
    for path, official in tasks.visible_tests(task_id).items():
        theirs = files.get(path)
        if tasks.is_test_file(path, lang) and theirs is not None and theirs != official:
            new = stacks.test_names(theirs, lang) - stacks.test_names(official, lang)
            if new:
                copy = stacks.candidate_copy(path, lang)
                extra[copy] = theirs
                own[tasks.module_of(copy, lang)] = new
    return extra, own


def _support_files(added: dict[str, str], lang: str) -> dict[str, str]:
    """What the candidate added for their tests (test files and anything else under the test folder),
    without files that could change how the tests run."""
    return {p: t for p, t in added.items()
            if (tasks.is_test_file(p, lang) or p.startswith(f"{tasks.VISIBLE_DIR}/"))
            and p.rsplit("/", 1)[-1] not in tasks.PROTECTED_NAMES and not p.endswith(".pth")
            and not p.startswith((f"{tasks.HIDDEN_DIR}/", f"{tasks.ACCEPTANCE_DIR}/"))}


def lint(files: dict[str, str], start: dict[str, str], lang: str = stacks.PYTHON) -> dict[str, Any]:
    """New pyflakes warnings in the Python files the candidate changed or added. A warning the starting
    file already had doesn't count (matched by kind and message, not line, so moving code is fine).
    pyflakes reads the code without running it. A JavaScript task isn't linted yet."""
    if lang != stacks.PYTHON:
        return {"checked": False, "files": 0, "count": 0, "new": [], "unsupported": True,
                "reason": "There's no linter for this task's language yet."}
    try:
        from pyflakes import api as flakes
    except ImportError:
        return {"checked": False, "files": 0, "count": 0, "new": []}

    def warnings(text: str, path: str) -> list[tuple[str, str]]:
        found: list[tuple[str, str]] = []

        class Reporter:
            def flake(self, m: Any) -> None:
                found.append((type(m).__name__, m.message % m.message_args))

            def syntaxError(self, filename: str, msg: str, lineno: Any, offset: Any, text: Any) -> None:  # noqa: N802
                found.append(("SyntaxError", str(msg)))

            def unexpectedError(self, filename: str, msg: str) -> None:  # noqa: N802
                found.append(("Error", str(msg)))

        flakes.check(text, path, Reporter())
        return found

    targets = sorted(p for p, t in files.items() if p.endswith(".py") and t != start.get(p))
    new: list[dict[str, str]] = []
    for path in targets:
        before = Counter(warnings(start[path], path)) if path in start else Counter()
        for kind, message in warnings(files[path], path):
            if before[(kind, message)]:
                before[(kind, message)] -= 1
            else:
                new.append({"path": path, "kind": kind, "message": message})
    return {"checked": True, "files": len(targets), "count": len(new), "new": new[:LINT_LISTED]}


async def _test_strength(task_id: str, fix: dict[str, Any], flow: dict[str, Any] | None,
                         added: dict[str, str], copies: dict[str, str], own_files: list[str],
                         theirs: Any, box: str, runner: Any) -> dict[str, Any]:
    """Their own tests against the reference solution with bugs seeded into it, one at a time."""
    feature = fix.get("feature")
    fid = feature["id"] if feature and feature["id"] in tasks.validated_features(task_id) else None
    base = tasks.reference_files(task_id, fid) if fid else tasks.repo_files(task_id)
    tests = {**tasks.visible_tests(task_id), **_support_files(added, tasks.language(task_id)), **copies}
    seeded: list[tuple[str, dict[str, Any], dict[str, str]]] = []
    for n, t in enumerate(fix["tickets"], start=1):
        if _item(flow, t["item"]).get("status") in (None, "locked", "not_reached"):
            continue                                  # a ticket they never saw
        try:
            seeded.append((f"bug-{n}", {"kind": "bug", "ticket": n, "id": t["bug"],
                                         "title": tasks.bug(task_id, t["bug"])["title"]},
                           tasks.apply_bugs(base, [tasks.bug(task_id, t["bug"])])))
        except tasks.TaskError:
            continue
    if fid:
        proven = {m["id"] for m in tasks.feature_proof(task_id, fid).get("mutants") or [] if m.get("ok")}
        for m in tasks.feature(task_id, fid)["mutants"]:
            if m["id"] in proven:
                seeded.append((f"mutant-{m['id']}", {"kind": "mutant", "id": m["id"], "title": m.get("title") or m["id"]},
                               tasks.apply_bugs(base, [{"id": m["id"], "edits": m["edits"]}])))
    if not seeded:
        return {"checked": False, "reason": "There were no bugs to seed for the parts they reached."}
    variants = {"reference": {**base, **tests}, **{name: {**code, **tests} for name, _, code in seeded}}
    runs = await service.run_variants(task_id, variants, own_files, name=f"str-{box}-{secrets.token_hex(3)}",
                                      runner=runner)
    ref = runs["reference"]
    if not ref["ran"] or ref["timed_out"]:
        return {"checked": False, "reason": "Their tests didn't finish on the reference solution."}
    mine = [c for c in ref["cases"] if theirs(c)]
    valid = {(c["module"], c["name"]) for c in mine if c["passed"]}
    if not valid:
        return {"checked": True, "valid": 0, "invalid": len(mine), "seeded": len(seeded), "caught": 0, "score": None,
                "bugs": [], "reason": "None of their tests passes on the reference solution (they may test their own "
                                      "internals rather than the service's behaviour)."}
    out_seeded = []
    for name, info, _ in seeded:
        r = runs[name]
        if not r["ran"]:
            continue
        results = {(c["module"], c["name"]): c for c in r["cases"]}
        by = sorted(k[1] for k in valid if not (results.get(k) or {}).get("passed"))
        out_seeded.append({**info, "caught": bool(r["timed_out"] or by), "by": by[:3]})
    caught = sum(1 for b in out_seeded if b["caught"])
    return {"checked": bool(out_seeded), "valid": len(valid), "invalid": len(mine) - len(valid),
            "seeded": len(out_seeded), "caught": caught,
            "score": round(caught / len(out_seeded), 2) if out_seeded else None,
            "mutants_caught": sum(1 for b in out_seeded if b["caught"] and b["kind"] == "mutant"),
            "bugs_caught": sum(1 for b in out_seeded if b["caught"] and b["kind"] == "bug"),
            "bugs": out_seeded}


def _reproduces(case: dict[str, Any] | None) -> bool:
    """A test that failed on an assertion: it checked the behaviour and found it wrong (not a test
    that merely couldn't import something the candidate added later)."""
    if not case or case["passed"] or case["skipped"] or case.get("error"):
        return False
    if "assertion" in case:                       # junit.parse_junit tells, for every runner
        return bool(case["assertion"])
    return (case.get("message") or "").lower().startswith("assert")


async def grade(fix: dict[str, Any], flow: dict[str, Any] | None, runner: Any = None) -> dict[str, Any]:
    """Grade a finished coding stage. Never raises for the candidate's code; a sandbox failure gives
    status "error" (grading can be tried again later)."""
    task_id, ws = fix["task_id"], fix["workspace"]
    stage = _fix_stage(flow)
    reached = _reached(flow)
    last = reached[-1] if reached else stage
    runs = fix.get("runs") or []
    feature = fix.get("feature") if any(s["type"] == "build" for s in reached) else None
    out: dict[str, Any] = {
        "version": VERSION, "graded_at": dt.datetime.now(dt.timezone.utc).isoformat(), "task_id": task_id,
        "task_changed": tasks.fingerprint(task_id) != ws.get("fingerprint"),
        "work_stages": [s["type"] for s in reached] or ["fix"],
        "end_reason": last.get("end_reason"),
        "test_runs": sum(1 for r in runs if r["kind"] == "tests"),
        "submissions": sum(1 for r in runs if r["kind"] == "submit" and r.get("feature") is None),   # fixes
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
    lang = tasks.language(task_id)
    added = {p: t for p, t in files.items() if p not in start}
    copies, own = their_tests(task_id, files, start)
    own_files = sorted([p for p in added if tasks.module_of(p, lang) in own] + list(copies))
    elsewhere = [p for p in own_files if not p.startswith(f"{tasks.VISIBLE_DIR}/")]   # the test folders run anyway
    box = (ws.get("box") or {}).get("name") or "box"
    # A bug reproduces when their test fails on the starting code. After Build, the starting code gets the
    # feature's reference solution, so a test of the new feature doesn't pass for one that reproduces a bug.
    before_code = start
    if feature:
        try:
            before_code = {**start, **tasks.reference_files(task_id, feature["id"], ws["bugs"])}
        except tasks.TaskError:
            before_code = start

    def theirs(case: dict[str, Any]) -> bool:
        module = case["module"] if case["module"] in own else case["module"].rsplit(".", 1)[0]   # Test* classes
        return module in own and (own[module] is None or stacks.case_name(case["name"], lang) in own[module])

    strength: dict[str, Any] | None = None
    try:
        result = await service.run_suite(task_id, tasks.grading_files(task_id, {**files, **copies}, acceptance=bool(feature)),
                                         [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR,
                                          *([tasks.ACCEPTANCE_DIR] if feature else []), *elsewhere],
                                         name=f"grd-{box}-{secrets.token_hex(3)}", runner=runner)
        before = None
        if own_files:   # their tests on the starting code (with everything they added, so imports still work)
            before = await service.run_suite(task_id, tasks.grading_files(task_id, {**before_code, **added, **copies}),
                                             own_files, name=f"grd-{box}-{secrets.token_hex(3)}", runner=runner)
            strength = await _test_strength(task_id, fix, flow, added, copies, own_files, theirs, box, runner)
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

    built = None
    if feature:
        f = tasks.feature(task_id, feature["id"])
        checks = tasks.acceptance_results(task_id, feature["id"], cases)
        needed = [t for t in tasks.feature_proof(task_id, feature["id"]).get("failing_without") or list(checks)
                  if t in checks]
        item = _item(flow, feature["item"])
        plans = feature.get("plans") or []
        passing = sum(1 for ok in checks.values() if ok)
        built = {"id": feature["id"], "n": feature["n"], "title": f.get("title") or f["ticket"]["title"],
                 "ticket_title": f["ticket"]["title"], "difficulty": int(f.get("difficulty") or 1),
                 "state": ("unknown" if not ran else "accepted" if checks and all(checks.values())
                           else "partly" if any(checks.get(t) for t in needed) else "not_built"),
                 "tests_passed": passing if ran else None, "tests_total": len(checks),
                 "status": item.get("status"), "submitted": item.get("status") == "done",
                 "submissions": sum(1 for r in runs if r["kind"] == "submit" and r.get("feature") == feature["n"]),
                 "minutes": _minutes(item), "plan": plans[-1]["text"] if plans else None, "plans": len(plans),
                 "planned_after_s": _seconds_between(item.get("unlocked_at"), plans[0]["at"]) if plans else None}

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
        "own_tests": {"files": [stacks.original_of(p) for p in own_files], "total": len(own_cases),
                      "passed": sum(1 for c in own_cases if c["passed"]),
                      "failing": [c["name"] for c in own_cases if not c["passed"]][:LISTED],
                      "reproducing": reproducing, "checked": checked if own_files else None},
        "feature": built, "test_strength": strength, "lint": lint(files, start, lang),
        "output": "" if ran else result.get("output", "")[-OUTPUT_KEPT:],
        "stage_cut_short": bool(last.get("end_reason")) and last.get("end_reason") not in FINISHED,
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
