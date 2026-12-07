"""REST endpoints for interview rooms.

Candidate (no account — the unguessable room id is the capability):
  GET  /api/rooms/{room_id}/public            lobby info + join window
  POST /api/rooms/{room_id}/session/start     {consented, text, preflight, answer_mode} → greeting + first question
                                              (or resume); the lobby's pre-flight check (app/rooms/accommodations.py)
  POST /api/rooms/{room_id}/session/answer    {turn, text, mode, pastes} → next question or closing line
  POST /api/rooms/{room_id}/session/end       end early → closing line
  POST /api/rooms/{room_id}/session/evaluate  score the finished interview (idempotent)
  POST /api/rooms/{room_id}/session/continue  after the coding stage: the next prompt
  POST /api/rooms/{room_id}/speech            {text} → one part of the interviewer's line in the server voice
                                              (audio), or 204: the browser speaks it
  POST /api/rooms/{room_id}/integrity/events  the interview page's integrity events, in batches (app/rooms/integrity.py)
  GET|PUT|DELETE /api/rooms/{room_id}/workspace[/files|/file]   the coding workspace (X-Workspace-Token)
  POST /api/rooms/{room_id}/workspace/tests|submit|done          run tests, check a ticket, end the stage
  POST /api/rooms/{room_id}/workspace/events                      the workspace's event log, in batches
  GET|POST /api/rooms/{room_id}/workspace/assistant               the AI assistant: the conversation, or ask
  POST /api/rooms/{room_id}/workspace/assistant/hypothesis|patch  a hypothesis; what they did with a suggestion
  GET  /api/rooms/{room_id}/replay                                (staff) the coding stage, to replay any moment
  GET  /api/rooms/{room_id}/live?since=<cursor>                   (staff) the coding stage as it happens: what's new
  GET  /api/rooms/{room_id}/integrity                             (staff) the integrity flags, live or after
  POST /api/rooms/{room_id}/integrity/{flag_id}                   (staff) {decision, note}: a reviewer's decision

Staff (recruiter / hiring manager / admin) join as observers, never as the candidate:
  GET    /api/rooms/{room_id}/monitor             live status, transcript and notes
  POST   /api/rooms/{room_id}/notes               {text} note for the interviewer's next question
  DELETE /api/rooms/{room_id}/notes/{note_id}     withdraw a note that hasn't been used yet
  POST   /api/rooms/{room_id}/end                 end a live interview and score it
"""
from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field

from app.auth import require_roles
from app.rooms import interview_engine
from app.rooms.room_manager import room_manager
from app.services import llm_metrics
from app.workspace.assistant import AskIn, DecisionIn, HypothesisIn, PlanIn

logger = logging.getLogger("talentops.rooms_router")

router = APIRouter(prefix="/api/rooms", tags=["rooms"])


def _http(exc: interview_engine.SessionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={"message": exc.message, "reason": exc.reason})


