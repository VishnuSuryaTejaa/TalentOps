"""JavaScript tasks (build item 19): what changes with a task's language (app/workspace/stacks.py), the
JUnit reports of Node's test runner and Vitest, choosing a task when scheduling, and the Node/Express and
React tasks end to end on the local runner.

The end-to-end tests use the packages scripts/validate_task.py installed under data/workspaces/_bases
(tests never download anything); without them, or without node, they are skipped."""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import shutil
from pathlib import Path

import pytest

from app.config import settings
from app.rooms import stages
from app.services import scoring
from app.services.interview_scheduler import task_choices, task_problem
from app.workspace import assistant, forge, grading, junit, service, stacks, tasks, validation
from app.workspace import runner as runners
from app.workspace.runner import LocalRunner

NODE, REACT, PY = "node-express-bookings", "react-support-inbox", "py-fastapi-orders"
NODE_LADDER = ["back-to-back-clash", "capacity-not-awaited", "schedule-drops-owner"]
REACT_LADDER = ["search-case", "index-keys", "stale-status"]
BASES = Path(__file__).resolve().parent.parent / "data" / "workspaces" / "_bases"


def run(coro):
    return asyncio.run(coro)


def installed(task_id: str) -> Path:
    """The folder the task's packages were installed in; the test is skipped without it."""
    if not shutil.which("node"):
        pytest.skip("node isn't installed")
    path = BASES / runners.base_key(tasks.manifest(task_id)["stack"], tasks.base_files(task_id))
    if not (path / ".ready").exists():
        pytest.skip(f"the packages of {task_id} aren't installed: run scripts/validate_task.py {task_id}")
    return path


@pytest.fixture
def local(tmp_path, monkeypatch):
    """A local runner whose JavaScript boxes link to the packages already installed (never npm)."""
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    built: dict[str, Path] = {}

    def use(task_id: str) -> LocalRunner:
        built[runners.base_key(tasks.manifest(task_id)["stack"], tasks.base_files(task_id))] = installed(task_id)
        return LocalRunner(tmp_path / "workspaces")

    monkeypatch.setattr(runners, "local_base", lambda bases, stack, files: built[runners.base_key(stack, files)])
    return use


# ── what changes with the language ───────────────────────────────────────────

JS_TESTS = '''import { describe, expect, it, test } from "vitest";
test("a plain name", () => {});
  it.only('single quotes', async () => {});
test(`a template`, () => {});
test(`made ${"up"} as it runs`, () => {});
describe("group", () => {
  it("inside a group", () => {});
});
const notATest = test;
'''


def test_a_tasks_language_decides_its_test_files_and_test_names():
    assert stacks.language({}) == "python" and stacks.language({"language": "JavaScript"}) == "javascript"
    assert stacks.is_test_file("tests/test_orders.py", "python") and not stacks.is_test_file("tests/test_orders.py", "javascript")
    assert stacks.is_test_file("tests/inbox.test.jsx", "javascript") and stacks.is_test_file("src/cart.spec.ts")
    assert not stacks.is_test_file("tests/inbox.jsx") and not stacks.is_test_file("tests/helpers.js")
    assert stacks.module_of("tests/test_orders.py") == "tests.test_orders"
    assert stacks.module_of("tests/bookings.test.js") == "tests/bookings.test.js"     # a report names it by its path

    assert stacks.test_names(JS_TESTS, "javascript") == {"a plain name", "single quotes", "a template", "inside a group"}
    py = "def test_a():\n    pass\n\nasync def test_b():\n    pass\n\ndef helper():\n    pass\n"
    assert stacks.test_names(py, "python") == {"test_a", "test_b"}
    assert stacks.test_names("def test_broken(:\n", "python") == set()
    assert stacks.case_name("group > inside a group", "javascript") == "inside a group"
    assert stacks.case_name("test_rounding[yen]", "python") == "test_rounding"

    assert stacks.candidate_copy("tests/bookings.test.js", "javascript") == "tests/bookings__candidate.test.js"
    assert stacks.candidate_copy("tests/inbox.test.jsx", "javascript") == "tests/inbox__candidate.test.jsx"
    assert stacks.candidate_copy("tests/test_orders.py", "python") == "tests/test_orders__candidate.py"
    assert stacks.original_of("tests/inbox__candidate.test.jsx") == "tests/inbox.test.jsx"
    assert stacks.label({"language": "javascript", "framework": "react"}) == "JavaScript · React"
    assert stacks.label(tasks.manifest(PY)["stack"]) == "Python · FastAPI"


