"""Task bank: coding tasks for the Fix stage, kept server-side under app/tasks/<task_id>/.

    manifest.json          stack, run commands, competencies with anchors, and the bugs
    assistant_policy.json  what the AI assistant may do in each stage
    repo/                  the clean project; every test passes
    tests/visible/         shipped to the candidate as tests/
    tests/hidden/          grading only, as tests_hidden/; never leaves the server

A bug is a list of exact text edits ({file, find, replace}); each `find` must occur exactly once,
so a bug always applies the same way. A bug may only be used in an interview once
scripts/validate_task.py has proved it (validation.json, tied to the task's fingerprint).
"""
from __future__ import annotations

import ast
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

TASKS_DIR = Path(__file__).resolve().parent.parent / "tasks"
VISIBLE_DIR, HIDDEN_DIR = "tests", "tests_hidden"     # where each test set lands in a workspace
# What the candidate never sees of a bug: where it is and what we'll ask about it. Even the id and
# the staff title name the cause ("Discount boundary"), so the candidate gets only the ticket text.
SECRET_BUG_FIELDS = ("id", "title", "edits", "hidden_tests", "root_cause", "probes", "visible_fails", "category",
                     "difficulty")
# Files a candidate could use to change how tests run or what they report; grading uses the official copies.
PROTECTED_NAMES = ("conftest.py", "pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini", "sitecustomize.py",
                   "usercustomize.py")


class TaskError(ValueError):
    pass


def _dir(task_id: str) -> Path:
    d = (TASKS_DIR / task_id).resolve()
    if d.parent != TASKS_DIR or not (d / "manifest.json").is_file():
        raise TaskError(f"Unknown task: {task_id}")
    return d


def _read_tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}


def task_ids() -> list[str]:
    return sorted(p.parent.name for p in TASKS_DIR.glob("*/manifest.json"))


@lru_cache(maxsize=16)
def _manifest(task_id: str, mtime: float) -> dict[str, Any]:
    data = json.loads((_dir(task_id) / "manifest.json").read_text(encoding="utf-8"))
    check_manifest(data)
    return data


def manifest(task_id: str) -> dict[str, Any]:
    path = _dir(task_id) / "manifest.json"
    return json.loads(json.dumps(_manifest(task_id, path.stat().st_mtime)))     # a copy callers can change


def check_manifest(m: dict[str, Any]) -> None:
    """Structural checks; validate_task.py proves the bugs actually behave."""
    for key in ("id", "version", "title", "stack", "run", "competencies", "bugs"):
        if key not in m:
            raise TaskError(f"manifest.json is missing '{key}'.")
    ids = [b["id"] for b in m["bugs"]]
    if len(ids) != len(set(ids)):
        raise TaskError("Bug ids must be unique.")
    for b in m["bugs"]:
        for key in ("ticket", "edits", "hidden_tests", "visible_fails", "root_cause", "difficulty"):
            if key not in b:
                raise TaskError(f"Bug {b['id']} is missing '{key}'.")
        if not b["edits"] or not b["hidden_tests"]:
            raise TaskError(f"Bug {b['id']} needs at least one edit and one hidden test.")
    for stage in (m.get("stages") or {}).values():
        unknown = set(stage.get("bugs") or []) - set(ids)
        if unknown:
            raise TaskError(f"A stage lists unknown bugs: {sorted(unknown)}")
    weights = sum(c.get("weight", 0) for c in m["competencies"])
    if abs(weights - 1) > 0.01:
        raise TaskError("Competency weights must add up to 1.")


def bug(task_id: str, bug_id: str) -> dict[str, Any]:
    found = next((b for b in manifest(task_id)["bugs"] if b["id"] == bug_id), None)
    if found is None:
        raise TaskError(f"Unknown bug {bug_id} in {task_id}.")
    return found


def repo_files(task_id: str) -> dict[str, str]:
    return _read_tree(_dir(task_id) / "repo")


def visible_tests(task_id: str) -> dict[str, str]:
    return {f"{VISIBLE_DIR}/{k}": v for k, v in _read_tree(_dir(task_id) / "tests" / "visible").items()}


def hidden_tests(task_id: str) -> dict[str, str]:
    """Server only: for grading and validation, never for the candidate's workspace."""
    return {f"{HIDDEN_DIR}/{k}": v for k, v in _read_tree(_dir(task_id) / "tests" / "hidden").items()}


def is_test_file(path: str) -> bool:
    """pytest's default test file names: test_*.py and *_test.py."""
    name = path.rsplit("/", 1)[-1]
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def module_of(path: str) -> str:
    """tests/test_orders.py → tests.test_orders: how pytest's JUnit report names a test file."""
    return (path[:-3] if path.endswith(".py") else path).replace("/", ".")


def official_tests(task_id: str) -> dict[str, dict[str, Any]]:
    """Every official test by name, with its module and whether it's hidden. Read from the test files
    themselves, so a test that never ran (because its module failed to import) still counts."""
    out: dict[str, dict[str, Any]] = {}
    for hidden, files in ((False, visible_tests(task_id)), (True, hidden_tests(task_id))):
        for path, text in sorted(files.items()):
            if is_test_file(path):
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                        out[node.name] = {"module": module_of(path), "hidden": hidden}
    return out


