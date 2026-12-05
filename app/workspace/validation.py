"""Proving a task's bugs and features (plan §7, "Bug Forge", step 2), with a local test runner.

A bug is kept only if all of these hold:
  - the clean project passes every visible and hidden test, and the app starts;
  - with the bug, the app still starts and exactly its declared hidden tests fail;
  - visible tests fail with the bug exactly when the ticket says they should (visible_fails);
  - all of the stage's bugs apply together, and each one can be fixed on its own: undoing just
    that bug makes its hidden tests pass while the others still fail.

A feature (the Build stage) is kept only if all of these hold:
  - the clean project fails at least one of its acceptance tests (there is something to build);
  - its reference solution applies to the clean project and to the one the candidate starts from (with
    the Fix stage's bugs), starts, and passes every visible, hidden and acceptance test;
  - with the Fix stage's bugs on top of the reference, every acceptance test still passes (a candidate
    can build the feature without having fixed the bugs) and each bug breaks exactly its hidden tests
    (so the candidate's own tests can be run against each bug on the reference: test strength);
  - each mutant (a planted bug in the reference) starts, passes every visible and hidden test and breaks
    at least one acceptance test. Mutants that don't are reported and left out.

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
    # Each feature: the clean project and the reference, with the ladder's bugs and each of them on top of
    # it, and every mutant; these runs add the acceptance tests.
    acceptance = tasks.acceptance_tests(task_id)
    feature_dirs = [*dirs, tasks.ACCEPTANCE_DIR]
    feature_runs: set[str] = set()
    for f in m.get("features") or []:
        reference = {"id": f"{f['id']} (reference)", "edits": f["reference"]}
        plan: dict[str, list[dict[str, Any]]] = {"clean": [], "reference": [reference], "ladder": [reference, *ladder_bugs]}
        plan.update({f"bug:{b['id']}": [reference, b] for b in ladder_bugs})
        plan.update({f"mutant:{x['id']}": [reference, {"id": f"{f['id']}/{x['id']}", "edits": x["edits"]}] for x in f["mutants"]})
        for name, edits in plan.items():
            key = f"feature:{f['id']}:{name}"
            try:
                files[key] = {**tasks.apply_bugs(repo, edits), **suite, **acceptance}
                feature_runs.add(key)
            except tasks.TaskError as exc:
                apply_errors[key] = str(exc)
        try:        # the candidate builds it on the project they start from, the Fix stage's bugs still in it
            tasks.apply_bugs(tasks.apply_bugs(repo, ladder_bugs), [reference])
        except tasks.TaskError as exc:
            apply_errors[f"feature:{f['id']}:on-start"] = str(exc)
    with ThreadPoolExecutor(max_workers=workers) as pool:          # independent runs, each in its own folder
        results = dict(zip(files, pool.map(lambda key: runner(files[key], run, feature_dirs if key in feature_runs else dirs),
                                           files)))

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
    features = [_feature(f, results, apply_errors, ladder_bugs) for f in m.get("features") or []]
    problems += [f"Feature {f['id']}: {issue}" for f in features for issue in f["issues"]]
    return {"task": task_id, "version": m["version"], "fingerprint": tasks.fingerprint(task_id),
            "clean_ok": clean_ok, "tests": {"visible": len(names - hidden_names), "hidden": len(hidden_names),
                                            "acceptance": len({t for f in m.get("features") or [] for t in f["acceptance_tests"]})},
            "bugs": bug_reports, "ladder": ladder, "combined_ok": not combined_issues, "features": features,
            "problems": problems,
            "ok": clean_ok and not combined_issues and all(r["ok"] for r in bug_reports) and all(f["ok"] for f in features)}


def _passing(result: dict[str, Any], where: str) -> set[str]:
    return {name for name, ok in result["tests"].items() if ok and result["where"].get(name) == where}


def _feature(f: dict[str, Any], results: dict[str, Any], apply_errors: dict[str, str],
             ladder_bugs: list[dict[str, Any]]) -> dict[str, Any]:
    """The proof for one feature (see the module's docstring). Mutants that fail are reported and dropped;
    the feature itself fails when its reference or its acceptance tests don't hold."""
    key = f"feature:{f['id']}:"
    issues = [msg for k, msg in apply_errors.items() if k.startswith(key) and ":mutant:" not in k]
    wanted = set(f["acceptance_tests"])
    report: dict[str, Any] = {"id": f["id"], "acceptance_tests": sorted(wanted)}
    if issues:
        return {**report, "ok": False, "issues": issues, "mutants": []}
    clean, reference, ladder = results[key + "clean"], results[key + "reference"], results[key + "ladder"]
    known = {n for n, w in reference["where"].items() if w == tasks.ACCEPTANCE_DIR}
    if wanted - known:
        issues.append(f"declares acceptance tests that don't exist: {sorted(wanted - known)}")
    failing_clean = _failing(clean, tasks.ACCEPTANCE_DIR) & wanted
    if not failing_clean:
        issues.append("the clean project already passes every acceptance test")
    if not reference["started"] or not reference["tests"] or not all(reference["tests"].values()):
        issues.append("the reference must start and pass every test: "
                      + (reference["start_error"] or ", ".join(n for n, ok in reference["tests"].items() if not ok)
                         or reference["output"]))
    if _failing(ladder, tasks.ACCEPTANCE_DIR) & wanted:
        issues.append("with the Fix stage's bugs in the code, the reference fails acceptance tests: "
                      + ", ".join(sorted(_failing(ladder, tasks.ACCEPTANCE_DIR) & wanted)))
    for b in ladder_bugs:
        hidden = _failing(results[key + f"bug:{b['id']}"], tasks.HIDDEN_DIR)
        if hidden != set(b["hidden_tests"]):
            issues.append(f"on the reference, bug {b['id']} breaks hidden tests {sorted(hidden)}, "
                          f"not exactly its own {sorted(b['hidden_tests'])}")
    mutants = []
    for x in f["mutants"]:
        k = key + f"mutant:{x['id']}"
        if k in apply_errors:
            mutants.append({"id": x["id"], "ok": False, "issues": [apply_errors[k]]})
            continue
        r, problems = results[k], []
        breaks = _failing(r, tasks.ACCEPTANCE_DIR) & wanted
        if not r["started"]:
            problems.append("the app doesn't start with this mutant")
        if _failing(r, tasks.VISIBLE_DIR) or _failing(r, tasks.HIDDEN_DIR):
            problems.append("it breaks visible or hidden tests, not only the feature: "
                            + ", ".join(sorted(_failing(r, tasks.VISIBLE_DIR) | _failing(r, tasks.HIDDEN_DIR))))
        if not breaks:
            problems.append("no acceptance test catches it")
        mutants.append({"id": x["id"], "ok": not problems, "issues": problems, "breaks": sorted(breaks)})
    if not any(x["ok"] for x in mutants):
        issues.append("no mutant is usable, so the strength of the candidate's tests couldn't be measured")
    return {**report, "ok": not issues, "issues": issues, "failing_without": sorted(failing_clean),
            "passing_without": sorted(_passing(clean, tasks.ACCEPTANCE_DIR) & wanted), "mutants": mutants}


def _estimate(b: dict[str, Any], hidden_failing: set[str], visible_failing: set[str]) -> int:
    """A first difficulty estimate until real solve rates exist: 1 when a visible test already shows the
    bug, 2 when the candidate must reproduce it themselves. The declared difficulty stays authoritative."""
    return 1 if visible_failing else 2
