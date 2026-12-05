"""A candidate's coding workspace for one interview (the Fix stage), on top of a runner.

    open_workspace()    a box made from the task's base, holding the repo with the stage's bugs injected
                        plus the visible tests; returns the state the interview keeps
    list_files / read_file / write_file / delete_file
    run_tests()         runs the visible tests and reads the results from a JUnit report
    changes()           the candidate's changes against the starting files (for replay and grading)
    close_workspace()   deletes the box
    run_suite()         a one-off box for a fixed set of files (final grading, build item 10)
    run_variants()      a one-off box running the same tests on several versions of the code (how strong
                        a candidate's own tests are: do they catch bugs seeded into a reference solution?)

Hidden tests never enter a candidate's box; grading runs them in a separate, fresh one. Calls that
resume a timed-out Vercel session update state["box"], so callers save the state after each call.
The test and start commands come from the task's manifest (stacks.py fills them in); a JavaScript task's
boxes run the helper scripts below with Node, so its sandbox needs no Python.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import random
import secrets
from typing import Any

from app.workspace import stacks, tasks
from app.workspace.junit import parse_junit
from app.workspace.runner import (INTERVIEW_MAX_S, Box, LocalRunner, SandboxError, SandboxGone, SandboxNotFound,
                                  VercelSandboxRunner, clean_path, get_runner)

REPORT_DIR = ".talentops"                      # results the server reads; hidden from the candidate
IGNORED_DIRS = (".git", REPORT_DIR, "__pycache__", ".pytest_cache", "node_modules")
MAX_FILE_BYTES = 200_000
MAX_FILES = 300
OUTPUT_SHOWN = 8_000                           # characters of test output shown to the candidate
VARIANT_TIMEOUT_S = 30                         # one variant's test run in run_variants()

# Lists every project file with its content in one command (works the same in every runner).
_SNAPSHOT = r"""
import json, os, sys
skip, limit, out = set(sys.argv[1].split(",")), int(sys.argv[2]), {}
for base, dirs, names in os.walk("."):
    dirs[:] = sorted(d for d in dirs if d not in skip)
    for n in sorted(names):
        p = os.path.join(base, n)[2:]
        if os.path.getsize(p) <= limit:
            try:
                out[p] = open(p, encoding="utf-8").read()
            except UnicodeDecodeError:
                out[p] = None
        else:
            out[p] = None
os.makedirs(sys.argv[3], exist_ok=True)
json.dump(out, open(os.path.join(sys.argv[3], "snapshot.json"), "w"))
"""
# The same in Node, for a JavaScript task's boxes (newlines read as Python's text mode reads them).
_SNAPSHOT_JS = r"""
const fs = require("fs"), path = require("path");
const [skipArg, limitArg, outDir] = process.argv.slice(1);
const skip = new Set(skipArg.split(",")), limit = Number(limitArg), out = {};
const decoder = new TextDecoder("utf-8", { fatal: true });
const walk = (dir) => {
  const entries = fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  for (const e of entries) {
    const p = dir === "." ? e.name : dir + "/" + e.name;
    if (e.isDirectory()) { if (!skip.has(e.name)) walk(p); continue; }
    if (!e.isFile()) continue;
    if (fs.statSync(p).size > limit) { out[p] = null; continue; }
    try { out[p] = decoder.decode(fs.readFileSync(p)).replace(/\r\n?/g, "\n"); } catch { out[p] = null; }
  }
};
walk(".");
fs.mkdirSync(outDir, { recursive: true });
fs.writeFileSync(path.join(outDir, "snapshot.json"), JSON.stringify(out));
"""


def content_hash(text: str) -> str:
    """What the editor compares to know a file is saved (the browser computes the same: SHA-256, 16 hex)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


_hash = content_hash


def candidate_path(path: str) -> str:
    """A path the candidate may write: inside the project and not in a folder the system uses."""
    p = clean_path(path)
    if p.split("/")[0] in IGNORED_DIRS or "__pycache__" in p.split("/"):
        raise SandboxError(f"Files can't be written under {p.split('/')[0]}.")
    return p


def runner_for(state: dict[str, Any]):
    """The runner a workspace was opened with."""
    if state["runner"] == "local":
        current = get_runner()               # refuses the local runner in production
        if not isinstance(current, LocalRunner):
            raise SandboxError("This workspace was opened with the local runner, which isn't available here.")
        return current
    return VercelSandboxRunner(base_store=None)