@router.get("/{room_id}/public")
async def get_room_public(room_id: str) -> dict[str, Any]:
    from app.services.interview_scheduler import public_room_info
    try:
        return await public_room_info(room_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Interview room not found")


class StartIn(BaseModel):
    consented: bool = False
    text: str = ""
    preflight: dict[str, Any] | None = None             # what the lobby's checks found
    answer_mode: Literal["voice", "typed"] = "voice"


class PasteIn(BaseModel):
    """Text pasted (or dropped) into a typed answer: its size and whether it came from this interview."""
    chars: int = Field(..., ge=0, le=100_000)
    lines: int = Field(1, ge=0, le=10_000)
    src: Literal["outside", "interview"] = "outside"
    how: Literal["paste", "drop"] = "paste"


class AnswerIn(BaseModel):
    turn: int = Field(..., ge=1)
    text: str = Field(..., min_length=1, max_length=20000)
    mode: Literal["voice", "typed"] = "voice"
    pastes: list[PasteIn] = Field(default_factory=list, max_length=50)


class EndIn(BaseModel):
    reason: str = "candidate_ended"


@router.post("/{room_id}/session/start")
async def session_start(room_id: str, body: StartIn) -> dict[str, Any]:
    try:
        return await interview_engine.start(room_id, consented=body.consented, consent_text=body.text,
                                            preflight=body.preflight, answer_mode=body.answer_mode)
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.post("/{room_id}/session/answer")
async def session_answer(room_id: str, body: AnswerIn) -> dict[str, Any]:
    try:
        return await interview_engine.answer(room_id, turn=body.turn, text=body.text, mode=body.mode,
                                             pastes=[p.model_dump() for p in body.pastes])
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.post("/{room_id}/session/end")
async def session_end(room_id: str, body: EndIn | None = None) -> dict[str, Any]:
    reason = (body.reason if body else "candidate_ended")
    if reason not in ("candidate_ended", "no_response", "time_up"):
        reason = "candidate_ended"
    try:
        return await interview_engine.end(room_id, reason=reason, ended_by="candidate")
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.post("/{room_id}/session/evaluate")
async def session_evaluate(room_id: str) -> dict[str, Any]:
    """Called by the candidate's browser right after the interview ends. Never returns scores."""
    try:
        result = await interview_engine.evaluate_room(room_id)
    except interview_engine.SessionError as exc:
        raise _http(exc)
    return {"status": result.get("status")}


@router.post("/{room_id}/end", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def end_room(room_id: str, ended_by: str = "recruiter") -> dict[str, Any]:
    if await room_manager.load_room(room_id) is None:
        raise HTTPException(status_code=404, detail=f"Room {room_id!r} not found")
    return await room_manager.close_room(room_id, ended_by=ended_by)


# ── the candidate's coding workspace (Fix stage) ─────────────────────────────
# Requests carry the X-Workspace-Token handed out with the stage (in the session payload).

class FileIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=240)
    content: str = Field("", max_length=200_000)
    base_hash: str | None = Field(None, max_length=64)


@llm_metrics.track("workspace")
async def _workspace(room_id: str, token: str, op: str, **args: Any) -> dict[str, Any]:
    from app.workspace import controller, tasks
    from app.workspace.runner import SandboxError
    try:
        return await controller.perform(interview_engine.FixHost(room_id, token), op, **args)
    except interview_engine.SessionError as exc:
        raise _http(exc)
    except controller.FixError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except (SandboxError, tasks.TaskError) as exc:
        logger.warning("Workspace %s failed for room %s: %s", op, room_id, exc)
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/{room_id}/workspace")
async def workspace_view(room_id: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "view")


@router.get("/{room_id}/workspace/files")
async def workspace_files(room_id: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "files")


@router.get("/{room_id}/workspace/file")
async def workspace_read(room_id: str, path: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "read", path=path)


@router.put("/{room_id}/workspace/file")
async def workspace_save(room_id: str, body: FileIn, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "save", path=body.path, content=body.content,
                            base_hash=body.base_hash)


@router.delete("/{room_id}/workspace/file")
async def workspace_delete(room_id: str, path: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "delete", path=path)


@router.post("/{room_id}/workspace/tests")
async def workspace_tests(room_id: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "tests")


@router.post("/{room_id}/workspace/submit")
async def workspace_submit(room_id: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "submit")


@router.post("/{room_id}/workspace/done")
async def workspace_done(room_id: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "done")


@router.post("/{room_id}/workspace/plan")
async def workspace_plan(room_id: str, body: PlanIn, x_workspace_token: str = Header("")) -> dict[str, Any]:
    """The candidate's plan for the Build stage's feature: they can revise it, and every version is kept."""
    return await _workspace(room_id, x_workspace_token, "plan", text=body.text)


@router.get("/{room_id}/workspace/assistant")
async def workspace_assistant(room_id: str, x_workspace_token: str = Header("")) -> dict[str, Any]:
    """The candidate's conversation with the AI assistant so far, and its rules."""
    return await _workspace(room_id, x_workspace_token, "assistant")


@router.post("/{room_id}/workspace/assistant")
async def workspace_ask(room_id: str, body: AskIn, x_workspace_token: str = Header("")) -> dict[str, Any]:
    """Ask the AI assistant, with what the candidate's editor shows (app/workspace/assistant.py)."""
    return await _workspace(room_id, x_workspace_token, "ask", **body.model_dump())


@router.post("/{room_id}/workspace/assistant/hypothesis")
async def workspace_hypothesis(room_id: str, body: HypothesisIn, x_workspace_token: str = Header("")) -> dict[str, Any]:
    return await _workspace(room_id, x_workspace_token, "hypothesis", text=body.text)


@router.post("/{room_id}/workspace/assistant/patch")
async def workspace_patch(room_id: str, body: DecisionIn, x_workspace_token: str = Header("")) -> dict[str, Any]:
    """What the candidate did with a suggested change: applied, dismissed, or stale."""
    return await _workspace(room_id, x_workspace_token, "patch", **body.model_dump())


class EventsIn(BaseModel):
    client_id: str = Field(..., min_length=6, max_length=40)
    seq: int = Field(..., ge=1)
    sent_at: int
    events: list[dict[str, Any]] = Field(..., min_length=1, max_length=500)


@router.post("/{room_id}/workspace/events")
async def workspace_events(room_id: str, body: EventsIn, x_workspace_token: str = Header("")) -> dict[str, Any]:
    """The workspace's event log (editor changes, opens, pastes, focus, saves), batched by the browser."""
    from app.workspace import events
    try:
        await interview_engine.check_event_token(room_id, x_workspace_token)
        return events.record_batch("iv", room_id, body.client_id, body.seq, body.sent_at, body.events)
    except interview_engine.SessionError as exc:
        raise _http(exc)
    except events.EventError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/{room_id}/integrity/events")
async def integrity_events(room_id: str, body: EventsIn) -> dict[str, Any]:
    """The interview page's integrity events (leaving the window, full screen, a second screen), batched
    by the candidate's browser for the whole interview."""
    from app.rooms import integrity
    from app.workspace import events
    try:
        return await integrity.record(room_id, body.client_id, body.seq, body.sent_at, body.events)
    except integrity.IntegrityError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)
    except events.EventError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/{room_id}/session/continue")
