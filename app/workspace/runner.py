"""Sandbox runners: where a candidate's code runs (docs/INTERVIEW_V2_PLAN.md, component C7).

  LocalRunner          Development and tests. A folder per workspace; commands run as subprocesses with
                       a minimal environment, time limits and capped output. It is NOT isolated, so it is
                       refused in production.
  VercelSandboxRunner  Vercel Sandbox (microVMs) through its REST API with httpx, no extra service:
                       - a base snapshot per task stack, built once with network access only to PyPI
                         (a Python task) or the npm registry (a JavaScript task);
                       - per interview, a named sandbox made from it: no network, 1 vCPU, no secrets.

A JavaScript task's packages (its package-lock.json) go in node_modules beside the project folder, never
inside it: Node finds them by looking up from the project, and they aren't part of the candidate's files.
The local runner installs them once per lockfile under WORKSPACE_DIR/_bases and links each box to them.

Both give the same operations on a Box (one machine): create, write_files, read_file, run, resume,
destroy. app/workspace/service.py builds interviews on top of them.

Vercel credentials, in order: VERCEL_SANDBOX_TOKEN (an access token; set VERCEL_PROJECT_ID too), the
function's OIDC token (the x-vercel-oidc-token request header on Vercel, captured by app.main), or
VERCEL_OIDC_TOKEN (local development, from `vercel env pull`).
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import io
import json
import os
import shutil
import site
import subprocess
import sys
import tarfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import httpx

from app.workspace import stacks

API = "https://api.vercel.com"
MAX_OUTPUT = 64_000                 # characters kept of each output stream (the end, where summaries are)
INTERVIEW_MAX_S = 45 * 60           # Vercel Hobby: a session lasts at most 45 minutes (it resumes from its snapshot)
BASE_BUILD_TIMEOUT_S = 15 * 60
PYPI_DOMAINS = ["pypi.org", "files.pythonhosted.org"]
NPM_DOMAINS = ["registry.npmjs.org"]
NODE_RUNTIME = "node24"
# Installs a JavaScript task's locked packages: no install scripts, and no download cache left behind, so
# the snapshot stays small.
NPM_INSTALL = ("set -e; npm ci --ignore-scripts --no-audit --no-fund --loglevel=error --cache /tmp/talentops-npm; "
               "rm -rf /tmp/talentops-npm")
# Builds the task's Python environment. Vercel's python3.13 image has no ensurepip, so a venv can't
# install its own pip: uv (present in Vercel's images) does it, with the system pip as a fallback.
# No download cache, so the snapshot stays small.
INSTALL_SCRIPT = (
    'set -e; '
    'if command -v uv >/dev/null 2>&1; then '
    'uv venv --quiet "$VENV" --python python3 && uv pip install --quiet --no-cache --python "$VENV/bin/python" "$@"; '
    'else python3 -m venv --without-pip "$VENV" && '
    'python3 -m pip install --quiet --no-cache-dir --disable-pip-version-check --python "$VENV/bin/python" "$@"; fi')

# The request's Vercel OIDC token (set by app.main from the x-vercel-oidc-token header).
OIDC_TOKEN: contextvars.ContextVar[str | None] = contextvars.ContextVar("vercel_oidc_token", default=None)


class SandboxError(RuntimeError):
    pass


class SandboxUnavailable(SandboxError):
    """No runner can run candidate code here (e.g. production without Vercel credentials)."""


@dataclass
class CommandResult:
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


@dataclass
class Box:
    """One machine: a folder (local) or a named Vercel sandbox and its current session."""
    runner: str
    name: str
    home: str                    # the machine's home directory
    root: str                    # the project directory, where the candidate's files live
    python: str                  # the interpreter tasks run with
    session_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Box":
        return cls(**{k: data.get(k) for k in ("runner", "name", "home", "root", "python", "session_id")},
                   extra=dict(data.get("extra") or {}))


def clean_path(path: str) -> str:
    """A relative path inside the project; rejects absolute paths, '..' and empty parts."""
    raw = (path or "").replace("\\", "/").strip()
    p = PurePosixPath(raw)
    if not raw or p.is_absolute() or len(raw) > 240 or any(part in ("..", "", ".") for part in raw.split("/")):
        raise SandboxError(f"Not a valid file path: {path!r}")
    return p.as_posix()


def _tail(text: str) -> str:
    return text if len(text) <= MAX_OUTPUT else "…" + text[-MAX_OUTPUT:]


def minimal_env(home: str) -> dict[str, str]:
    """No secrets from this server's environment. The user site keeps locally installed packages importable."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "LANG": "C.UTF-8",
            "PYTHONUSERBASE": site.getuserbase(), "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}


