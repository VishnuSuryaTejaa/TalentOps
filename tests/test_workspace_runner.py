"""Sandbox runners and the workspace service.

The local runner is exercised for real on the orders task. The Vercel runner is exercised against a
fake of the documented Vercel Sandbox REST API, so its requests (and recovery from a timed-out
session) are checked without a Vercel account."""
from __future__ import annotations

import asyncio
import io
import itertools
import json
import sys
import tarfile
from pathlib import Path

import httpx
import pytest

from app.config import settings
from app.workspace import runner as runners
from app.workspace import service, tasks
from app.workspace.runner import LocalRunner, SandboxError, SandboxUnavailable, VercelSandboxRunner

TASK = "py-fastapi-orders"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def local(tmp_path):
    return LocalRunner(tmp_path)


# ── local runner, for real ───────────────────────────────────────────────────

def test_a_workspace_runs_the_visible_tests_and_tracks_the_candidates_changes(local):
    state = run(service.open_workspace("room-1", TASK, ["bulk-discount-threshold"], minutes=15, runner=local))
    paths = {f["path"] for f in run(service.list_files(state, local))}
    assert {"shop/pricing.py", "tests/test_orders.py", "README.md"} <= paths
    assert not any(p.startswith(("tests_hidden", ".talentops", ".git")) for p in paths)       # nothing hidden

    first = run(service.run_tests(state, local))
    assert (first["total"], first["passed"], first["failed"], first["ok"]) == (4, 3, 1, False)
    assert [t["name"] for t in first["tests"] if not t["passed"]] == ["test_orders_of_1000_get_the_bulk_discount"]

    source = run(service.read_file(state, "shop/pricing.py", local))
    run(service.write_file(state, "shop/pricing.py", source.replace("subtotal > BULK", "subtotal >= BULK"), local))
    run(service.write_file(state, "tests/test_boundary.py", "def test_boundary():\n    assert True\n", local))
    fixed = run(service.run_tests(state, local))
    assert fixed["ok"] and (fixed["total"], fixed["passed"]) == (5, 5)

    diff = run(service.changes(state, local))
    assert diff["changed"] == ["shop/pricing.py"] and diff["added"] == ["tests/test_boundary.py"]
    assert "-    discount = subtotal * BULK_DISCOUNT_RATE if subtotal > BULK" in diff["patch"]
    assert "+    discount = subtotal * BULK_DISCOUNT_RATE if subtotal >= BULK" in diff["patch"]
    listed = {f["path"]: f["changed"] for f in run(service.list_files(state, local))}
    assert listed["shop/pricing.py"] and not listed["shop/money.py"]

    for bad in ("../escape.py", "/etc/passwd", ".git/config", ".talentops/junit.xml", "shop/../../x.py"):
        with pytest.raises(SandboxError):
            run(service.write_file(state, bad, "x", local))
    run(service.close_workspace(state, local))
    assert not Path(state["box"]["home"]).exists()


