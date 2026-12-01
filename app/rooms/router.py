"""REST endpoints for interview rooms.

Candidate (no account — the unguessable room id is the capability):
  GET  /api/rooms/{room_id}/public            lobby info + join window
  POST /api/rooms/{room_id}/session/start     consent → greeting + first question (or resume)
  POST /api/rooms/{room_id}/session/answer    {turn, text} → next question or closing line
  POST /api/rooms/{room_id}/session/end       end early → closing line
  POST /api/rooms/{room_id}/session/evaluate  score the finished interview (idempotent)

Staff (recruiter / hiring manager / admin) join as observers, never as the candidate:
  GET    /api/rooms/{room_id}/monitor             live status, transcript and notes
  POST   /api/rooms/{room_id}/notes               {text} note for the interviewer's next question
  DELETE /api/rooms/{room_id}/notes/{note_id}     withdraw a note that hasn't been used yet
  POST   /api/rooms/{room_id}/end                 end a live interview and score it
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import require_roles
from app.rooms import interview_engine
from app.rooms.room_manager import room_manager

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


class AnswerIn(BaseModel):
    turn: int = Field(..., ge=1)
    text: str = Field(..., min_length=1, max_length=20000)


class EndIn(BaseModel):
    reason: str = "candidate_ended"


@router.post("/{room_id}/session/start")
async def session_start(room_id: str, body: StartIn) -> dict[str, Any]:
    try:
        return await interview_engine.start(room_id, consented=body.consented, consent_text=body.text)
    except interview_engine.SessionError as exc:
        raise _http(exc)


@router.post("/{room_id}/session/answer")
async def session_answer(room_id: str, body: AnswerIn) -> dict[str, Any]:
    try:
        return await interview_engine.answer(room_id, turn=body.turn, text=body.text)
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


# ── staff observers ──────────────────────────────────────────────────────────

class NoteIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)


@router.get("/{room_id}/monitor", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def monitor_room(room_id: str) -> dict[str, Any]:
    try:
        return await interview_engine.monitor(room_id)
    except interview_engine.SessionError as exc:
        raise _http(exc)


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
