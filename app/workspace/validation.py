"""Proving a task's bugs (plan §7, "Bug Forge", step 2), with a local test runner.

A bug is kept only if all of these hold:
  - the clean project passes every visible and hidden test, and the app starts;
  - with the bug, the app still starts and exactly its declared hidden tests fail;
  - visible tests fail with the bug exactly when the ticket says they should (visible_fails);
  - all of the stage's bugs apply together, and each one can be fixed on its own: undoing just
    that bug makes its hidden tests pass while the others still fail.

The local runner executes the task's own (trusted) code in a temporary folder, with a minimal
environment so no secrets reach it. The Vercel Sandbox runner (build item 7) replaces it for
candidate code.
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.workspace import tasks
from app.workspace.junit import parse_junit
from app.workspace.runner import minimal_env


def _write(files: dict[str, str], root: Path) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _env(root: Path) -> dict[str, str]:
    return {**minimal_env(str(root)), "PYTHONPATH": str(root)}


def _command(cmd: list[str]) -> list[str]:
    return [sys.executable if c == "python" else c for c in cmd]


def run_local(files: dict[str, str], run: dict[str, Any], test_dirs: list[str]) -> dict[str, Any]:
    """Run the start check and the tests on these files. Returns {started, tests: {name: passed}, ...}."""
    timeout = int(run.get("timeout_s", 60))
    with tempfile.TemporaryDirectory(prefix="task-") as tmp:
        root = Path(tmp)
        _write(files, root)
        started = subprocess.run(_command(run["start_check"]), cwd=root, env=_env(root), capture_output=True,
                                 text=True, timeout=timeout)
        report = root / ".junit.xml"
        done = subprocess.run(_command(run["test"]) + [f"--junitxml={report}", *test_dirs], cwd=root,
                              env=_env(root), capture_output=True, text=True, timeout=timeout)
        cases = parse_junit(report.read_text(encoding="utf-8")) if report.exists() else []
        tests = {c["name"]: c["passed"] for c in cases}
        where = {c["name"]: c["suite"] for c in cases}
        return {"started": started.returncode == 0, "start_error": started.stderr[-500:] if started.returncode else "",
                "exit_code": done.returncode, "tests": tests, "where": where,
                "output": done.stdout[-1500:] if not tests else ""}


def _failing(result: dict[str, Any], where: str) -> set[str]:
    return {name for name, ok in result["tests"].items() if not ok and result["where"].get(name) == where}


def validate(task_id: str, runner=run_local, workers: int = 4) -> dict[str, Any]:
    m = tasks.manifest(task_id)
    run, dirs = m["run"], [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR]
    repo = tasks.repo_files(task_id)
    suite = {**tasks.visible_tests(task_id), **tasks.hidden_tests(task_id)}
    ladder = (m.get("stages") or {}).get("fix", {}).get("bugs") or [b["id"] for b in m["bugs"]]

    # Every variant to run: clean, each bug alone, all of the ladder's bugs, and the ladder minus each bug.
    variants: dict[str, list[dict[str, Any]]] = {"clean": []}
    variants.update({f"bug:{b['id']}": [b] for b in m["bugs"]})
    ladder_bugs = [tasks.bug(task_id, i) for i in ladder]
    variants["ladder"] = ladder_bugs
    variants.update({f"without:{b['id']}": [x for x in ladder_bugs if x is not b] for b in ladder_bugs})
    files: dict[str, dict[str, str]] = {}
    apply_errors: dict[str, str] = {}
    for key, bugs in variants.items():
        try:
            files[key] = {**tasks.apply_bugs(repo, bugs), **suite}
        except tasks.TaskError as exc:
            apply_errors[key] = str(exc)
    with ThreadPoolExecutor(max_workers=workers) as pool:          # independent runs, each in its own folder
        results = dict(zip(files, pool.map(lambda key: runner(files[key], run, dirs), files)))

    problems: list[str] = []
    clean = results["clean"]
    clean_ok = clean["started"] and bool(clean["tests"]) and all(clean["tests"].values())
    if not clean_ok:
        problems.append("The clean project must start and pass every test: "
                        + (clean["start_error"] or ", ".join(n for n, ok in clean["tests"].items() if not ok)
                           or clean["output"]))
    names = set(clean["tests"])
    hidden_names = {n for n in names if clean["where"].get(n) == tasks.HIDDEN_DIR}

    bug_reports = []
    for b in m["bugs"]:
        key = f"bug:{b['id']}"
        if key in apply_errors:
            bug_reports.append({"id": b["id"], "ok": False, "issues": [apply_errors[key]]})
            continue
        r, issues = results[key], []
        unknown = set(b["hidden_tests"]) - hidden_names
        if unknown:
            issues.append(f"declares hidden tests that don't exist: {sorted(unknown)}")
        hidden_failing, visible_failing = _failing(r, tasks.HIDDEN_DIR), _failing(r, tasks.VISIBLE_DIR)
        if not r["started"]:
            issues.append("the app doesn't start with this bug")
        if not hidden_failing:
            issues.append("no hidden test fails")
        elif hidden_failing != set(b["hidden_tests"]):
            issues.append(f"hidden tests failing {sorted(hidden_failing)}, declared {sorted(b['hidden_tests'])}")
        if bool(visible_failing) != bool(b["visible_fails"]):
            issues.append(f"visible tests {'fail' if visible_failing else 'pass'}, but the ticket says they "
                          f"{'fail' if b['visible_fails'] else 'pass'}")
        bug_reports.append({"id": b["id"], "ok": not issues, "issues": issues,
                            "hidden_failing": sorted(hidden_failing), "visible_failing": sorted(visible_failing),
                            "difficulty": b["difficulty"], "estimate": _estimate(b, hidden_failing, visible_failing)})

    # The stage's ladder: every bug at once, and each one fixable on its own.
    combined_issues = [msg for key, msg in apply_errors.items() if key == "ladder" or key.startswith("without:")]
    if not combined_issues:
        together = results["ladder"]
        if not together["started"] or _failing(together, tasks.HIDDEN_DIR) != {t for b in ladder_bugs for t in b["hidden_tests"]}:
            combined_issues.append("with every bug injected, the failing hidden tests aren't exactly the declared ones")
        for b in ladder_bugs:
            rest = [x for x in ladder_bugs if x is not b]
            still = _failing(results[f"without:{b['id']}"], tasks.HIDDEN_DIR)
            if still & set(b["hidden_tests"]) or still != {t for x in rest for t in x["hidden_tests"]}:
                combined_issues.append(f"fixing {b['id']} alone doesn't make exactly its hidden tests pass")
    problems += combined_issues
    return {"task": task_id, "version": m["version"], "fingerprint": tasks.fingerprint(task_id),
            "clean_ok": clean_ok, "tests": {"visible": len(names - hidden_names), "hidden": len(hidden_names)},
            "bugs": bug_reports, "ladder": ladder, "combined_ok": not combined_issues, "problems": problems,
            "ok": clean_ok and not combined_issues and all(r["ok"] for r in bug_reports)}


def _estimate(b: dict[str, Any], hidden_failing: set[str], visible_failing: set[str]) -> int:
    """A first difficulty estimate until real solve rates exist: 1 when a visible test already shows the
    bug, 2 when the candidate must reproduce it themselves. The declared difficulty stays authoritative."""
    return 1 if visible_failing else 2