def test_commands_have_time_limits_and_see_no_server_secrets(local, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY2", "not-for-candidates")
    box = run(local.create("box-1"))
    env = run(local.run(box, [sys.executable, "-c", "import os; print(sorted(os.environ))"]))
    assert "GROQ_API_KEY2" not in env.stdout and "PATH" in env.stdout
    slow = run(local.run(box, [sys.executable, "-c", "import time; time.sleep(5)"], timeout_s=1))
    assert slow.timed_out and slow.exit_code is None and not slow.ok


def test_grading_runs_the_hidden_tests_in_a_separate_box_that_is_deleted(local):
    files = tasks.grading_files(TASK, tasks.workspace_files(TASK, ["rounding-half-up"]))
    out = run(service.run_suite(TASK, files, [tasks.VISIBLE_DIR, tasks.HIDDEN_DIR], name="grade-1", runner=local))
    assert out["started"] and len(out["cases"]) == 14
    assert sorted(c["name"] for c in out["cases"] if not c["passed"]) == [
        "test_tax_rounds_half_up_in_rupees", "test_tax_rounds_half_up_in_yen"]
    assert list(local.base.iterdir()) == []


def test_production_never_runs_candidate_code_on_the_server(monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_RUNNER", "auto")
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(settings, "IS_PRODUCTION", True)
    assert runners.runner_kind() == "none"
    with pytest.raises(SandboxUnavailable):
        runners.get_runner()
    monkeypatch.setattr(settings, "IS_PRODUCTION", False)
    assert runners.runner_kind() == "local"
    token = runners.OIDC_TOKEN.set("oidc-from-the-request")        # what app.main sets on Vercel
    try:
        assert runners.runner_kind() == "vercel"
    finally:
        runners.OIDC_TOKEN.reset(token)


# ── Vercel runner, against a fake of the REST API ────────────────────────────

JUNIT = ('<testsuites><testsuite>'
         '<testcase classname="tests.test_orders" name="test_small_order_has_tax_and_no_discount"/>'
         '<testcase classname="tests.test_orders" name="test_orders_of_1000_get_the_bulk_discount">{failure}</testcase>'
         '<testcase classname="tests.test_orders" name="test_refund_reduces_the_balance"/>'
         '<testcase classname="tests.test_orders" name="test_cannot_refund_more_than_was_paid"/>'
         '</testsuite></testsuites>')


class FakeVercel:
    """Just enough of api.vercel.com/v2|v3/sandboxes to drive the runner, recording every request."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.created: list[dict] = []
        self.sessions: dict[str, dict] = {}
        self.commands: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.ids = itertools.count(1)
        self.transport = httpx.MockTransport(self.handle)

    def _session(self, name, files=None):
        sid = f"sbx_{next(self.ids)}"
        self.sessions[sid] = {"name": name, "alive": True, "fs": dict(files or {})}
        return {"id": sid, "cwd": "/vercel/sandbox", "status": "running"}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["authorization"] == "Bearer test-token"
        path, method = request.url.path, request.method
        if method == "POST" and path == "/v2/sandboxes":
            body = json.loads(request.content)
            self.created.append(body)
            return httpx.Response(200, json={"routes": [], "sandbox": {"name": body["name"], "status": "running"},
                                             "session": self._session(body["name"])})
        if method == "GET" and path.startswith("/v2/sandboxes/") and request.url.params.get("resume") == "true":
            name = path.rsplit("/", 1)[1]
            old = next(s for s in self.sessions.values() if s["name"] == name)
            return httpx.Response(200, json={"resumed": True, "routes": [], "sandbox": {"name": name},
                                             "session": self._session(name, old["fs"])})
        if method == "DELETE" and path.startswith("/v2/sandboxes/"):
            self.deleted.append(f"{path.rsplit('/', 1)[1]}?{request.url.query.decode()}")
            return httpx.Response(200, json={"sandbox": {}})
        if path.endswith("/snapshot") and path.startswith("/v3/"):
            return httpx.Response(201, json={"snapshot": {"id": "snap_base"}, "session": {}})
        sid = path.split("/")[4]
        session = self.sessions[sid]
        if not session["alive"]:
            return httpx.Response(410, json={"error": {"message": "session stopped"}})
        fs = session["fs"]
        tail = "/" + "/".join(path.split("/")[5:])
        if tail == "/fs/write":
            assert request.headers["content-type"] == "application/gzip"
            with tarfile.open(fileobj=io.BytesIO(request.content), mode="r:gz") as tar:
                for member in tar.getmembers():
                    fs[f"{request.headers['x-cwd']}/{member.name}"] = tar.extractfile(member).read()
            return httpx.Response(200, json={})
        if tail == "/fs/read":
            body = json.loads(request.content)
            key = f"{body['cwd']}/{body['path']}"
            return httpx.Response(200, content=fs[key]) if key in fs else httpx.Response(404, json={})
        if tail == "/cmd" and method == "POST":
            body = json.loads(request.content)
            cid = f"cmd_{next(self.ids)}"
            self.commands[cid] = {**self.execute(fs, body), "body": body}
            return httpx.Response(200, json={"command": {"id": cid, "exitCode": None, "args": body["args"]}})
        if tail.startswith("/cmd/") and tail.endswith("/logs"):
            cmd = self.commands[tail.split("/")[2]]
            lines = [json.dumps({"stream": "stdout", "data": cmd["out"]})]
            return httpx.Response(200, text="\n".join(lines) + "\n", headers={"content-type": "application/x-ndjson"})
        if tail.startswith("/cmd/"):
            cmd = self.commands[tail.split("/")[2]]
            return httpx.Response(200, json={"command": {"id": tail.split("/")[2], "exitCode": cmd["code"], "durationMs": 40}})
        if tail == "/stop":
            session["alive"] = False
            return httpx.Response(200, json={"session": {}})
        raise AssertionError(f"unexpected {method} {path}")

    def execute(self, fs, body):
        """Fake effects of the commands the runner sends."""
        args = [body["command"], *body["args"]]
        root = body["cwd"]
        if "--junitxml=.talentops/junit.xml" in args:
            buggy = b"subtotal > BULK" in fs.get(f"{root}/shop/pricing.py", b"")
            failure = '<failure message="assert 0.00 == 100.00"/>' if buggy else ""
            fs[f"{root}/.talentops/junit.xml"] = JUNIT.format(failure=failure).encode()
            return {"code": 1 if buggy else 0, "out": "1 failed, 3 passed" if buggy else "4 passed"}
        if args[0].endswith("python") and args[1] == "-c" and "snapshot.json" in args[2]:
            listing = {k[len(root) + 1:]: v.decode() for k, v in fs.items()
                       if k.startswith(root + "/") and not k[len(root) + 1:].startswith((".talentops", ".git"))}
            fs[f"{root}/.talentops/snapshot.json"] = json.dumps(listing).encode()
        return {"code": 0, "out": ""}


class MemoryBases(dict):
    def put(self, key, value):
        self[key] = value

    def delete(self, key):
        self.pop(key, None)


@pytest.fixture
def fake():
    return FakeVercel()


def vercel(fake, bases):
    return VercelSandboxRunner(token="test-token", project_id="prj_test", team_id="", transport=fake.transport, base_store=bases)


def test_vercel_builds_the_base_once_and_opens_locked_down_sandboxes(fake):
    bases = MemoryBases()
    state = run(service.open_workspace("room-a", TASK, ["bulk-discount-threshold"], minutes=15, runner=vercel(fake, bases)))

    base, interview = fake.created
    assert base["runtime"] == "python3.13" and base["persistent"] is False
    assert base["networkPolicy"] == {"mode": "custom", "allowedDomains": ["pypi.org", "files.pythonhosted.org"]}
    install = next(c["body"] for c in fake.commands.values() if "fastapi==0.115.0" in c["body"]["args"])
    assert install["args"][-3:] == ["fastapi==0.115.0", "httpx==0.27.2", "pytest==8.3.3"]
    assert install["env"]["VENV"] == "/vercel/sandbox/.venv" and "uv pip install" in install["args"][1]
    assert fake.deleted[0].startswith("base-py-")                                  # the build box is removed
    assert interview["name"] == "iv-room-a" and interview["source"] == {"type": "snapshot", "snapshotId": "snap_base"}
    assert interview["networkPolicy"] == {"mode": "deny-all"} and interview["resources"] == {"vcpus": 1, "memory": 2048}
    assert interview["projectId"] == "prj_test" and interview["persistent"] is True and interview["timeout"] == 25 * 60 * 1000
    session = fake.sessions[state["box"]["session_id"]]
    assert b"subtotal > BULK" in session["fs"]["/vercel/sandbox/workspace/shop/pricing.py"]
    assert not any("tests_hidden" in path for path in session["fs"])
    assert all(set(c["body"]["env"]) <= {"PYTHONDONTWRITEBYTECODE", "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "VENV"}
               for c in fake.commands.values())                                    # no secrets reach the box

    run(service.open_workspace("room-b", TASK, ["bulk-discount-threshold"], minutes=15, runner=vercel(fake, bases)))
    assert [c["name"] for c in fake.created].count("iv-room-b") == 1 and len(fake.created) == 3   # base reused


def test_vercel_runs_tests_and_resumes_a_timed_out_session(fake):
    v = vercel(fake, MemoryBases())
    state = run(service.open_workspace("room-c", TASK, ["bulk-discount-threshold"], minutes=15, runner=v))
    first = run(service.run_tests(state, v))
    assert (first["total"], first["passed"], first["failed"]) == (4, 3, 1) and first["output"] == "1 failed, 3 passed"

    old = state["box"]["session_id"]
    fake.sessions[old]["alive"] = False                       # Hobby sessions stop after 45 minutes
    source = run(service.read_file(state, "shop/pricing.py", v))
    assert state["box"]["session_id"] != old                  # resumed from the snapshot, files intact
    run(service.write_file(state, "shop/pricing.py", source.replace("subtotal > BULK", "subtotal >= BULK"), v))
    assert run(service.run_tests(state, v))["ok"]
    assert run(service.changes(state, v))["changed"] == ["shop/pricing.py"]

    run(service.close_workspace(state, v))
    assert fake.deleted[-1] == "iv-room-c?projectId=prj_test"            # snapshots kept: the base must survive


def test_vercel_errors_are_explained_without_leaking_the_token():
    def deny(request):
        return httpx.Response(401, json={"error": {"message": "invalid token"}})
    v = VercelSandboxRunner(token="test-token", project_id="", team_id="", transport=httpx.MockTransport(deny))
    with pytest.raises(SandboxError) as err:
        run(v.create("iv-x"))
    assert "rejected the sandbox credentials" in str(err.value) and "test-token" not in str(err.value)


def test_a_base_snapshot_that_disappeared_is_rebuilt_once(fake):
    bases = MemoryBases()
    run(service.open_workspace("room-d", TASK, ["bulk-discount-threshold"], minutes=15, runner=vercel(fake, bases)))
    original = fake.handle

    def snapshot_gone(request):            # someone deleted the base snapshot in the Vercel dashboard
        body = json.loads(request.content) if request.method == "POST" and request.url.path == "/v2/sandboxes" else {}
        if (body.get("source") or {}).get("snapshotId") == "snap_base" and not getattr(snapshot_gone, "rebuilt", False):
            snapshot_gone.rebuilt = True
            fake.requests.append(request)
            return httpx.Response(404, json={"error": {"message": "snapshot not found"}})
        return original(request)
    fake.transport = httpx.MockTransport(snapshot_gone)
    state = run(service.open_workspace("room-e", TASK, ["bulk-discount-threshold"], minutes=15, runner=vercel(fake, bases)))
    assert state["box"]["name"] == "iv-room-e"
    assert [c["name"].split("-")[0] for c in fake.created] == ["base", "iv", "base", "iv"]   # rebuilt, then opened


def test_the_oidc_header_reaches_the_runner_choice(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    if not any(getattr(r, "path", "") == "/__test/runner-kind" for r in app.routes):
        app.add_api_route("/__test/runner-kind", lambda: {"kind": runners.runner_kind()})
    client = TestClient(app)
    assert client.get("/__test/runner-kind").json()["kind"] == "local"
    assert client.get("/__test/runner-kind", headers={"x-vercel-oidc-token": "a.b.c"}).json()["kind"] == "vercel"
    assert runners.OIDC_TOKEN.get() is None                       # nothing leaks past the request