def test_commands_get_the_interpreter_the_packages_the_report_and_the_tests():
    legacy = {"test": ["python", "-m", "pytest", "-q"]}                  # pytest's: report and tests at the end
    assert stacks.test_command(legacy, python="/venv/bin/python", modules="", report="r.xml",
                               tests=["tests", "tests_hidden"]) == [
        "/venv/bin/python", "-m", "pytest", "-q", "--junitxml=r.xml", "tests", "tests_hidden"]

    node = stacks.test_command(tasks.manifest(NODE)["run"], python="python3", modules="/box/node_modules",
                               report=".talentops/junit.xml", tests=["tests", "tests/extra.test.js"])
    assert node[:3] == ["node", "--test", "--test-isolation=none"]
    assert "--test-reporter-destination=.talentops/junit.xml" in node
    assert node[-2:] == ["tests/**/*.test.js", "tests/extra.test.js"]      # a folder becomes a pattern; a file stays

    react_run = tasks.manifest(REACT)["run"]
    react = stacks.test_command(react_run, python="python3", modules="/box/node_modules", report="r.xml",
                                tests=["tests", "tests_hidden"])
    assert react[:2] == ["node", "/box/node_modules/vitest/vitest.mjs"] and "--outputFile.junit=r.xml" in react
    assert react[-2:] == ["tests/", "tests_hidden/"]          # Vitest filters by path: "tests" would match tests_hidden
    assert stacks.start_command(react_run, python="python3", modules="/m")[:3] == ["node", "/m/vite/bin/vite.js", "build"]


# ── JUnit reports (trimmed from real runs) ───────────────────────────────────

NODE_REPORT = '''<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testcase name="passes" time="0.001" classname="test" file="{root}/tests/x.test.js"/>
  <testcase name="checks a value" time="0.002" classname="test" file="{root}/tests/x.test.js">
    <failure type="testCodeFailure" message="Expected values to be strictly equal:&#10;&#10;409 !== 201">
[Error [ERR_TEST_FAILURE]: Expected values to be strictly equal:

409 !== 201
] {{
  code: 'ERR_TEST_FAILURE',
  failureType: 'testCodeFailure',
  cause: AssertionError [ERR_ASSERTION]: Expected values to be strictly equal:
    code: 'ERR_ASSERTION',
}}
    </failure>
  </testcase>
  <testcase name="crashes" time="0.0002" classname="test" file="{root}/tests_hidden/y.test.js">
    <failure type="testCodeFailure" message="Cannot read properties of undefined (reading 'x')">
[Error [ERR_TEST_FAILURE]: Cannot read properties of undefined (reading 'x')] {{
  code: 'ERR_TEST_FAILURE',
  cause: TypeError: Cannot read properties of undefined (reading 'x')
}}
    </failure>
  </testcase>
</testsuites>'''

VITEST_REPORT = '''<?xml version="1.0" encoding="UTF-8" ?>
<testsuites name="vitest tests" tests="4" failures="3" errors="0">
  <testsuite name="tests/zz.test.jsx" tests="4" failures="3" errors="0" skipped="0">
    <testcase classname="tests/zz.test.jsx" name="group &gt; checks a value" time="0.008">
      <failure message="expected 1 to be 2 // Object.is equality" type="AssertionError">AssertionError: expected 1 to be 2</failure>
    </testcase>
    <testcase classname="tests/zz.test.jsx" name="crashes" time="0.0006">
      <failure message="Cannot read properties of undefined (reading &apos;x&apos;)" type="TypeError">TypeError: …</failure>
    </testcase>
    <testcase classname="tests_hidden/zz.test.jsx" name="finds a missing checkbox" time="0.1">
      <failure message="Unable to find an accessible element with the role &quot;checkbox&quot;" type="TestingLibraryElementError">…</failure>
    </testcase>
    <testcase classname="tests_hidden/zz.test.jsx" name="passes" time="0.01"></testcase>
  </testsuite>
</testsuites>'''