def base_key(stack: dict[str, Any], files: dict[str, str] | None = None) -> str:
    """Names a task stack's base: a Python stack by its packages, a JavaScript one by its lockfile too."""
    if stacks.language(stack) == stacks.PYTHON and not files:
        return "py-" + hashlib.sha256(json.dumps(stack, sort_keys=True).encode()).hexdigest()[:16]
    blob = json.dumps({"stack": stack, "files": files or {}}, sort_keys=True).encode()
    return "js-" + hashlib.sha256(blob).hexdigest()[:16]


_BUILDING = threading.Lock()


def local_base(bases: Path, stack: dict[str, Any], files: dict[str, str]) -> Path:
    """A JavaScript task's packages, installed once per lockfile on this machine (development and the
    validator): bases/<key>/node_modules. Downloads from the npm registry the first time only."""
    target = bases / base_key(stack, files)
    if (target / ".ready").is_file():
        return target
    if "package-lock.json" not in files:
        raise SandboxError("A JavaScript task needs base/package.json and base/package-lock.json.")
    with _BUILDING:
        if (target / ".ready").is_file():
            return target
        work = bases / f".build-{uuid.uuid4().hex[:8]}"
        work.mkdir(parents=True)
        try:
            for name, text in files.items():
                (work / clean_path(name)).write_text(text, encoding="utf-8")
            done = subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--loglevel=error",
                                   "--cache", str(bases / ".npm-cache")],
                                  cwd=work, env={**minimal_env(str(bases)), "npm_config_update_notifier": "false"},
                                  capture_output=True, text=True, timeout=BASE_BUILD_TIMEOUT_S)
            if done.returncode != 0:
                raise SandboxError(f"Installing the task's packages failed: {(done.stderr or done.stdout)[-500:]}")
            (work / ".ready").write_text(json.dumps({"stack": stack, "built_at": time.time()}), encoding="utf-8")
            if target.exists():
                shutil.rmtree(target)
            os.replace(work, target)
        finally:
            if work.exists():
                shutil.rmtree(work, ignore_errors=True)
    return target


# ── local runner ─────────────────────────────────────────────────────────────