def official_results(task_id: str, cases: list[dict[str, Any]], hidden_only: bool = False) -> dict[str, bool]:
    """Pass or fail for every official test, from a run's JUnit cases. Only cases from the official
    test modules count (a candidate's own test can't stand in for one by sharing its name), and an
    official test that didn't run (its module failed to import, the run timed out) counts as failed."""
    official = {n: o for n, o in official_tests(task_id).items() if o["hidden"] or not hidden_only}
    seen: dict[str, bool] = {}
    for c in cases:
        name = c["name"].split("[", 1)[0]                 # parametrised tests: every case must pass
        o = official.get(name)
        if o and (c["module"] == o["module"] or c["module"].startswith(o["module"] + ".")):
            seen[name] = seen.get(name, True) and bool(c["passed"])
    return {name: seen.get(name, False) for name in official}


def assistant_policy(task_id: str) -> dict[str, Any]:
    path = _dir(task_id) / "assistant_policy.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def apply_bugs(files: dict[str, str], bugs: list[dict[str, Any]]) -> dict[str, str]:
    """Inject bugs into a copy of the files. Every edit must match its file exactly once."""
    out = dict(files)
    for b in bugs:
        for e in b["edits"]:
            text = out.get(e["file"])
            if text is None:
                raise TaskError(f"Bug {b['id']}: {e['file']} doesn't exist.")
            n = text.count(e["find"])
            if n != 1:
                raise TaskError(f"Bug {b['id']}: the text to change appears {n} times in {e['file']}, not once.")
            out[e["file"]] = text.replace(e["find"], e["replace"])
    return out


def fingerprint(task_id: str) -> str:
    """Changes whenever the manifest, the code or any test changes (validation must then be redone)."""
    d = _dir(task_id)
    h = hashlib.sha256()
    for name, text in sorted({**{"manifest.json": (d / "manifest.json").read_text(encoding="utf-8")},
                              **{f"repo/{k}": v for k, v in repo_files(task_id).items()},
                              **visible_tests(task_id), **hidden_tests(task_id)}.items()):
        h.update(name.encode() + b"\0" + text.encode() + b"\0")
    return h.hexdigest()


def validation(task_id: str) -> dict[str, Any] | None:
    path = _dir(task_id) / "validation.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def validated_bugs(task_id: str) -> list[str]:
    """Bugs proven by the validator for this exact version of the task."""
    v = validation(task_id)
    if not v or v.get("fingerprint") != fingerprint(task_id) or not v.get("clean_ok"):
        return []
    return [b["id"] for b in v.get("bugs") or [] if b.get("ok")] if v.get("combined_ok") else []


def ticket(task_id: str, bug_id: str) -> dict[str, str]:
    """What the candidate sees of a bug: the customer-style ticket, nothing else."""
    t = bug(task_id, bug_id)["ticket"]
    return {"title": t["title"], "body": t["body"]}


def workspace_files(task_id: str, bug_ids: list[str], require_validated: bool = True) -> dict[str, str]:
    """The candidate's starting workspace: the repo with these bugs injected, plus the visible tests.
    Hidden tests, the manifest, root causes and probes are never part of it."""
    if require_validated:
        unproven = set(bug_ids) - set(validated_bugs(task_id))
        if unproven:
            raise TaskError(f"These bugs haven't been validated for this version of {task_id}: {sorted(unproven)}")
    return {**apply_bugs(repo_files(task_id), [bug(task_id, b) for b in bug_ids]), **visible_tests(task_id)}


def grading_files(task_id: str, candidate_files: dict[str, str]) -> dict[str, str]:
    """The candidate's final files, with the official test files and test configuration restored (a
    candidate's own conftest.py, pytest settings or *.pth/sitecustomize files can't alter the results),
    plus the hidden tests. Nothing of theirs can sit among the hidden tests."""
    official = repo_files(task_id)
    kept = {p: t for p, t in candidate_files.items()
            if p.rsplit("/", 1)[-1] not in PROTECTED_NAMES and not p.endswith(".pth")
            and not p.startswith(f"{HIDDEN_DIR}/")}
    restored = {p: t for p, t in official.items() if p.rsplit("/", 1)[-1] in PROTECTED_NAMES}
    return {**kept, **restored, **visible_tests(task_id), **hidden_tests(task_id)}


def summary(task_id: str) -> dict[str, Any]:
    """Staff-facing overview (includes difficulty, not root causes)."""
    m = manifest(task_id)
    proven = set(validated_bugs(task_id))
    return {"id": m["id"], "version": m["version"], "title": m["title"], "summary": m.get("summary"),
            "stack": m["stack"], "levels": m.get("levels"), "fingerprint": fingerprint(task_id)[:12],
            "competencies": [{k: c[k] for k in ("id", "name", "weight")} for c in m["competencies"]],
            "bugs": [{"id": b["id"], "title": b["title"], "difficulty": b["difficulty"], "validated": b["id"] in proven}
                     for b in m["bugs"]]}
