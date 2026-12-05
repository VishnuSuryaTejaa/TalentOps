"""Task bank: coding tasks for the Read, Fix and Build stages, kept server-side under app/tasks/<task_id>/.

    manifest.json          stack, run commands, competencies with anchors, the bugs (Fix), the questions
                           about the code (Read) and the features (Build)
    forge.json             more bugs, made by Bug Forge (scripts/bug_forge.py), merged into the manifest's
    assistant_policy.json  what the AI assistant may do in each stage
    repo/                  the clean project; every test passes
    tests/visible/         shipped to the candidate as tests/
    tests/hidden/          grading only, as tests_hidden/; never leaves the server
    tests/acceptance/      a feature's acceptance tests, as tests_acceptance/; grading only
    validation.json        the validator's proof, tied to the task's fingerprint
    base/                  a JavaScript task's package.json and package-lock.json: the packages its
                           sandbox base installs (runner.ensure_base), with every version locked
    calibration.json       real solve rates per bug, from graded interviews (forge.calibrate); not part of
                           the fingerprint, so it can be refreshed without proving the task again

A bug is a list of exact text edits ({file, find, replace}); each `find` must occur exactly once,
so a bug always applies the same way. A feature has a reference solution (edits to the clean repo)
and mutants: edits to the reference that each break one of the ticket's rules, planted to measure
how strong the candidate's own tests are. Bugs and features may only be used in an interview once
scripts/validate_task.py has proved them (validation.json, tied to the task's fingerprint).

The Fix stage's tickets come from a ladder: one bug per ticket, at the difficulties of the base ladder
(stages.fix.bugs). The validator proves the base ladder and others that mix in variants of the same
difficulty, and each interview gets one of them (controller.tickets_for), so a leaked answer doesn't
carry over to the next candidate.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.workspace import stacks

TASKS_DIR = Path(__file__).resolve().parent.parent / "tasks"
VISIBLE_DIR, HIDDEN_DIR = "tests", "tests_hidden"     # where each test set lands in a workspace
ACCEPTANCE_DIR = "tests_acceptance"                   # a feature's acceptance tests, in grading boxes only
# What the candidate never sees of a bug: where it is and what we'll ask about it. Even the id and
# the staff title name the cause ("Discount boundary"), so the candidate gets only the ticket text.
SECRET_BUG_FIELDS = ("id", "title", "edits", "hidden_tests", "root_cause", "probes", "visible_fails", "category",
                     "difficulty", "source", "operator", "estimate", "where")
FORGE_FILE, CALIBRATION_FILE = "forge.json", "calibration.json"
# Files a candidate could use to change how tests run or what they report (pytest's settings, a JavaScript
# project's package.json and test configuration); grading uses the official copies.
PROTECTED_NAMES = stacks.ALL_PROTECTED


class TaskError(ValueError):
    pass


def _dir(task_id: str) -> Path:
    d = (TASKS_DIR / task_id).resolve()
    if d.parent != TASKS_DIR or not (d / "manifest.json").is_file():
        raise TaskError(f"Unknown task: {task_id}")
    return d


def _read_tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(root.rglob("*")) if p.is_file() and "__pycache__" not in p.parts
            and "node_modules" not in p.parts}


def task_ids() -> list[str]:
    return sorted(p.parent.name for p in TASKS_DIR.glob("*/manifest.json"))


@lru_cache(maxsize=16)
def _manifest(task_id: str, mtime: float, forge_mtime: float) -> dict[str, Any]:
    data = json.loads((_dir(task_id) / "manifest.json").read_text(encoding="utf-8"))
    forged = forge_record(task_id)
    if forged:
        data["bugs"] = [*data.get("bugs", []), *({**b, "source": "forge"} for b in forged.get("bugs") or [])]
    check_manifest(data)
    return data


def _mtime(path: Path) -> float:
    return path.stat().st_mtime if path.is_file() else 0.0


def manifest(task_id: str) -> dict[str, Any]:
    """The task's manifest, with the bugs Bug Forge made (forge.json) after the hand-written ones."""
    d = _dir(task_id)
    data = _manifest(task_id, _mtime(d / "manifest.json"), _mtime(d / FORGE_FILE))
    return json.loads(json.dumps(data))     # a copy callers can change