PYTEST_REPORT = '''<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">
<testcase classname="tests.test_orders" name="test_total" time="0.01"><failure message="assert 2 == 3">…</failure></testcase>
<testcase classname="tests_hidden.test_grading" name="test_import" time="0.01"><failure message="ImportError: no module">…</failure></testcase>
<testcase classname="tests.test_orders" name="test_setup" time="0.01"><error message="fixture 'db' not found">…</error></testcase>
</testsuite></testsuites>'''


def _short(cases):
    return [(c["name"], c["suite"], c["module"], c["passed"], c["error"], c["assertion"]) for c in cases]


def test_reports_name_the_test_file_and_tell_a_failed_check_from_a_crash(tmp_path):
    real = tmp_path.resolve() / "real"
    (real / "workspace").mkdir(parents=True)
    (tmp_path.resolve() / "link").symlink_to(real, target_is_directory=True)
    root = str(tmp_path.resolve() / "link" / "workspace")            # the box's path, through a symlink (macOS /var)
    node = junit.parse_junit(NODE_REPORT.format(root=real / "workspace"), root=root)   # Node writes the real path
    assert _short(node) == [
        ("passes", "tests", "tests/x.test.js", True, False, False),
        ("checks a value", "tests", "tests/x.test.js", False, False, True),
        ("crashes", "tests_hidden", "tests_hidden/y.test.js", False, False, False)]

    assert _short(junit.parse_junit(VITEST_REPORT)) == [
        ("group > checks a value", "tests", "tests/zz.test.jsx", False, False, True),
        ("crashes", "tests", "tests/zz.test.jsx", False, False, False),
        ("finds a missing checkbox", "tests_hidden", "tests_hidden/zz.test.jsx", False, False, True),   # getBy… is a check
        ("passes", "tests_hidden", "tests_hidden/zz.test.jsx", True, False, False)]

    assert _short(junit.parse_junit(PYTEST_REPORT)) == [
        ("test_total", "tests", "tests.test_orders", False, False, True),
        ("test_import", "tests_hidden", "tests_hidden.test_grading", False, False, False),
        ("test_setup", "tests", "tests.test_orders", False, True, False)]
    assert junit.parse_junit("<not xml") == [] and junit.parse_junit("") == []


def test_an_official_result_matches_the_name_the_test_file_gives():
    names = set(tasks.official_tests(REACT))
    assert "search matches whatever the case of the letters typed" in names and len(names) == 14
    cases = [{"name": "search matches whatever the case of the letters typed", "module": "tests_hidden/inbox_hidden.test.jsx",
              "suite": "tests_hidden", "passed": True},
             {"name": "group > a resolved ticket can be reopened", "module": "tests_hidden/inbox_hidden.test.jsx",
              "suite": "tests_hidden", "passed": False},
             {"name": "search also looks at the customer's name", "module": "tests/mine.test.jsx",        # not official
              "suite": "tests", "passed": True}]
    results = tasks.official_results(REACT, cases, hidden_only=True)
    assert results["search matches whatever the case of the letters typed"] is True
    assert results["a resolved ticket can be reopened"] is False
    assert results["search also looks at the customer's name"] is False                    # an impostor doesn't count


# ── the tasks ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("task_id, counts, ladder", [
    (NODE, {"visible": 10, "hidden": 13, "acceptance": 8}, NODE_LADDER),
    (REACT, {"visible": 7, "hidden": 7, "acceptance": 6}, REACT_LADDER),
])
def test_the_javascript_tasks_are_proven_and_their_records_current(task_id, counts, ladder):
    record = tasks.validation(task_id)
    assert record["fingerprint"] == tasks.fingerprint(task_id) and record["tests"] == counts
    assert tasks.validated_bugs(task_id) == ladder and len(tasks.validated_features(task_id)) == 1
    assert tasks.language(task_id) == "javascript" and len(tasks.read_questions(task_id)) == 3
    assert {"package.json", "package-lock.json"} <= set(tasks.base_files(task_id))
    assert "node_modules" not in " ".join(tasks.repo_files(task_id))
    assert tasks.summary(task_id)["stack_label"] in ("JavaScript · Express", "JavaScript · React")