async def open_workspace(room_id: str, task_id: str, bug_ids: list[str], *, minutes: int,
                         runner: Any = None, prefix: str = "iv") -> dict[str, Any]:
    runner = runner or get_runner()
    m = tasks.manifest(task_id)
    files = tasks.workspace_files(task_id, bug_ids)              # validated bugs only, no hidden tests
    box = await _create_from_base(runner, m["stack"], f"{prefix}-{room_id}", persistent=True,
                                  timeout_s=min(int(minutes) * 60 + 600, INTERVIEW_MAX_S),
                                  files=tasks.base_files(task_id))
    try:
        await runner.write_files(box, files)
        # One fresh commit, so the history can't show where the bugs were put (when the box has git).
        await runner.run(box, ["sh", "-c", "command -v git >/dev/null 2>&1 || exit 0; git init -q && git add -A && "
                               "git -c user.name=TalentOps -c user.email=workspace@talentops.local commit -q -m 'Initial commit'"],
                         timeout_s=60)
    except Exception:
        await runner.destroy(box)
        raise
    return {"runner": runner.kind, "box": box.to_dict(), "task_id": task_id, "task_version": m["version"],
            "fingerprint": tasks.fingerprint(task_id), "bugs": list(bug_ids),
            "opened_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "initial": {path: _hash(text) for path, text in files.items()}}


async def _create_from_base(runner: Any, stack: dict[str, Any], name: str, *, persistent: bool, timeout_s: int,
                            files: dict[str, str] | None = None) -> Box:
    """A locked-down box from the stack's base snapshot (`files`: a JavaScript task's package.json and
    package-lock.json); a base that has disappeared is rebuilt once."""
    snapshot_id = await runner.ensure_base(stack, files)
    try:
        return await runner.create(name, snapshot_id=snapshot_id, network=False, timeout_s=timeout_s, persistent=persistent)
    except (SandboxNotFound, SandboxGone):
        if not snapshot_id:
            raise
        runner.forget_base(stack, files)
        return await runner.create(name, snapshot_id=await runner.ensure_base(stack, files), network=False,
                                   timeout_s=timeout_s, persistent=persistent)


def _modules(box: Box) -> str:
    """Where a JavaScript task's packages are in this box: node_modules beside the project."""
    return f"{box.home}/node_modules"


def _helper(task_id: str, box: Box, script_py: str, script_js: str) -> list[str]:
    """A helper script run inline: with Node in a JavaScript task's box, else with the box's Python."""
    if tasks.language(task_id) == stacks.JAVASCRIPT:
        return ["node", "-e", script_js]
    return [box.python, "-c", script_py]


def _box(state: dict[str, Any]) -> Box:
    return Box.from_dict(state["box"])


async def _snapshot(state: dict[str, Any], runner: Any = None) -> dict[str, str | None]:
    runner = runner or runner_for(state)
    box = _box(state)
    result = await runner.run(box, _helper(state["task_id"], box, _SNAPSHOT, _SNAPSHOT_JS)
                              + [",".join(IGNORED_DIRS), str(MAX_FILE_BYTES), REPORT_DIR], timeout_s=60)
    if not result.ok:
        raise SandboxError(f"Couldn't list the workspace files: {result.stderr[-300:]}")
    data = await runner.read_file(box, f"{REPORT_DIR}/snapshot.json")
    state["box"] = box.to_dict()
    return json.loads(data or "{}")


async def list_files(state: dict[str, Any], runner: Any = None) -> list[dict[str, Any]]:
    files = await _snapshot(state, runner)
    return [{"path": p, "size": len(t) if t is not None else None, "editable": t is not None,
             "changed": state["initial"].get(p) != (_hash(t) if t is not None else None)}
            for p, t in sorted(files.items())][:MAX_FILES]


async def current_files(state: dict[str, Any], runner: Any = None) -> dict[str, str]:
    """Every text file in the project as it is now."""
    return {p: t for p, t in (await _snapshot(state, runner)).items() if t is not None}


async def read_file(state: dict[str, Any], path: str, runner: Any = None) -> str | None:
    runner = runner or runner_for(state)
    box = _box(state)
    text = await runner.read_file(box, candidate_path(path))
    state["box"] = box.to_dict()
    return text


async def write_file(state: dict[str, Any], path: str, content: str, runner: Any = None) -> None:
    if len(content.encode("utf-8")) > MAX_FILE_BYTES:
        raise SandboxError("That file is too large.")
    runner = runner or runner_for(state)
    box = _box(state)
    await runner.write_files(box, {candidate_path(path): content})
    state["box"] = box.to_dict()


async def delete_file(state: dict[str, Any], path: str, runner: Any = None) -> None:
    runner = runner or runner_for(state)
    box = _box(state)
    await runner.run(box, ["rm", "-f", "--", candidate_path(path)], timeout_s=30)
    state["box"] = box.to_dict()


async def run_tests(state: dict[str, Any], runner: Any = None) -> dict[str, Any]:
    """Run the visible tests the way the candidate's "Run tests" button does."""
    runner = runner or runner_for(state)
    box = _box(state)
    run = tasks.manifest(state["task_id"])["run"]
    report = f"{REPORT_DIR}/junit.xml"
    # Never show a previous run's results; the folder must exist (Node's test runner doesn't make it).
    await runner.run(box, ["sh", "-c", 'mkdir -p "$0" && rm -f "$1"', REPORT_DIR, report], timeout_s=30)
    cmd = stacks.test_command(run, python=box.python, modules=_modules(box), report=report, tests=[tasks.VISIBLE_DIR])
    result = await runner.run(box, cmd, timeout_s=int(run.get("timeout_s", 60)))
    cases = parse_junit(await runner.read_file(box, report) or "", root=box.root)
    state["box"] = box.to_dict()
    output = (result.stdout + ("\n" + result.stderr if result.stderr.strip() else "")).strip()
    return {"ok": result.ok, "exit_code": result.exit_code, "timed_out": result.timed_out,
            "duration_ms": result.duration_ms, "total": len(cases),
            "passed": sum(c["passed"] for c in cases), "failed": sum(not c["passed"] and not c["skipped"] for c in cases),
            "tests": [{k: c[k] for k in ("name", "module", "passed", "skipped", "message")} for c in cases],
            "output": output if len(output) <= OUTPUT_SHOWN else "…" + output[-OUTPUT_SHOWN:]}


async def changes(state: dict[str, Any], runner: Any = None) -> dict[str, Any]:
    """What the candidate changed, as a unified diff against the starting files."""
    current = await _snapshot(state, runner)
    start = tasks.workspace_files(state["task_id"], state["bugs"], require_validated=False)
    same_task = tasks.fingerprint(state["task_id"]) == state.get("fingerprint")
    changed = sorted(p for p in current if p in start and current[p] != start[p])
    added = sorted(p for p in current if p not in start)
    deleted = sorted(p for p in start if p not in current)
    patch = "".join(
        "".join(difflib.unified_diff((start.get(p) or "").splitlines(True), (current.get(p) or "").splitlines(True),
                                     fromfile=f"a/{p}", tofile=f"b/{p}"))
        for p in changed + added + deleted)
    return {"changed": changed, "added": added, "deleted": deleted, "patch": patch[:200_000],
            "files": {p: current[p] for p in changed + added if current[p] is not None},
            "task_changed": not same_task}


async def close_workspace(state: dict[str, Any], runner: Any = None) -> None:
    runner = runner or runner_for(state)
    await runner.destroy(_box(state))


async def run_suite(task_id: str, files: dict[str, str], test_dirs: list[str], *, name: str,
                    runner: Any = None) -> dict[str, Any]:
    """Run tests on a fixed set of files in a fresh box that is deleted afterwards (final grading)."""
    runner = runner or get_runner()
    m = tasks.manifest(task_id)
    box = await _create_from_base(runner, m["stack"], name, persistent=False, timeout_s=10 * 60,
                                  files=tasks.base_files(task_id))
    try:
        # The report's folder must exist: Node's test runner doesn't make it (pytest and Vitest do).
        await runner.write_files(box, {**files, f"{REPORT_DIR}/.keep": ""})
        report = f"{REPORT_DIR}/junit.xml"
        cmd = stacks.test_command(m["run"], python=box.python, modules=_modules(box), report=report, tests=test_dirs)
        result = await runner.run(box, cmd, timeout_s=int(m["run"].get("timeout_s", 60)))
        started = await runner.run(box, stacks.start_command(m["run"], python=box.python, modules=_modules(box)),
                                   timeout_s=60)
        cases = parse_junit(await runner.read_file(box, report) or "", root=box.root)
    finally:
        await runner.destroy(box)
    return {"started": started.ok, "timed_out": result.timed_out, "cases": cases,
            "output": (result.stdout + result.stderr)[-OUTPUT_SHOWN:]}


# Runs the tests once per variant, each in its own folder, and notes which runs timed out. spec["cmd"] is
# the task's test command (stacks.template) with {report} and {tests} still to fill in.
_VARIANTS = r"""
import json, os, subprocess, sys
spec = json.load(open(sys.argv[1]))
timed_out = {}
for folder in spec["folders"]:
    report = os.path.abspath(os.path.join(spec["reports"], folder + ".xml"))
    cmd = [p for c in spec["cmd"] for p in (spec["paths"] if c == "{tests}" else [c.replace("{report}", report)])]
    try:
        subprocess.run(cmd, cwd=os.path.join(spec["root"], folder), timeout=spec["timeout"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        timed_out[folder] = False
    except subprocess.TimeoutExpired:
        timed_out[folder] = True
json.dump(timed_out, open(os.path.join(spec["reports"], "variants.json"), "w"))
"""
# The same in Node (a .cjs file, so a project with "type": "module" doesn't change how it loads).
_VARIANTS_JS = r"""
const fs = require("fs"), path = require("path"), { spawnSync } = require("child_process");
const spec = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const timedOut = {};
for (const folder of spec.folders) {
  const report = path.resolve(spec.reports, folder + ".xml");
  const cmd = spec.cmd.flatMap((c) => (c === "{tests}" ? spec.paths : [c.split("{report}").join(report)]));
  const r = spawnSync(cmd[0], cmd.slice(1), { cwd: path.join(spec.root, folder), timeout: spec.timeout * 1000,
                                               stdio: "ignore", killSignal: "SIGKILL" });
  timedOut[folder] = Boolean(r.error && r.error.code === "ETIMEDOUT");
}
fs.writeFileSync(path.join(spec.reports, "variants.json"), JSON.stringify(timedOut));
"""


async def run_variants(task_id: str, variants: dict[str, dict[str, str]], test_paths: list[str], *, name: str,
                       runner: Any = None) -> dict[str, dict[str, Any]]:
    """Run the same tests on several versions of the code, in one fresh box that is deleted afterwards.
    Each variant gets a folder with a random name, and they run in a random order, so a test can't tell
    from where it runs which version it's looking at. Returns {variant: {"cases", "timed_out", "ran"}}."""
    runner = runner or get_runner()
    m = tasks.manifest(task_id)
    folders = {v: secrets.token_hex(4) for v in variants}
    order = list(folders.values())
    random.SystemRandom().shuffle(order)
    box = await _create_from_base(runner, m["stack"], name, persistent=False, timeout_s=10 * 60,
                                  files=tasks.base_files(task_id))
    js = stacks.language(m["stack"]) == stacks.JAVASCRIPT
    try:
        files = {f"v/{folders[v]}/{p}": t for v, vf in variants.items() for p, t in vf.items()}
        spec = {"folders": order, "root": "v", "reports": REPORT_DIR, "timeout": VARIANT_TIMEOUT_S,
                "paths": stacks.test_paths(test_paths, m["run"].get("test_glob")),
                "cmd": stacks.template(m["run"]["test"], python=box.python, modules=_modules(box))}
        script = f"{REPORT_DIR}/variants.cjs" if js else f"{REPORT_DIR}/variants.py"
        files[f"{REPORT_DIR}/variants_spec.json"] = json.dumps(spec)
        files[script] = _VARIANTS_JS if js else _VARIANTS
        await runner.write_files(box, files)
        await runner.run(box, ["node" if js else box.python, script, f"{REPORT_DIR}/variants_spec.json"],
                         timeout_s=min(9 * 60, len(order) * (VARIANT_TIMEOUT_S + 5) + 60))
        try:
            timed_out = json.loads(await runner.read_file(box, f"{REPORT_DIR}/variants.json") or "{}")
        except ValueError:
            timed_out = {}
        out = {}
        for v, folder in folders.items():
            cases = parse_junit(await runner.read_file(box, f"{REPORT_DIR}/{folder}.xml") or "",
                                root=f"{box.root}/v/{folder}")
            # "ran": the variant's run finished or hit its own time limit (not cut off with the whole box)
            out[v] = {"cases": cases, "timed_out": bool(timed_out.get(folder)), "ran": folder in timed_out}
    finally:
        await runner.destroy(box)
    return out