def forge_record(task_id: str) -> dict[str, Any] | None:
    """What Bug Forge wrote for this task: its bugs, and what it tried and threw away."""
    path = _dir(task_id) / FORGE_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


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
    features = [f["id"] for f in m.get("features") or []]
    if len(features) != len(set(features)):
        raise TaskError("Feature ids must be unique.")
    for f in m.get("features") or []:
        for key in ("ticket", "acceptance_tests", "reference", "mutants"):
            if key not in f:
                raise TaskError(f"Feature {f['id']} is missing '{key}'.")
        if not f["reference"] or not f["acceptance_tests"]:
            raise TaskError(f"Feature {f['id']} needs a reference solution and at least one acceptance test.")
        mutants = [x["id"] for x in f["mutants"]]
        if len(mutants) != len(set(mutants)) or any(not x.get("edits") for x in f["mutants"]):
            raise TaskError(f"Feature {f['id']}: every mutant needs a unique id and at least one edit.")
    questions = [q["id"] for q in (m.get("read") or {}).get("questions") or []]
    if len(questions) != len(set(questions)):
        raise TaskError("Read question ids must be unique.")
    for q in (m.get("read") or {}).get("questions") or []:
        if not q.get("text") or not q.get("looks_for"):
            raise TaskError(f"Read question {q['id']} needs its text and what a good answer covers (looks_for).")
    for stage in (m.get("stages") or {}).values():
        unknown = set(stage.get("bugs") or []) - set(ids)
        if unknown:
            raise TaskError(f"A stage lists unknown bugs: {sorted(unknown)}")
        unknown = (set(stage.get("features") or []) - set(features)) | (set(stage.get("questions") or []) - set(questions))
        if unknown:
            raise TaskError(f"A stage lists unknown features or questions: {sorted(unknown)}")
    weights = sum(c.get("weight", 0) for c in m["competencies"])
    if abs(weights - 1) > 0.01:
        raise TaskError("Competency weights must add up to 1.")


def language(task_id: str) -> str:
    """The task's language: "python" or "javascript" (stacks.py)."""
    return stacks.language(manifest(task_id)["stack"])


def base_files(task_id: str) -> dict[str, str]:
    """A JavaScript task's package.json and package-lock.json, which its sandbox base installs ({} for a
    Python task, whose packages are the manifest's stack.install)."""
    root = _dir(task_id) / "base"
    return _read_tree(root) if root.is_dir() else {}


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


def acceptance_tests(task_id: str) -> dict[str, str]:
    """Server only: a feature's acceptance tests, for checking a submission and for grading."""
    root = _dir(task_id) / "tests" / "acceptance"
    return {f"{ACCEPTANCE_DIR}/{k}": v for k, v in _read_tree(root).items()} if root.is_dir() else {}


def is_test_file(path: str, lang: str | None = None) -> bool:
    """A test file by its name: test_*.py and *_test.py (pytest), *.test.js and *.spec.js (JavaScript).
    With no language, either kind counts."""
    return stacks.is_test_file(path, lang)


def module_of(path: str, lang: str | None = None) -> str:
    """How a JUnit report names a test file: tests/test_orders.py → tests.test_orders (pytest); a
    JavaScript test file keeps its path."""
    return stacks.module_of(path, lang)


def official_tests(task_id: str) -> dict[str, dict[str, Any]]:
    """Every official test by name, with its module and whether it's hidden. Read from the test files
    themselves, so a test that never ran (because its module failed to import) still counts."""
    lang = language(task_id)
    out: dict[str, dict[str, Any]] = {}
    for hidden, files in ((False, visible_tests(task_id)), (True, hidden_tests(task_id))):
        for path, text in sorted(files.items()):
            if is_test_file(path, lang):
                for name in sorted(stacks.test_names(text, lang)):
                    out[name] = {"module": module_of(path, lang), "hidden": hidden}
    return out


def _results(cases: list[dict[str, Any]], tests: dict[str, dict[str, Any]], lang: str) -> dict[str, bool]:
    seen: dict[str, bool] = {}
    for c in cases:
        name = stacks.case_name(c["name"], lang)       # parametrised tests: every case must pass
        o = tests.get(name)
        if o and (c["module"] == o["module"] or c["module"].startswith(o["module"] + ".")):
            seen[name] = seen.get(name, True) and bool(c["passed"])
    return {name: seen.get(name, False) for name in tests}


def official_results(task_id: str, cases: list[dict[str, Any]], hidden_only: bool = False) -> dict[str, bool]:
    """Pass or fail for every official test, from a run's JUnit cases. Only cases from the official
    test modules count (a candidate's own test can't stand in for one by sharing its name), and an
    official test that didn't run (its module failed to import, the run timed out) counts as failed."""
    return _results(cases, {n: o for n, o in official_tests(task_id).items() if o["hidden"] or not hidden_only},
                    language(task_id))