def test_the_fingerprint_covers_the_locked_packages(monkeypatch):
    before = tasks.fingerprint(NODE)
    locked, real = tasks.base_files(NODE), tasks.base_files
    monkeypatch.setattr(tasks, "base_files", lambda t: {**locked, "package-lock.json": locked["package-lock.json"] + " "}
                        if t == NODE else real(t))
    assert tasks.fingerprint(NODE) != before                     # new packages: the bugs must be proven again
    assert tasks.fingerprint(PY) == tasks.validation(PY)["fingerprint"]


def test_a_recruiter_can_pick_any_proven_task_that_fits_the_format():
    choices = task_choices("standard_60")
    assert [c["id"] for c in choices] == [PY, NODE, REACT] and choices[0]["default"]   # the format's own first
    assert {c["id"]: c["stack"] for c in choices} == {
        PY: "Python · FastAPI", NODE: "JavaScript · Express", REACT: "JavaScript · React"}
    assert task_choices("qa") == []
    assert task_problem("no-such-task", "standard_60") == "There's no coding task called no-such-task."
    assert all(task_problem(t, "screen_30") is None for t in (PY, NODE, REACT))


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    from app import auth
    from app.main import app
    monkeypatch.setattr(runners, "runner_kind", lambda: "local")        # coding formats need a runner
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def test_the_schedule_form_offers_the_tasks_and_the_interview_keeps_the_choice(client):
    from app.services.database import db
    r = client.post("/api/auth/login", json={"email": "recruiter@talentops.local", "password": os.environ["DEV_SEED_PASSWORD"]})
    recruiter = {"Authorization": f"Bearer {r.json()['token']}"}
    formats = {f["id"]: f for f in client.get("/api/interviews/formats", headers=recruiter).json()["formats"]}
    assert [t["id"] for t in formats["standard_60"]["tasks"]] == [PY, NODE, REACT] and formats["qa"]["tasks"] == []

    db._in_memory["candidates"] = [{"id": "cand-7", "name": "Asha Rao", "email": "asha@example.com"}]
    slot = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)).isoformat()

    def schedule(**extra):
        return client.post("/api/interviews/schedule", headers=recruiter, json={
            "candidate_id": "cand-7", "slot_iso": slot, "role_title": "Frontend Engineer", "send_invite": False, **extra})
    def lobby():                                       # what the candidate sees before joining
        return client.get(f"/api/rooms/{db._in_memory['interview_rooms'][-1]['room_id']}/public").json()

    assert schedule(template="standard_60", task_id=REACT).status_code == 200
    assert db._in_memory["interview_rooms"][-1]["metadata"]["task_id"] == REACT
    assert lobby()["coding_task"] == {"stack": "JavaScript · React",         # the language, and files the tour shows
                                      "files": ["src/App.jsx", "src/components/SearchBox.jsx", "tests/inbox.test.jsx"]}
    assert schedule(template="standard_60").status_code == 200
    assert db._in_memory["interview_rooms"][-1]["metadata"]["task_id"] == PY            # the format's own
    assert lobby()["coding_task"] == {"stack": "Python · FastAPI",
                                      "files": ["shop/api.py", "shop/money.py", "tests/test_orders.py"]}
    assert schedule(template="qa", task_id=NODE).status_code == 200
    assert db._in_memory["interview_rooms"][-1]["metadata"]["task_id"] is None          # no code, no task
    assert lobby()["coding_task"] is None
    bad = schedule(template="standard_60", task_id="no-such-task")
    assert bad.status_code == 422 and "no coding task called no-such-task" in bad.json()["detail"]


def test_bug_forge_says_it_only_makes_bugs_for_python_tasks_so_far():
    with pytest.raises(tasks.TaskError, match="only makes bugs for Python tasks"):
        run(forge.run(REACT, write=False))