async def session_continue(room_id: str) -> dict[str, Any]:
    """After the coding stage: the interviewer's next prompt (or the goodbye)."""
    try:
        return await interview_engine.continue_after_fix(room_id)
    except interview_engine.SessionError as exc:
        raise _http(exc)


class SpeechIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)


@router.post("/{room_id}/speech")
async def room_speech(room_id: str, body: SpeechIn) -> Response:
    """One part of the interviewer's line (the turn's speech.parts) in the server voice, or 204 when the
    browser should speak it. The browser asks for each part while the one before plays."""
    try:
        audio = await interview_engine.speech_audio(room_id, body.text)
    except interview_engine.SessionError as exc:
        raise _http(exc)
    if not audio:
        return Response(status_code=204)
    content, mime = audio
    return Response(content=content, media_type=mime, headers={"Cache-Control": "no-store"})


# ── staff observers ──────────────────────────────────────────────────────────

class NoteIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)


@router.get("/{room_id}/replay", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def replay_room(room_id: str, summary: bool = False) -> dict[str, Any]:
    """The coding stage for reviewers: the starting files and every event, to rebuild any moment."""
    try:
        return await interview_engine.replay_data(room_id, summary=summary)
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.get("/{room_id}/live", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def live_workspace(room_id: str, since: str | None = None) -> dict[str, Any]:
    """The coding stage as it happens, for the observer's live mirror: the starting files and every event
    batch, then (with the last response's cursor as `since`) only what was written since."""
    try:
        return await interview_engine.live_workspace(room_id, since)
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.get("/{room_id}/reliability", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def room_reliability(room_id: str) -> dict[str, Any]:
    """Model calls of this interview: time, tokens, estimated cost, and anything that was degraded."""
    try:
        return await interview_engine.reliability(room_id)
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.get("/{room_id}/monitor", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def monitor_room(room_id: str) -> dict[str, Any]:
    try:
        return await interview_engine.monitor(room_id)
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.get("/{room_id}/integrity", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def integrity_report(room_id: str) -> dict[str, Any]:
    """The integrity panel: flags (never a rating), reviewers' decisions, and what was checked."""
    from app.rooms import integrity
    try:
        return await integrity.report(room_id)
    except integrity.IntegrityError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


class ReviewIn(BaseModel):
    decision: Literal["cleared", "confirmed", "open"]
    note: str = Field("", max_length=500)


@router.post("/{room_id}/integrity/{flag_id}")
async def integrity_review(room_id: str, flag_id: str, body: ReviewIn,
                           user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    """A reviewer's decision on a flag: "cleared" (not a concern), "confirmed" (a concern), or "open"."""
    from app.rooms import integrity
    try:
        return await integrity.review(room_id, flag_id, body.decision, body.note, user)
    except integrity.IntegrityError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.post("/{room_id}/notes")
async def add_note(room_id: str, body: NoteIn,
                   user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    from app.rooms import staff_notes
    try:
        state = await interview_engine.monitor(room_id)
    except interview_engine.SessionError as exc:
        raise _http(exc)
    if state["status"] not in ("SCHEDULED", "WAITING", "ACTIVE"):
        raise HTTPException(status_code=409, detail="This interview has ended, so the interviewer can't use new notes.")
    try:
        note = await staff_notes.add(room_id, body.text, user)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"note": note}


@router.delete("/{room_id}/notes/{note_id}", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def withdraw_note(room_id: str, note_id: str) -> dict[str, Any]:
    from app.rooms import staff_notes
    if not await staff_notes.withdraw(room_id, note_id):
        raise HTTPException(status_code=409, detail="That note was already used by the interviewer.")
    return {"ok": True}