def acceptance_results(task_id: str, feature_id: str, cases: list[dict[str, Any]]) -> dict[str, bool]:
    """Pass or fail for each of a feature's acceptance tests (a test that didn't run counts as failed)."""
    lang = language(task_id)
    modules: dict[str, str] = {}
    for path, text in acceptance_tests(task_id).items():
        if is_test_file(path, lang):
            for name in stacks.test_names(text, lang):
                modules[name] = module_of(path, lang)
    wanted = feature(task_id, feature_id)["acceptance_tests"]
    return _results(cases, {name: {"module": modules.get(name, "")} for name in wanted}, lang)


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
    """Changes whenever the manifest, the forged bugs, the code, any test or a JavaScript task's locked
    packages change (validation must then be redone). The calibration isn't part of it."""
    d = _dir(task_id)
    forged = {FORGE_FILE: (d / FORGE_FILE).read_text(encoding="utf-8")} if (d / FORGE_FILE).is_file() else {}
    forged.update({f"base/{k}": v for k, v in base_files(task_id).items()})
    h = hashlib.sha256()
    for name, text in sorted({**{"manifest.json": (d / "manifest.json").read_text(encoding="utf-8")}, **forged,
                              **{f"repo/{k}": v for k, v in repo_files(task_id).items()},
                              **visible_tests(task_id), **hidden_tests(task_id), **acceptance_tests(task_id)}.items()):
        h.update(name.encode() + b"\0" + text.encode() + b"\0")
    return h.hexdigest()


def validation(task_id: str) -> dict[str, Any] | None:
    path = _dir(task_id) / "validation.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _proof(task_id: str) -> dict[str, Any] | None:
    """The validator's report, when it's for this exact version of the task and the clean project passed."""
    v = validation(task_id)
    return v if v and v.get("fingerprint") == fingerprint(task_id) and v.get("clean_ok") else None


def validated_ladders(task_id: str) -> list[list[str]]:
    """The ladders (one bug per Fix ticket) the validator proved for this exact version of the task, the
    base ladder first. A record from before ladders were proved has only the base one."""
    v = _proof(task_id)
    if not v:
        return []
    if "ladders" not in v:
        return [list(v.get("ladder") or [])] if v.get("combined_ok") else []
    ok = {b["id"] for b in v.get("bugs") or [] if b.get("ok")}
    return [list(x["bugs"]) for x in v["ladders"] if x.get("ok") and set(x["bugs"]) <= ok]


def validated_bugs(task_id: str) -> list[str]:
    """Bugs proven by the validator for this exact version of the task: each on its own and in a ladder."""
    v = _proof(task_id)
    if not v:
        return []
    in_ladders = {b for ladder in validated_ladders(task_id) for b in ladder}
    return [b["id"] for b in v.get("bugs") or [] if b.get("ok") and b["id"] in in_ladders]


@lru_cache(maxsize=16)
def _calibration(task_id: str, mtime: float) -> dict[str, Any]:
    path = _dir(task_id) / CALIBRATION_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def calibration(task_id: str) -> dict[str, Any]:
    """Solve rates from graded interviews, per bug (forge.calibrate); {} until it has been run."""
    return json.loads(json.dumps(_calibration(task_id, _mtime(_dir(task_id) / CALIBRATION_FILE))))


def retired_bugs(task_id: str) -> set[str]:
    """Bugs the calibration took out of use: far easier or harder than their ticket's place in the ladder."""
    return {b for b, c in (calibration(task_id).get("bugs") or {}).items() if c.get("retired")}


def level(task_id: str, bug_id: str) -> int:
    """A bug's difficulty as interviews have shown it (the calibration), or as declared until then."""
    c = (calibration(task_id).get("bugs") or {}).get(bug_id) or {}
    return int(c.get("difficulty") or bug(task_id, bug_id)["difficulty"])


def slots(task_id: str) -> list[int]:
    """The difficulty of each Fix ticket, from the base ladder."""
    m = manifest(task_id)
    base = (m.get("stages") or {}).get("fix", {}).get("bugs") or [b["id"] for b in m["bugs"]]
    return [int(bug(task_id, b)["difficulty"]) for b in base]


def usable_ladders(task_id: str) -> list[list[str]]:
    """The validated ladders an interview can get: those without a retired bug."""
    retired = retired_bugs(task_id)
    return [x for x in validated_ladders(task_id) if not set(x) & retired]


def validated_features(task_id: str) -> list[str]:
    """Features proven by the validator: the reference passes everything, with or without the Fix stage's
    bugs, and every mutant kept breaks at least one acceptance test."""
    v = _proof(task_id)
    return [f["id"] for f in (v or {}).get("features") or [] if f.get("ok")]


def feature_proof(task_id: str, feature_id: str) -> dict[str, Any]:
    """What the validator found for a feature: the acceptance tests the project fails without it, and
    which acceptance tests each mutant breaks ({} when it isn't validated)."""
    v = _proof(task_id)
    return next((f for f in (v or {}).get("features") or [] if f["id"] == feature_id and f.get("ok")), {})