class LocalRunner:
    """Folders under base_dir; commands are subprocesses. For development and tests only."""
    kind = "local"

    def __init__(self, base_dir: str | Path) -> None:
        self.base = Path(base_dir).resolve()

    def _root(self, box: Box) -> Path:
        return Path(box.root)

    async def ensure_base(self, stack: dict[str, Any], files: dict[str, str] | None = None) -> str | None:
        """None for a Python task (the server's own interpreter and packages); for a JavaScript task, the
        folder its packages were installed in."""
        if stacks.language(stack) == stacks.PYTHON:
            return None
        return str(await asyncio.to_thread(local_base, self.base / "_bases", stack, files or {}))

    def forget_base(self, stack: dict[str, Any], files: dict[str, str] | None = None) -> None:
        return None

    async def create(self, name: str, *, snapshot_id: str | None = None, network: bool = False,
                     timeout_s: int = INTERVIEW_MAX_S, persistent: bool = True) -> Box:
        home = self.base / clean_path(name)
        if home.exists():
            shutil.rmtree(home)
        (home / "workspace").mkdir(parents=True)
        if snapshot_id:                   # a JavaScript task's packages, beside the project
            (home / "node_modules").symlink_to(Path(snapshot_id) / "node_modules", target_is_directory=True)
        return Box(self.kind, name, home=str(home), root=str(home / "workspace"), python=sys.executable)

    async def resume(self, box: Box) -> Box:
        if not Path(box.root).is_dir():
            raise SandboxError("This workspace no longer exists.")
        return box

    def _inside(self, box: Box, path: str) -> Path:
        root = self._root(box).resolve()
        target = (root / clean_path(path)).resolve()
        if root not in target.parents:
            raise SandboxError(f"Not a valid file path: {path!r}")
        return target

    async def write_files(self, box: Box, files: dict[str, str]) -> None:
        for name, text in files.items():
            target = self._inside(box, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")

    async def read_file(self, box: Box, path: str) -> str | None:
        target = self._inside(box, path)
        return target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None

    async def run(self, box: Box, cmd: list[str], *, cwd: str | None = None, timeout_s: int = 60,
                  env: dict[str, str] | None = None) -> CommandResult:
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd, cwd=cwd or box.root, env={**minimal_env(box.home), **(env or {})},
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        timed_out = False
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            timed_out = True
            proc.kill()
            out, err = await proc.communicate()
        return CommandResult(None if timed_out else proc.returncode, _tail(out.decode("utf-8", "replace")),
                             _tail(err.decode("utf-8", "replace")), int((time.monotonic() - started) * 1000), timed_out)

    async def stop(self, box: Box) -> None:
        return None

    async def destroy(self, box: Box) -> None:
        home = Path(box.home).resolve()
        if self.base in home.parents and home.exists():
            shutil.rmtree(home)


# ── Vercel Sandbox runner ────────────────────────────────────────────────────

def vercel_token() -> str | None:
    from app.config import settings
    return (getattr(settings, "VERCEL_SANDBOX_TOKEN", "") or OIDC_TOKEN.get()
            or os.environ.get("VERCEL_OIDC_TOKEN") or None)


def _tarball(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(clean_path(name))
            info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class VercelSandboxRunner:
    """Vercel Sandbox through its REST API (https://vercel.com/docs/rest-api/sandboxes)."""
    kind = "vercel"

    def __init__(self, token: str | None = None, project_id: str | None = None, team_id: str | None = None,
                 transport: httpx.AsyncBaseTransport | None = None, base_store: Any = None) -> None:
        from app.config import settings
        self.token = token or vercel_token()
        if not self.token:
            raise SandboxUnavailable("No Vercel credentials for Vercel Sandbox.")
        self.project_id = project_id if project_id is not None else getattr(settings, "VERCEL_PROJECT_ID", "")
        self.team_id = team_id if team_id is not None else getattr(settings, "VERCEL_TEAM_ID", "")
        self.transport = transport
        self.base_store = base_store

    # plumbing

    def _params(self, **extra: Any) -> dict[str, Any]:
        params = {k: v for k, v in extra.items() if v is not None}
        if self.team_id:
            params["teamId"] = self.team_id
        return params

    async def _request(self, method: str, path: str, *, timeout: float = 60, ok: tuple[int, ...] = (200, 201),
                       **kwargs: Any) -> httpx.Response:
        async with httpx.AsyncClient(base_url=API, transport=self.transport, timeout=timeout,
                                     headers={"Authorization": f"Bearer {self.token}"}) as client:
            try:
                resp = await client.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                raise SandboxError(f"Vercel Sandbox didn't respond ({type(exc).__name__}).") from exc
        if resp.status_code not in ok:
            raise _error(resp)
        return resp

    async def _session(self, box: Box, method: str, suffix: str, **kwargs: Any) -> httpx.Response:
        """A call on the box's current session. A session that timed out (410) is resumed once from the
        sandbox's snapshot, and the call is repeated on the new session."""
        try:
            return await self._request(method, f"/v2/sandboxes/sessions/{box.session_id}{suffix}", **kwargs)
        except SandboxGone:
            await self.resume(box)
            return await self._request(method, f"/v2/sandboxes/sessions/{box.session_id}{suffix}", **kwargs)

    # machines

    async def ensure_base(self, stack: dict[str, Any], files: dict[str, str] | None = None) -> str | None:
        """The snapshot every interview of this stack starts from: a Python environment with the task's
        packages installed, or a JavaScript task's locked packages in node_modules beside the project.
        Built once (the only time a sandbox may reach the network, and only PyPI or the npm registry)."""
        key = base_key(stack, files)
        cached = self.base_store.get(key) if self.base_store is not None else None
        if cached:
            return cached["snapshot_id"]
        name = f"base-{key}-{uuid.uuid4().hex[:8]}"         # names are unique per project
        python = stacks.language(stack) == stacks.PYTHON
        box = await self.create(name, network=True, timeout_s=BASE_BUILD_TIMEOUT_S, persistent=False,
                                runtime="python3.13" if python else stack.get("runtime") or NODE_RUNTIME,
                                domains=PYPI_DOMAINS if python else NPM_DOMAINS)
        try:
            if python:
                result = await self.run(box, ["sh", "-c", INSTALL_SCRIPT, "install", *stack.get("install", [])],
                                        cwd=box.home, timeout_s=600, env={"VENV": f"{box.home}/.venv"})
            else:
                await self.write_files(box, files or {}, cwd=box.home)
                result = await self.run(box, ["sh", "-c", NPM_INSTALL], cwd=box.home, timeout_s=600)
            if not result.ok:
                raise SandboxError(f"Building the task environment failed: {(result.stderr or result.stdout)[-500:]}")
            resp = await self._request("POST", f"/v3/sandboxes/sessions/{box.session_id}/snapshot",
                                       params=self._params(), json={"expiration": 0}, timeout=300)
            snapshot_id = resp.json()["snapshot"]["id"]
        finally:
            try:
                await self.destroy(box)            # the snapshot outlives it
            except SandboxError:
                pass
        if self.base_store is not None:
            self.base_store.put(key, {"snapshot_id": snapshot_id, "stack": stack, "created_at": time.time()})
        return snapshot_id

    def forget_base(self, stack: dict[str, Any], files: dict[str, str] | None = None) -> None:
        """The cached base snapshot is gone (deleted or expired): the next ensure_base() rebuilds it."""
        if self.base_store is not None:
            self.base_store.delete(base_key(stack, files))

    async def create(self, name: str, *, snapshot_id: str | None = None, network: bool = False,
                     timeout_s: int = INTERVIEW_MAX_S, persistent: bool = True, runtime: str | None = None,
                     domains: list[str] | None = None) -> Box:
        body: dict[str, Any] = {
            "name": clean_path(name), "resources": {"vcpus": 1, "memory": 2048},
            "timeout": int(min(timeout_s, INTERVIEW_MAX_S) * 1000),
            "networkPolicy": ({"mode": "custom", "allowedDomains": domains or PYPI_DOMAINS} if network
                              else {"mode": "deny-all"}),
            "persistent": persistent, "tags": {"app": "talentops"},
        }
        if persistent:
            body.update(snapshotExpiration=2 * 24 * 3600 * 1000, keepLastSnapshots={"count": 1})
        if self.project_id:
            body["projectId"] = self.project_id
        if snapshot_id:
            body["source"] = {"type": "snapshot", "snapshotId": snapshot_id}
        elif runtime:
            body["runtime"] = runtime
        data = (await self._request("POST", "/v2/sandboxes", params=self._params(), json=body, timeout=180)).json()
        box = self._box(name, data)
        await self.run(box, ["mkdir", "-p", box.root], cwd=box.home, timeout_s=30)
        return box

    def _box(self, name: str, data: dict[str, Any]) -> Box:
        session = data.get("session") or {}
        if not session.get("id"):
            raise SandboxError("Vercel Sandbox returned no session.")
        home = (session.get("cwd") or (data.get("sandbox") or {}).get("cwd") or "/vercel/sandbox").rstrip("/")
        return Box(self.kind, name, home=home, root=f"{home}/workspace", python=f"{home}/.venv/bin/python",
                   session_id=session["id"])

    async def resume(self, box: Box) -> Box:
        data = (await self._request("GET", f"/v2/sandboxes/{box.name}", timeout=180,
                                    params=self._params(projectId=self.project_id or None, resume="true"))).json()
        fresh = self._box(box.name, data)
        box.session_id, box.home, box.root = fresh.session_id, fresh.home, fresh.root   # the interpreter stays
        return box

    async def write_files(self, box: Box, files: dict[str, str], cwd: str | None = None) -> None:
        if files:
            await self._session(box, "POST", "/fs/write", params=self._params(), content=_tarball(files),
                                headers={"Content-Type": "application/gzip", "x-cwd": cwd or box.root}, timeout=120)

    async def read_file(self, box: Box, path: str) -> str | None:
        try:
            resp = await self._session(box, "POST", "/fs/read", params=self._params(), timeout=60,
                                       json={"path": clean_path(path), "cwd": box.root})
        except SandboxNotFound:
            return None
        return resp.content.decode("utf-8", errors="replace")

    async def run(self, box: Box, cmd: list[str], *, cwd: str | None = None, timeout_s: int = 60,
                  env: dict[str, str] | None = None) -> CommandResult:
        started = time.monotonic()
        body = {"command": cmd[0], "args": cmd[1:], "cwd": cwd or box.root, "timeout": int(timeout_s * 1000),
                "env": {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", **(env or {})}}
        command = (await self._session(box, "POST", "/cmd", params=self._params(), json=body, timeout=60)).json()["command"]
        cmd_id = command["id"]
        done = (await self._session(box, "GET", f"/cmd/{cmd_id}", params=self._params(wait="true"),
                                    timeout=timeout_s + 60)).json()["command"]
        logs = await self._session(box, "GET", f"/cmd/{cmd_id}/logs", params=self._params(), timeout=60)
        out, err = [], []
        for line in logs.text.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if item.get("stream") == "stdout" and isinstance(item.get("data"), str):
                out.append(item["data"])
            elif item.get("stream") == "stderr" and isinstance(item.get("data"), str):
                err.append(item["data"])
        exit_code = done.get("exitCode")
        elapsed = int(done.get("durationMs") or (time.monotonic() - started) * 1000)
        timed_out = exit_code in (137, -9) and elapsed >= timeout_s * 1000 - 500       # SIGKILL at the time limit
        return CommandResult(None if timed_out else exit_code, _tail("".join(out)), _tail("".join(err)), elapsed, timed_out)

    async def stop(self, box: Box) -> None:
        try:
            await self._request("POST", f"/v2/sandboxes/sessions/{box.session_id}/stop", params=self._params(), timeout=60)
        except (SandboxGone, SandboxNotFound):
            pass

    async def destroy(self, box: Box) -> None:
        """Delete the sandbox but keep snapshots: "orphan" deletion could remove the shared base snapshot.
        An interview sandbox's own automatic snapshots expire by themselves (snapshotExpiration)."""
        try:
            await self._request("DELETE", f"/v2/sandboxes/{box.name}", timeout=120,
                                params=self._params(projectId=self.project_id or None))
        except SandboxNotFound:
            pass

    async def delete_snapshot(self, snapshot_id: str) -> None:
        try:
            await self._request("DELETE", f"/v2/sandboxes/snapshots/{snapshot_id}", params=self._params(), timeout=60)
        except SandboxNotFound:
            pass


class SandboxGone(SandboxError):
    pass


class SandboxNotFound(SandboxError):
    pass


def _error(resp: httpx.Response) -> SandboxError:
    try:
        detail = (resp.json().get("error") or {}).get("message") or ""
    except ValueError:
        detail = ""
    status = resp.status_code
    message = {401: "Vercel rejected the sandbox credentials.", 402: "Vercel needs a payment method for this sandbox.",
               403: "These Vercel credentials can't use Vercel Sandbox for this project.",
               429: "Too many sandboxes are running at once. Try again in a minute."}.get(status, "")
    text = f"Vercel Sandbox error {status}: {message or detail or 'request failed'}"
    if status == 410:
        return SandboxGone(text)
    if status == 404:
        return SandboxNotFound(text)
    return SandboxError(text)


# ── choosing a runner ────────────────────────────────────────────────────────

class _BaseStore:
    """Base snapshot ids, kept in the document store so every server instance reuses them."""
    COLLECTION = "sandbox_bases"

    def get(self, key: str) -> dict[str, Any] | None:
        from app.services import doc_store
        return doc_store.get_doc(self.COLLECTION, key)

    def put(self, key: str, data: dict[str, Any]) -> None:
        from app.services import doc_store
        doc_store.put_doc(self.COLLECTION, key, data)

    def delete(self, key: str) -> None:
        from app.services import doc_store
        doc_store.delete_doc(self.COLLECTION, key)


def runner_kind() -> str:
    """Which runner this deployment uses: "vercel", "local" or "none"."""
    from app.config import settings
    mode = (getattr(settings, "WORKSPACE_RUNNER", "auto") or "auto").lower()
    if mode == "vercel" or (mode == "auto" and vercel_token()):
        return "vercel" if vercel_token() else "none"
    if settings.IS_PRODUCTION:
        return "none"                       # candidate code never runs unisolated on the server
    return "local" if mode in ("auto", "local") else "none"


def get_runner() -> LocalRunner | VercelSandboxRunner:
    from app.config import settings
    kind = runner_kind()
    if kind == "vercel":
        return VercelSandboxRunner(base_store=_BaseStore())
    if kind == "local":
        return LocalRunner(getattr(settings, "WORKSPACE_DIR", "data/workspaces"))
    raise SandboxUnavailable("Coding interviews need Vercel Sandbox here: set VERCEL_SANDBOX_TOKEN and "
                             "VERCEL_PROJECT_ID, or run on Vercel, where the function's OIDC token is used.")