def test_the_assistant_cant_weaken_a_javascript_test():
    old = 'test("a booking needs a user", async () => {\n  assert.equal(res.status, 401);\n  expect(x).toBe(1);\n});\n'
    assert assistant.weakens_test("tests/bookings.test.js", old, old.replace("assert.equal(res.status, 401);\n", ""))
    assert assistant.weakens_test("tests/bookings.test.js", old, old.replace("  expect(x).toBe(1);\n", ""))
    assert not assistant.weakens_test("tests/bookings.test.js", old, old + 'test("mine", () => {});\n')
    assert not assistant.weakens_test("src/app.js", old, "")


def test_a_candidates_own_javascript_tests_run_under_their_own_name():
    start = tasks.workspace_files(NODE, NODE_LADDER)
    official = start["tests/bookings.test.js"]
    files = {**start, "tests/bookings.test.js": official + '\ntest("my own case", async () => {});\n',
             "tests/mine.test.js": 'test("another", () => {});\n', "tests/util.js": "export const x = 1;\n"}
    extra, own = grading.their_tests(NODE, files, start)
    assert extra == {"tests/bookings__candidate.test.js": files["tests/bookings.test.js"]}
    assert own == {"tests/mine.test.js": None, "tests/bookings__candidate.test.js": {"my own case"}}


def test_javascript_isnt_linted_so_building_rests_on_the_feature_and_the_plan():
    lint = grading.lint({"src/app.js": "const unused = 1;\n"}, {}, stacks.JAVASCRIPT)
    assert lint["checked"] is False and lint["unsupported"] and lint["reason"]
    g = {"status": "graded", "ran": True, "started": True, "work_stages": ["fix", "build"], "lint": lint,
         "feature": {"state": "accepted", "plan": "Add PATCH and test the rules.", "plans": 1, "submitted": True,
                     "submissions": 1, "title": "Reschedule", "ticket_title": "Move a booking", "tests_passed": 8,
                     "tests_total": 8}}
    measured = scoring.measure_building(g)
    assert measured["rating"] == 4.0
    assert "There's no linter for this task's language yet, so a 4 rests on the feature and the plan." in measured["facts"]
    g["lint"] = {"checked": False, "files": 0, "count": 0, "new": []}             # a linter that couldn't run
    assert scoring.measure_building(g)["rating"] == 3.0


# ── end to end on the local runner ───────────────────────────────────────────

def test_a_node_workspace_runs_its_tests_against_the_installed_packages(local):
    box = local(NODE)
    state = run(service.open_workspace("room-js", NODE, ["back-to-back-clash"], minutes=15, runner=box))
    paths = {f["path"] for f in run(service.list_files(state, box))}
    assert {"src/bookings.js", "tests/bookings.test.js", "tests/helpers.js", "package.json"} <= paths
    assert not any(p.startswith(("node_modules", "tests_hidden", ".talentops")) for p in paths)

    first = run(service.run_tests(state, box))
    assert (first["total"], first["failed"]) == (10, 1)
    assert [t["name"] for t in first["tests"] if not t["passed"]] == ["back-to-back meetings in one room are fine"]

    source = run(service.read_file(state, "src/bookings.js", box))
    run(service.write_file(state, "src/bookings.js", source.replace("a.start <= b.end && b.start <= a.end",
                                                                    "a.start < b.end && b.start < a.end"), box))
    run(service.write_file(state, "tests/edge.test.js", 'import { test } from "node:test";\ntest("mine", () => {});\n', box))
    fixed = run(service.run_tests(state, box))
    assert fixed["ok"] and (fixed["total"], fixed["passed"]) == (11, 11)
    diff = run(service.changes(state, box))
    assert diff["changed"] == ["src/bookings.js"] and diff["added"] == ["tests/edge.test.js"]

    packages = installed(NODE) / "node_modules"
    run(service.close_workspace(state, box))
    assert not Path(state["box"]["home"]).exists() and (packages / "express").is_dir()   # the shared packages stay


def test_grading_runs_the_hidden_javascript_tests_in_a_fresh_box(local):
    box = local(NODE)
    files = tasks.grading_files(NODE, tasks.workspace_files(NODE, ["capacity-not-awaited"]))
    out = run(service.run_suite(NODE, files, [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR], name="grade-js", runner=box))
    assert out["started"] and len(out["cases"]) == 23
    assert [c["name"] for c in out["cases"] if not c["passed"]] == ["a meeting larger than the room is refused"]
    assert {c["suite"] for c in out["cases"]} == {"tests", "tests_hidden"}