def feature(task_id: str, feature_id: str) -> dict[str, Any]:
    found = next((f for f in manifest(task_id).get("features") or [] if f["id"] == feature_id), None)
    if found is None:
        raise TaskError(f"Unknown feature {feature_id} in {task_id}.")
    return found


def feature_ticket(task_id: str, feature_id: str) -> dict[str, str]:
    """What the candidate sees of a feature: its ticket, never the tests, the reference or the mutants."""
    t = feature(task_id, feature_id)["ticket"]
    return {"title": t["title"], "body": t["body"]}


def reference_files(task_id: str, feature_id: str, bug_ids: list[str] | None = None) -> dict[str, str]:
    """The repo with the feature's reference solution (and, optionally, bugs injected on top of it)."""
    f = feature(task_id, feature_id)
    files = apply_bugs(repo_files(task_id), [{"id": f"{feature_id} (reference)", "edits": f["reference"]}])
    return apply_bugs(files, [bug(task_id, b) for b in bug_ids or []])


def read_questions(task_id: str) -> list[dict[str, Any]]:
    """The Read stage's questions about the code, in the order the stage asks them."""
    m = manifest(task_id)
    questions = {q["id"]: q for q in (m.get("read") or {}).get("questions") or []}
    order = ((m.get("stages") or {}).get("read") or {}).get("questions") or list(questions)
    return [questions[q] for q in order if q in questions]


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


def grading_files(task_id: str, candidate_files: dict[str, str], acceptance: bool = False) -> dict[str, str]:
    """The candidate's final files, with the official test files and test configuration restored (a
    candidate's own conftest.py, pytest settings or *.pth/sitecustomize files can't alter the results),
    plus the hidden tests (and, with `acceptance`, the features' acceptance tests). Nothing of theirs can
    sit among the hidden or acceptance tests."""
    official = repo_files(task_id)
    kept = {p: t for p, t in candidate_files.items()
            if p.rsplit("/", 1)[-1] not in PROTECTED_NAMES and not p.endswith(".pth")
            and not p.startswith((f"{HIDDEN_DIR}/", f"{ACCEPTANCE_DIR}/"))}
    restored = {p: t for p, t in official.items() if p.rsplit("/", 1)[-1] in PROTECTED_NAMES}
    return {**kept, **restored, **visible_tests(task_id), **hidden_tests(task_id),
            **(acceptance_tests(task_id) if acceptance else {})}


def summary(task_id: str) -> dict[str, Any]:
    """Staff-facing overview (includes difficulty and where each bug came from, not root causes)."""
    m = manifest(task_id)
    proven = set(validated_bugs(task_id))
    alone = {b["id"] for b in (_proof(task_id) or {}).get("bugs") or [] if b.get("ok")}   # proved on its own
    features = set(validated_features(task_id))
    cal = calibration(task_id)
    ladders = validated_ladders(task_id)
    usable = usable_ladders(task_id)
    base = (m.get("stages") or {}).get("fix", {}).get("bugs") or [b["id"] for b in m["bugs"]]

    def solves(bug_id: str) -> dict[str, Any] | None:
        c = (cal.get("bugs") or {}).get(bug_id)
        return {k: c.get(k) for k in ("attempts", "solved", "rate", "difficulty", "retired", "reason",
                                      "median_minutes")} if c else None
    return {"id": m["id"], "version": m["version"], "title": m["title"], "summary": m.get("summary"),
            "stack": m["stack"], "stack_label": stacks.label(m["stack"]), "levels": m.get("levels"),
            "fingerprint": fingerprint(task_id)[:12],
            "competencies": [{k: c[k] for k in ("id", "name", "weight")} for c in m["competencies"]],
            "slots": slots(task_id),
            "ladders": {"validated": len(ladders), "usable": len(usable)},
            "calibrated_at": cal.get("computed_at"), "calibration_interviews": cal.get("interviews"),
            "bugs": [{"id": b["id"], "title": b["title"], "ticket_title": b["ticket"]["title"],
                      "difficulty": b["difficulty"], "validated": b["id"] in proven, "proved": b["id"] in alone,
                      "source": b.get("source") or "manual", "base": b["id"] in base,
                      "category": b.get("category"), "operator": b.get("operator"),
                      "estimate": (b.get("estimate") or {}).get("level"),
                      "in_ladders": sum(1 for x in ladders if b["id"] in x), "solves": solves(b["id"])}
                     for b in m["bugs"]],
            "features": [{"id": f["id"], "title": f.get("title") or f["ticket"]["title"], "mutants": len(f["mutants"]),
                          "validated": f["id"] in features} for f in m.get("features") or []],
            "read_questions": len((m.get("read") or {}).get("questions") or [])}
