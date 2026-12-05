"""Proving a task's bugs, the sets of bugs interviews draw from (ladders) and its features (plan §7,
"Bug Forge", step 2), with a local test runner.

A bug is kept only if all of these hold:
  - the clean project passes every visible and hidden test, and the app starts;
  - with the bug, the app still starts and exactly its declared hidden tests fail;
  - visible tests fail with the bug exactly when the ticket says they should (visible_fails);
  - for every feature: its reference solution can be built on the code with the bug in it, and with the
    reference built the bug still breaks exactly its hidden tests and no acceptance test (a candidate can
    build the feature without having fixed the bug, and their own tests can be run against the bug on the
    reference: test strength).

A ladder is the set of bugs one interview gets, one per ticket of the Fix stage, at the difficulties of
the task's base ladder (stages.fix.bugs). It's kept only if all of its bugs are kept, they apply together,
each one can be fixed on its own (undoing just that bug makes its hidden tests pass while the others still
fail), and every feature's acceptance tests pass on the reference with all of them in the code. The base
ladder comes first; the others mix in variants (forged or hand-written bugs of the same difficulty, whose
hidden tests don't overlap), chosen so every usable bug appears in one, up to MAX_LADDERS.

A feature (the Build stage) is kept only if all of these hold:
  - the clean project fails at least one of its acceptance tests (there is something to build);
  - its reference solution applies to the clean project, starts, and passes every visible, hidden and
    acceptance test;
  - each mutant (a planted bug in the reference) starts, passes every visible and hidden test and breaks
    at least one acceptance test. Mutants that don't are reported and left out.

The local runner executes the task's own (trusted) code in a temporary folder, with a minimal
environment so no secrets reach it. The Vercel Sandbox runner (build item 7) replaces it for
candidate code. A JavaScript task's packages are installed once on this machine (runner.local_base) and
linked in beside each run's project folder.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app.workspace import stacks, tasks
from app.workspace.junit import parse_junit
from app.workspace.runner import local_base, minimal_env

MAX_LADDERS = 12
WORKERS = max(2, min(8, (os.cpu_count() or 4) - 2))   # runs side by side, each a couple of Python processes


def _write(files: dict[str, str], root: Path) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _env(root: Path, home: Path) -> dict[str, str]:
    return {**minimal_env(str(home)), "PYTHONPATH": str(root)}


def run_spec(task_id: str, **overrides: Any) -> dict[str, Any]:
    """The task's run settings for run_local(): its manifest's `run`, its language and, for a JavaScript
    task, where its packages are installed on this machine (installed the first time)."""
    from app.config import settings
    m = tasks.manifest(task_id)
    lang = stacks.language(m["stack"])
    modules = ""
    if lang == stacks.JAVASCRIPT:
        bases = Path(getattr(settings, "WORKSPACE_DIR", "data/workspaces")).resolve() / "_bases"
        modules = str(local_base(bases, m["stack"], tasks.base_files(task_id)) / "node_modules")
    return {**m["run"], **overrides, "language": lang, "modules": modules}


def run_local(files: dict[str, str], run: dict[str, Any], test_dirs: list[str]) -> dict[str, Any]:
    """Run the start check and the tests on these files (`run` from run_spec(), or a Python task's
    manifest `run`).
    Returns {started, timed_out, tests: {name: passed}, where: {name: test folder}, messages: {name: why it failed}, ...}."""
    timeout = int(run.get("timeout_s", 60))
    lang = run.get("language") or stacks.PYTHON
    with tempfile.TemporaryDirectory(prefix="task-") as tmp:
        top = Path(tmp)
        root = top / "project" if lang == stacks.JAVASCRIPT else top     # node_modules sits beside the project
        _write(files, root)
        modules = str(top / "node_modules")
        if lang == stacks.JAVASCRIPT:
            if not run.get("modules"):
                raise tasks.TaskError("A JavaScript task's runs need its packages: use validation.run_spec().")
            (top / "node_modules").symlink_to(run["modules"], target_is_directory=True)
        report = top / ".junit.xml"
        env = _env(root, top)
        try:
            started = subprocess.run(stacks.start_command(run, python=sys.executable, modules=modules), cwd=root,
                                     env=env, capture_output=True, text=True, timeout=timeout)
            done = subprocess.run(stacks.test_command(run, python=sys.executable, modules=modules, report=str(report),
                                                      tests=test_dirs),
                                  cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"started": False, "timed_out": True, "start_error": f"timed out after {timeout} s", "exit_code": None,
                    "tests": {}, "where": {}, "messages": {}, "output": ""}
        cases = parse_junit(report.read_text(encoding="utf-8"), root=str(root)) if report.exists() else []
        name = (lambda c: stacks.case_name(c["name"], lang)) if lang == stacks.JAVASCRIPT else (lambda c: c["name"])
        return {"started": started.returncode == 0, "timed_out": False,
                "start_error": (started.stderr or started.stdout)[-500:] if started.returncode else "",
                "exit_code": done.returncode,
                "tests": {name(c): c["passed"] for c in cases}, "where": {name(c): c["suite"] for c in cases},
                "messages": {name(c): c["message"] for c in cases if not c["passed"]},
                "output": (done.stdout + done.stderr)[-1500:] if not cases else ""}


def run_many(jobs: dict[str, tuple[dict[str, str], list[str]]], run: dict[str, Any], runner=run_local,
             workers: int = WORKERS) -> dict[str, dict[str, Any]]:
    """Independent runs in parallel, each in its own folder: {name: (files, test folders)} → {name: result}.
    Runs with the same files and folders (the same pair of bugs reached from two ladders) happen once."""
    digest = {name: hashlib.sha256(json.dumps([sorted(files.items()), dirs]).encode()).hexdigest()
              for name, (files, dirs) in jobs.items()}
    unique = {d: jobs[name] for name, d in reversed(list(digest.items()))}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        done = dict(zip(unique, pool.map(lambda d: runner(unique[d][0], run, unique[d][1]), unique)))
    return {name: done[d] for name, d in digest.items()}


def _failing(result: dict[str, Any], where: str) -> set[str]:
    return {name for name, ok in result["tests"].items() if not ok and result["where"].get(name) == where}


def _passing(result: dict[str, Any], where: str) -> set[str]:
    return {name for name, ok in result["tests"].items() if ok and result["where"].get(name) == where}


class _Jobs:
    """The runs to make: each is the clean project with some bugs (or a reference) applied, plus test files."""

    def __init__(self, repo: dict[str, str]) -> None:
        self.repo, self.jobs, self.errors = repo, {}, {}

    def add(self, key: str, edits: list[dict[str, Any]], dirs: list[str], tests: dict[str, str]) -> None:
        try:
            self.jobs[key] = ({**tasks.apply_bugs(self.repo, edits), **tests}, dirs)
        except tasks.TaskError as exc:
            self.errors[key] = str(exc)

    def check(self, key: str, *layers: list[dict[str, Any]]) -> None:
        """Only that the edits apply, layer after layer (nothing runs)."""
        try:
            files = self.repo
            for layer in layers:
                files = tasks.apply_bugs(files, layer)
        except tasks.TaskError as exc:
            self.errors[key] = str(exc)


def validate(task_id: str, runner=run_local, workers: int = WORKERS, max_ladders: int = MAX_LADDERS) -> dict[str, Any]:
    m = tasks.manifest(task_id)
    run, dirs = run_spec(task_id), [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR]
    repo = tasks.repo_files(task_id)
    suite = {**tasks.visible_tests(task_id), **tasks.hidden_tests(task_id)}
    acceptance = tasks.acceptance_tests(task_id)
    feature_dirs, feature_tests = [*dirs, tasks.ACCEPTANCE_DIR], {**suite, **acceptance}
    features = m.get("features") or []
    refs = {f["id"]: {"id": f"{f['id']} (reference)", "edits": f["reference"]} for f in features}
    base_ids = (m.get("stages") or {}).get("fix", {}).get("bugs") or [b["id"] for b in m["bugs"]]

    # Every bug alone, and on each feature's reference; each feature clean, as the reference, and its mutants.
    first = _Jobs(repo)
    first.add("clean", [], dirs, suite)
    for b in m["bugs"]:
        first.add(f"bug:{b['id']}", [b], dirs, suite)
    for f in features:
        ref = refs[f["id"]]
        first.add(f"feature:{f['id']}:clean", [], feature_dirs, feature_tests)
        first.add(f"feature:{f['id']}:reference", [ref], feature_dirs, feature_tests)
        for x in f["mutants"]:
            first.add(f"feature:{f['id']}:mutant:{x['id']}", [ref, {"id": f"{f['id']}/{x['id']}", "edits": x["edits"]}],
                      feature_dirs, feature_tests)
        for b in m["bugs"]:
            first.add(f"feature:{f['id']}:bug:{b['id']}", [ref, b], feature_dirs, feature_tests)
            first.check(f"feature:{f['id']}:on-start:{b['id']}", [b], [ref])   # built on the code with the bug in it
    results = run_many(first.jobs, run, runner, workers)

    problems: list[str] = []
    clean = results["clean"]
    clean_ok = clean["started"] and bool(clean["tests"]) and all(clean["tests"].values())
    if not clean_ok:
        problems.append("The clean project must start and pass every test: "
                        + (clean["start_error"] or ", ".join(n for n, ok in clean["tests"].items() if not ok)
                           or clean["output"]))
    names = set(clean["tests"])
    hidden_names = {n for n in names if clean["where"].get(n) == tasks.HIDDEN_DIR}
    bug_reports = [_bug(b, results, first.errors, hidden_names, features) for b in m["bugs"]]
    usable = {r["id"] for r in bug_reports if r["ok"]}

    # The ladders: the base one, then mixes of usable bugs at the same difficulties.
    by_id = {b["id"]: b for b in m["bugs"]}
    base = [by_id[i] for i in base_ids]
    ladders = choose_ladders(repo, base, [b for b in m["bugs"] if b["id"] in usable], list(refs.values()),
                             max_ladders) if clean_ok else [base]
    second = _Jobs(repo)
    for k, ladder in enumerate(ladders):
        second.add(f"ladder:{k}", ladder, dirs, suite)
        for b in ladder:
            second.add(f"ladder:{k}:without:{b['id']}", [x for x in ladder if x is not b], dirs, suite)
        for f in features:
            second.add(f"feature:{f['id']}:ladder:{k}", [refs[f["id"]], *ladder], feature_dirs, feature_tests)
            second.check(f"feature:{f['id']}:ladder-start:{k}", ladder, [refs[f["id"]]])
    results.update(run_many(second.jobs, run, runner, workers))
    ladder_reports = [_ladder(k, ladder, results, second.errors, usable, features) for k, ladder in enumerate(ladders)]
    base_ok = bool(ladder_reports) and ladder_reports[0]["ok"]
    if not base_ok:
        problems += [f"The base ladder: {issue}" for issue in (ladder_reports[0]["issues"] if ladder_reports else [])]

    feature_reports = [_feature(f, results, first.errors) for f in features]
    problems += [f"Feature {f['id']}: {issue}" for f in feature_reports for issue in f["issues"]]
    problems += [f"Bug {b['id']}: {issue}" for b in bug_reports for issue in b["issues"]]
    own = [r for r in bug_reports if r["source"] != "forge"]
    return {"task": task_id, "version": m["version"], "fingerprint": tasks.fingerprint(task_id),
            "clean_ok": clean_ok, "tests": {"visible": len(names - hidden_names), "hidden": len(hidden_names),
                                            "acceptance": len({t for f in features for t in f["acceptance_tests"]})},
            "bugs": bug_reports, "ladder": base_ids, "combined_ok": base_ok, "ladders": ladder_reports,
            "features": feature_reports, "problems": problems,
            # Forged bugs that fail are reported and simply not used; the task itself is sound when the clean
            # project, its hand-written bugs, the base ladder and its features are.
            "ok": clean_ok and base_ok and all(r["ok"] for r in own) and all(f["ok"] for f in feature_reports)}


def _bug(b: dict[str, Any], results: dict[str, Any], errors: dict[str, str], hidden_names: set[str],
         features: list[dict[str, Any]]) -> dict[str, Any]:
    source = b.get("source") or "manual"
    key = f"bug:{b['id']}"
    if key in errors:
        return {"id": b["id"], "source": source, "ok": False, "issues": [errors[key]]}
    r, issues = results[key], []
    unknown = set(b["hidden_tests"]) - hidden_names
    if unknown:
        issues.append(f"declares hidden tests that don't exist: {sorted(unknown)}")
    hidden_failing, visible_failing = _failing(r, tasks.HIDDEN_DIR), _failing(r, tasks.VISIBLE_DIR)
    if not r["started"]:
        issues.append("the app doesn't start with this bug" + (" (timed out)" if r.get("timed_out") else ""))
    if not hidden_failing:
        issues.append("no hidden test fails")
    elif hidden_failing != set(b["hidden_tests"]):
        issues.append(f"hidden tests failing {sorted(hidden_failing)}, declared {sorted(b['hidden_tests'])}")
    if bool(visible_failing) != bool(b["visible_fails"]):
        issues.append(f"visible tests {'fail' if visible_failing else 'pass'}, but the ticket says they "
                      f"{'fail' if b['visible_fails'] else 'pass'}")
    for f in features:
        k = f"feature:{f['id']}:bug:{b['id']}"
        if f"feature:{f['id']}:on-start:{b['id']}" in errors:
            issues.append(f"the {f['id']} feature's reference can't be built on the code with this bug in it")
        if k in errors:
            issues.append(f"the bug doesn't apply on top of the {f['id']} feature's reference")
            continue
        on_ref = results[k]
        hidden = _failing(on_ref, tasks.HIDDEN_DIR)
        if hidden != set(b["hidden_tests"]):
            issues.append(f"on the {f['id']} feature's reference it breaks hidden tests {sorted(hidden)}, "
                          f"not exactly its own {sorted(b['hidden_tests'])}")
        broken = _failing(on_ref, tasks.ACCEPTANCE_DIR) & set(f["acceptance_tests"])
        if broken:
            issues.append(f"with it in the code, the {f['id']} feature's reference fails acceptance tests: "
                          + ", ".join(sorted(broken)))
    return {"id": b["id"], "source": source, "ok": not issues, "issues": issues,
            "hidden_failing": sorted(hidden_failing), "visible_failing": sorted(visible_failing),
            "difficulty": b["difficulty"], "estimate": estimate(b["edits"], visible_failing, hidden_failing)["level"]}


def choose_ladders(repo: dict[str, str], base: list[dict[str, Any]], usable: list[dict[str, Any]],
                   references: list[dict[str, Any]], limit: int = MAX_LADDERS) -> list[list[dict[str, Any]]]:
    """The base ladder, then mixes of usable bugs: one per slot at the slot's difficulty, hidden tests that
    don't overlap, and edits that apply together (and with every feature's reference). Chosen greedily so
    the least-used bugs come in first and every usable bug appears in some ladder, up to `limit`."""
    slots = [b["difficulty"] for b in base]
    pools = [[b for b in usable if b["difficulty"] == level] for level in slots]
    fits: list[list[dict[str, Any]]] = []
    for combo in itertools.product(*pools):
        ids = [b["id"] for b in combo]
        tests = [set(b["hidden_tests"]) for b in combo]
        if len(set(ids)) < len(ids) or any(tests[i] & tests[j] for i in range(len(combo)) for j in range(i + 1, len(combo))):
            continue
        if ids != [b["id"] for b in base] and _applies(repo, list(combo), references):
            fits.append(list(combo))
    chosen, used = [list(base)], Counter(b["id"] for b in base)
    while fits and len(chosen) < limit:
        best = min(fits, key=lambda c: (sum(used[b["id"]] for b in c), [b["id"] for b in c]))
        fits.remove(best)
        chosen.append(best)
        used.update(b["id"] for b in best)
    return chosen


def _applies(repo: dict[str, str], bugs: list[dict[str, Any]], references: list[dict[str, Any]]) -> bool:
    try:
        with_bugs = tasks.apply_bugs(repo, bugs)
        for ref in references:
            tasks.apply_bugs(with_bugs, [ref])
            tasks.apply_bugs(repo, [ref, *bugs])
    except tasks.TaskError:
        return False
    return True


def _ladder(k: int, ladder: list[dict[str, Any]], results: dict[str, Any], errors: dict[str, str], usable: set[str],
            features: list[dict[str, Any]]) -> dict[str, Any]:
    issues = []
    unusable = [b["id"] for b in ladder if b["id"] not in usable]
    if unusable:
        issues.append(f"these bugs don't hold on their own: {', '.join(unusable)}")
    key = f"ladder:{k}"
    if key in errors:
        issues.append(errors[key])
    else:
        together = results[key]
        if not together["started"] or _failing(together, tasks.HIDDEN_DIR) != {t for b in ladder for t in b["hidden_tests"]}:
            issues.append("with every bug injected, the failing hidden tests aren't exactly the declared ones")
        for b in ladder:
            k2 = f"ladder:{k}:without:{b['id']}"
            if k2 in errors:
                issues.append(errors[k2])
                continue
            still = _failing(results[k2], tasks.HIDDEN_DIR)
            if still & set(b["hidden_tests"]) or still != {t for x in ladder if x is not b for t in x["hidden_tests"]}:
                issues.append(f"fixing {b['id']} alone doesn't make exactly its hidden tests pass")
    for f in features:
        k3 = f"feature:{f['id']}:ladder:{k}"
        if f"feature:{f['id']}:ladder-start:{k}" in errors or k3 in errors:
            issues.append(f"the {f['id']} feature's reference can't be built with these bugs in the code")
            continue
        broken = _failing(results[k3], tasks.ACCEPTANCE_DIR) & set(f["acceptance_tests"])
        if broken:
            issues.append(f"with these bugs in the code, the {f['id']} feature's reference fails acceptance tests: "
                          + ", ".join(sorted(broken)))
    return {"bugs": [b["id"] for b in ladder], "levels": [b["difficulty"] for b in ladder], "ok": not issues,
            "issues": issues}


def _feature(f: dict[str, Any], results: dict[str, Any], errors: dict[str, str]) -> dict[str, Any]:
    """The proof for one feature (see the module's docstring). Mutants that fail are reported and dropped;
    the feature itself fails when its reference or its acceptance tests don't hold."""
    key = f"feature:{f['id']}:"
    issues = [errors[k] for k in (key + "clean", key + "reference") if k in errors]
    wanted = set(f["acceptance_tests"])
    report: dict[str, Any] = {"id": f["id"], "acceptance_tests": sorted(wanted)}
    if issues:
        return {**report, "ok": False, "issues": issues, "mutants": []}
    clean, reference = results[key + "clean"], results[key + "reference"]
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
    mutants = []
    for x in f["mutants"]:
        k = key + f"mutant:{x['id']}"
        if k in errors:
            mutants.append({"id": x["id"], "ok": False, "issues": [errors[k]]})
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


def describe(report: dict[str, Any], usable_bugs: list[str], usable_features: list[str]) -> list[str]:
    """The validator's report as lines for a terminal (scripts/validate_task.py, scripts/bug_forge.py)."""
    lines = [f"{report['task']} v{report['version']} · fingerprint {report['fingerprint'][:12]} · "
             f"{report['tests']['visible']} visible + {report['tests']['hidden']} hidden tests",
             f"  clean project: {'passes every test' if report['clean_ok'] else 'FAILS: ' + report['problems'][0]}"]
    for b in report["bugs"]:
        tag = "forged" if b.get("source") == "forge" else "own   "
        detail = (f"breaks {len(b.get('hidden_failing', []))} hidden test(s); visible tests "
                  f"{'show it' if b.get('visible_failing') else 'pass'}; difficulty {b.get('difficulty')} "
                  f"(estimate {b.get('estimate')})") if b["ok"] else "; ".join(b["issues"])
        lines.append(f"  [{'ok  ' if b['ok'] else 'FAIL'}] {tag} {b['id']}: {detail}")
    ladders = report.get("ladders") or []
    good = [x for x in ladders if x["ok"]]
    lines.append(f"  ladders: {len(good)} of {len(ladders)} proved (each interview gets one; the first is the base "
                 f"ladder {' → '.join(report['ladder'])}: {'all together, each fixable alone' if report['combined_ok'] else 'FAILS'})")
    for k, x in enumerate(ladders):
        if not x["ok"] or k:
            lines.append(f"      [{'ok  ' if x['ok'] else 'FAIL'}] {' + '.join(x['bugs'])}"
                         + ("" if x["ok"] else f": {'; '.join(x['issues'])}"))
    for f in report.get("features") or []:
        lines.append(f"  [{'ok  ' if f['ok'] else 'FAIL'}] feature {f['id']}: "
                     + (f"{len(f['acceptance_tests'])} acceptance test(s), {len(f.get('failing_without') or [])} failing "
                        f"without it" if f["ok"] else "; ".join(f["issues"])))
        for x in f.get("mutants") or []:
            lines.append(f"      [{'ok  ' if x['ok'] else 'FAIL'}] mutant {x['id']}: "
                         + (f"caught by {', '.join(x['breaks'])}" if x["ok"] else "; ".join(x["issues"])))
    lines.append(f"  usable bugs ({len(usable_bugs)}): {', '.join(usable_bugs) or 'none'}")
    lines.append(f"  usable features: {', '.join(usable_features) or 'none'}")
    return lines


def _omission(edit: dict[str, str]) -> bool:
    """The edit only takes code away (a deleted call, check or update; a body left as `pass`)."""
    found = [line.strip() for line in edit["find"].splitlines() if line.strip()]
    kept = [line.strip() for line in edit["replace"].splitlines() if line.strip() and line.strip() != "pass"]
    return len(kept) < len(found) and all(line in found for line in kept)


def estimate(edits: list[dict[str, str]], visible_failing: set[str] | list[str],
             hidden_failing: set[str] | list[str]) -> dict[str, Any]:
    """A first difficulty (1 to 3) until real solve rates exist (forge.calibrate): one step harder when no
    visible test shows the bug (the candidate must reproduce it themselves), one more when its cause is
    something missing (no stack trace or step-through leads to it: the symptom is far from the cause), and
    one easier when three or more tests fail (the symptom is everywhere). The declared difficulty stays
    authoritative."""
    visible, failing = bool(visible_failing), len(visible_failing) + len(hidden_failing)
    far = bool(edits) and all(_omission(e) for e in edits)
    level = max(1, min(3, 1 + (not visible) + far - (failing >= 3)))
    reasons = ["a visible test already fails" if visible else "no visible test fails: they must reproduce it",
               *(["the cause is something missing, far from the symptom"] if far else []),
               f"{failing} test{'s' if failing != 1 else ''} fail" + (", so it shows everywhere" if failing >= 3 else "")]
    return {"level": level, "visible": visible, "far": far, "failing": failing, "reasons": reasons}