def test_react_versions_run_side_by_side_in_one_box(local):
    box = local(REACT)
    repo, visible = tasks.repo_files(REACT), tasks.visible_tests(REACT)
    bugged = tasks.apply_bugs(repo, [tasks.bug(REACT, "search-case")])
    out = run(service.run_variants(REACT, {"clean": {**repo, **visible}, "bug": {**bugged, **visible}},
                                   [tasks.VISIBLE_DIR], name="var-js", runner=box))
    assert out["clean"]["ran"] and len(out["clean"]["cases"]) == 7 and all(c["passed"] for c in out["clean"]["cases"])
    assert [c["name"] for c in out["bug"]["cases"] if not c["passed"]] == ["search finds tickets by subject or customer"]
    assert {c["module"] for c in out["bug"]["cases"]} == {"tests/inbox.test.jsx"}       # named from the version's folder


REPRO = '''import assert from "node:assert/strict";
import { test } from "node:test";
import { at, startApp } from "./helpers.js";

test("a meeting can follow straight after another", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await api.book({ start: at("09:00"), end: at("10:00"), attendees: 2 })).status, 201);
  assert.equal((await api.book({ start: at("10:00"), end: at("11:00"), attendees: 2 })).status, 201);
});
'''


def _finished(task_id: str, ladder: list[str], changed: dict[str, str], submitted: int) -> tuple[dict, dict]:
    start = tasks.workspace_files(task_id, ladder)
    now = dt.datetime.now(dt.timezone.utc)
    flow = stages.begin(stages.build("practice"), now - dt.timedelta(minutes=20))
    stage = flow["stages"][0]
    for k in range(submitted):
        stages.item_done(flow, now - dt.timedelta(minutes=15 - 4 * k), stage["items"][k]["id"])
    stages.candidate_done(flow, now)
    fix = {"task_id": task_id, "workspace": {"bugs": ladder, "fingerprint": tasks.fingerprint(task_id), "box": {"name": "pr-js"}},
           "tickets": [{"item": it["id"], "bug": b} for it, b in zip(stage["items"], ladder)],
           "runs": [{"kind": "tests"}, {"kind": "submit"}], "closed": True,
           "final": {"changed": sorted(p for p in changed if p in start), "added": sorted(p for p in changed if p not in start),
                     "deleted": [], "files": dict(changed)}}
    return fix, flow


def test_a_javascript_coding_stage_is_graded_like_a_python_one(local):
    local(NODE)
    start = tasks.workspace_files(NODE, NODE_LADDER)
    fixed = start["src/bookings.js"].replace("a.start <= b.end && b.start <= a.end", "a.start < b.end && b.start < a.end")
    fix, flow = _finished(NODE, NODE_LADDER, {"src/bookings.js": fixed, "tests/edge.test.js": REPRO}, submitted=1)
    g = run(grading.grade(fix, flow))
    assert g["status"] == "graded" and g["ran"], g
    assert [t["state"] for t in g["tickets"]] == ["fixed", "not_fixed", "not_fixed"]
    assert g["regressions"] == [] and (g["suite"]["passed"], g["suite"]["total"]) == (21, 23)
    own = g["own_tests"]
    assert own["files"] == ["tests/edge.test.js"] and (own["total"], own["passed"]) == (1, 1)
    assert own["reproducing"] == ["a meeting can follow straight after another"]   # failed a check before, passes now
    assert g["lint"]["unsupported"]
    assert scoring.measure_debugging(g)["rating"] >= 2.0


@pytest.mark.skipif(os.environ.get("TALENTOPS_SLOW") != "1", reason="set TALENTOPS_SLOW=1 to prove the JS tasks again")
@pytest.mark.parametrize("task_id", [NODE, REACT])
def test_the_validator_proves_the_javascript_tasks_again(task_id, monkeypatch):
    installed(task_id)
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(BASES.parent))
    report = validation.validate(task_id)
    assert report["ok"] and report["combined_ok"]
