"""Coding tasks for staff: what each task contains, and a practice run of it as a candidate would see it.

  GET    /api/tasks                        the task bank (bugs with their difficulty, where they came from and
                                           how they've played; never root causes)
  POST   /api/tasks/{task_id}/practice     open (or reopen) my practice workspace for a task {ai_policy}; each
                                           fresh run draws one of the task's ladders at random
  GET    /api/practice/{pid}[/files|/file] the workspace, as in an interview
  PUT    /api/practice/{pid}/file          save a file
  DELETE /api/practice/{pid}/file          delete a file
  POST   /api/practice/{pid}/tests|submit|done
  POST   /api/practice/{pid}/events        the workspace's event log, in batches
  GET|POST /api/practice/{pid}/assistant   the AI assistant: the conversation, or ask
  POST   /api/practice/{pid}/assistant/hypothesis|patch
  GET    /api/practice/{pid}/replay        replay the run
  POST   /api/practice/{pid}/grade         the final hidden grading of a finished run, and what it measures
  POST   /api/practice/{pid}/defend        the questions an interview's Defend stage would ask about the run
  DELETE /api/practice/{pid}               close it (deletes the sandbox)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import require_roles
from app.rooms import stages
from app.services import doc_store, scoring
from app.workspace import assistant, controller, events, grading, tasks
from app.workspace.assistant import AskIn, DecisionIn, HypothesisIn, PlanIn
from app.workspace.runner import SandboxError, runner_kind

router = APIRouter(tags=["practice"])
STAFF = require_roles("recruiter", "hiring_manager")
COLLECTION = "practice_workspaces"


class FileIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=240)
    content: str = Field("", max_length=200_000)
    base_hash: str | None = Field(None, max_length=64)


class PracticeIn(BaseModel):
    ai_policy: str | None = Field(None, pattern="^(pair|explain|off)$")    # the assistant, as a recruiter can choose it
    stage: str = Field("fix", pattern="^(fix|build)$")                     # the bug tickets, or the feature on its own


PRACTICE_TEMPLATES = {"fix": "practice", "build": "practice_build"}


class PracticeHost:
    """A staff member's practice run, kept in the document store."""

    def __init__(self, pid: str, user: dict[str, Any]) -> None:
        self.pid, self.user = pid, user
        self.events = ("pr", pid)

    async def load(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        doc = doc_store.get_doc(COLLECTION, self.pid)
        if not doc or (doc.get("owner") != self.user["email"] and self.user.get("role") != "admin"):
            raise controller.FixError(404, "That practice run doesn't exist.")
        return doc["fix"], doc["flow"], {"doc": doc}

    async def save(self, fix: dict[str, Any], flow: dict[str, Any], ctx: dict[str, Any]) -> None:
        ctx["doc"].update(fix=fix, flow=flow, updated_at=dt.datetime.now(dt.timezone.utc).isoformat())
        doc_store.put_doc(COLLECTION, self.pid, ctx["doc"])


async def _do(pid: str, user: dict[str, Any], op: str, **args: Any) -> dict[str, Any]:
    try:
        return {"id": pid, **await controller.perform(PracticeHost(pid, user), op, **args)}
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except (SandboxError, tasks.TaskError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/api/tasks")
async def list_tasks(user: dict = Depends(STAFF)) -> dict[str, Any]:
    out = []
    for task_id in tasks.task_ids():
        out.append(tasks.summary(task_id))
    return {"tasks": out, "runner": runner_kind()}


@router.post("/api/tasks/{task_id}/practice")
async def open_practice(task_id: str, body: PracticeIn | None = None, user: dict = Depends(STAFF)) -> dict[str, Any]:
    if task_id not in tasks.task_ids():
        raise HTTPException(status_code=404, detail="Unknown task.")
    if runner_kind() == "none":
        raise HTTPException(status_code=503, detail="Coding workspaces need Vercel Sandbox, which isn't set up here.")
    pid = hashlib.sha256(user["email"].lower().encode()).hexdigest()[:10] + "-" + task_id
    want = body.stage if body else "fix"
    old = doc_store.get_doc(COLLECTION, pid)
    if old:
        stages.tick(old["flow"], dt.datetime.now(dt.timezone.utc))   # an old run's time may have run out
        same = (controller.work_stage(old["flow"]) or {}).get("type", "fix") == want
        if same and controller.is_active(old["flow"]) and not old["fix"].get("closed"):
            return await _do(pid, user, "view")                # carry on where they left off
        if not old["fix"].get("closed"):
            await controller.finish(old["fix"])                 # finished or expired: start a fresh run
        events.delete_all("pr", pid)                            # under the same id, with a log of its own
        assistant.delete_all(("pr", pid))
    flow = stages.begin(stages.build(PRACTICE_TEMPLATES[want], ai_policy=body.ai_policy if body else None),
                        dt.datetime.now(dt.timezone.utc))
    try:
        fix = await controller.open_fix(pid, task_id, flow, prefix="pr", seed=secrets.token_hex(4))   # a ladder at random
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except (SandboxError, tasks.TaskError) as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    doc_store.put_doc(COLLECTION, pid, {"id": pid, "owner": user["email"], "task_id": task_id, "fix": fix, "flow": flow,
                                        "created_at": dt.datetime.now(dt.timezone.utc).isoformat()})
    return await _do(pid, user, "view")


@router.get("/api/practice/{pid}")
async def practice_view(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "view")


@router.get("/api/practice/{pid}/files")
async def practice_files(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "files")


@router.get("/api/practice/{pid}/file")
async def practice_read(pid: str, path: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "read", path=path)


@router.put("/api/practice/{pid}/file")
async def practice_save(pid: str, body: FileIn, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "save", path=body.path, content=body.content, base_hash=body.base_hash)


@router.delete("/api/practice/{pid}/file")
async def practice_delete(pid: str, path: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "delete", path=path)


@router.post("/api/practice/{pid}/tests")
async def practice_tests(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "tests")


@router.post("/api/practice/{pid}/submit")
async def practice_submit(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "submit")


@router.post("/api/practice/{pid}/done")
async def practice_done(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "done")


@router.post("/api/practice/{pid}/plan")
async def practice_plan(pid: str, body: PlanIn, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "plan", text=body.text)


@router.get("/api/practice/{pid}/assistant")
async def practice_assistant(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "assistant")


@router.post("/api/practice/{pid}/assistant")
async def practice_ask(pid: str, body: AskIn, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "ask", **body.model_dump())


@router.post("/api/practice/{pid}/assistant/hypothesis")
async def practice_hypothesis(pid: str, body: HypothesisIn, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "hypothesis", text=body.text)


@router.post("/api/practice/{pid}/assistant/patch")
async def practice_patch(pid: str, body: DecisionIn, user: dict = Depends(STAFF)) -> dict[str, Any]:
    return await _do(pid, user, "patch", **body.model_dump())


class EventsIn(BaseModel):
    client_id: str = Field(..., min_length=6, max_length=40)
    seq: int = Field(..., ge=1)
    sent_at: int
    events: list[dict[str, Any]] = Field(..., min_length=1, max_length=500)


@router.post("/api/practice/{pid}/events")
async def practice_events(pid: str, body: EventsIn, user: dict = Depends(STAFF)) -> dict[str, Any]:
    try:
        _, flow, _ = await PracticeHost(pid, user).load()
        if not controller.accepts_events(flow):
            raise controller.FixError(410, "This practice run has ended.")
        return events.record_batch("pr", pid, body.client_id, body.seq, body.sent_at, body.events)
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except events.EventError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/api/practice/{pid}/replay")
async def practice_replay(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    try:
        fix, flow, _ = await PracticeHost(pid, user).load()
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    return events.replay("pr", pid, fix, flow)


@router.post("/api/practice/{pid}/grade")
async def practice_grade(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    """Grade a finished run as an interview's would be: the final code in a fresh box with the hidden
    tests, and the Debugging and Testing ratings that measures. Graded once; later calls reuse it."""
    host = PracticeHost(pid, user)
    try:
        fix, flow, ctx = await host.load()
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    stages.tick(flow, dt.datetime.now(dt.timezone.utc))
    if controller.is_active(flow):
        raise HTTPException(status_code=409, detail="Finish the run first: grading uses the final code.")
    if not fix.get("closed"):
        await controller.finish(fix)
    stored = grading.current(fix)
    result = stored or await grading.ensure(fix, flow)
    if not stored:
        await host.save(fix, flow, ctx)
    rows, measured = scoring.coding_part(result, tasks.manifest(fix["task_id"])["competencies"])
    return {"id": pid, "grading": result, "review": scoring.coding_review(result),
            "ratings": [{"id": r["id"], "name": r["name"], "must_have": r["must_have"], "weight": round(r["weight"], 3),
                         **{k: measured[r["id"]][k] for k in ("rating", "confidence", "facts", "caveat")}} for r in rows]}


PRACTICE_DEFEND_SEC = 6 * 60          # plan as for the Screen · 30 min format's Defend stage


@router.post("/api/practice/{pid}/defend")
async def practice_defend(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    """The questions an interview's Defend stage would ask about a finished run, with the facts of the work
    record each one cites. Planned once (one model call, or the plain-code questions if it fails); later
    calls reuse them."""
    from app.agents import probe_planner
    host = PracticeHost(pid, user)
    try:
        fix, flow, ctx = await host.load()
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    stages.tick(flow, dt.datetime.now(dt.timezone.utc))
    if controller.is_active(flow):
        raise HTTPException(status_code=409, detail="Finish the run first: the questions are about the finished work.")
    if not fix.get("closed"):
        await controller.finish(fix)
    plan = ctx["doc"].get("defend")
    if not plan:
        record = probe_planner.work_record(fix, flow, ("pr", pid))
        plan = {"record": record, **await probe_planner.plan_probes(record, role_title="Software Engineer",
                                                                     seconds=PRACTICE_DEFEND_SEC)}
        ctx["doc"]["defend"] = plan
        await host.save(fix, flow, ctx)
    return {"id": pid, "probes": probe_planner.with_cites(plan["probes"], plan["record"]),
            "facts": plan["record"]["facts"], "competency_names": probe_planner.competency_names(plan["record"]),
            **{k: plan.get(k) for k in ("by", "model", "error", "planned_at")}}


@router.delete("/api/practice/{pid}")
async def close_practice(pid: str, user: dict = Depends(STAFF)) -> dict[str, Any]:
    host = PracticeHost(pid, user)
    try:
        fix, flow, ctx = await host.load()
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    await controller.finish(fix)
    events.delete_all("pr", pid)
    assistant.delete_all(("pr", pid))
    doc_store.delete_doc(COLLECTION, pid)
    return {"ok": True}
