"""Stateless interview engine: one HTTP request per conversational turn.

The live interview is a sequence of short requests instead of one long WebSocket, so it
runs on serverless hosts (Vercel caps every request at 5 minutes on the Hobby plan) and
survives refreshes, network drops and server restarts. All state lives in
``interview_rooms.metadata["session"]``, so any server instance can handle any turn.

Candidate-facing endpoints (the unguessable room id is the capability):
  POST /api/rooms/{id}/session/start     consent → greeting + first question, or resume
  POST /api/rooms/{id}/session/answer    {turn, text} → next question, or the closing line
  POST /api/rooms/{id}/session/end       candidate ends early → closing line
  POST /api/rooms/{id}/session/evaluate  scores the transcript once the interview has ended

Staff (signed in) never start the interview; they observe it:
  GET  /api/rooms/{id}/monitor           live state + transcript + notes (see monitor())
  POST /api/rooms/{id}/notes             a note the interviewer follows in its next question

Session document (metadata["session"])
  state            ACTIVE | ENDED
  turn             number of the question awaiting an answer (1-based)
  current_text     what the interviewer said for that question (greeting/prefix included)
  question_text    the question itself (used for logs, history and evaluation)
  asked, history   previous questions / {question, answer} pairs for follow-up generation
  transcript       [{speaker, text, turn}] shown to the candidate and used for evaluation
  started_at, deadline, last_activity, max_questions, duration_min, warned
  context          resume, role title, job description and competencies (loaded once)
  processing       {turn, at} while a turn is being generated (guards double submits)

Abandoned interviews (tab closed, no network) are finished lazily: the next time anyone
looks at the room (HR list, evaluation, the candidate's own link) it is ended and queued
for evaluation, which then runs on demand.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Any

from app.rooms.models import InterviewRoom, RoomStatus
from app.rooms.room_manager import load_room_rubric, room_manager
from app.services.database import db
from app.supabase_client import log_event

logger = logging.getLogger("talentops.interview_engine")

DEFAULT_MAX_QUESTIONS = 8
DEFAULT_DURATION_MIN = 30
STOP_WHEN_REMAINING_SEC = 30          # don't start another question this close to the end
WARN_WHEN_REMAINING_SEC = 120
IDLE_TIMEOUT_MIN = 15                 # no activity for this long → the interview was abandoned
GRACE_AFTER_DEADLINE_MIN = 5
PROCESSING_LOCK_SEC = 90
EVALUATION_STALE_SEC = 180            # a "running" evaluation older than this is considered dead


class SessionError(Exception):
    def __init__(self, status_code: int, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.reason = reason


# ── helpers ──────────────────────────────────────────────────────────────────

def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(d: dt.datetime) -> str:
    return d.isoformat()


def _parse(iso: str | None) -> dt.datetime | None:
    if not iso:
        return None
    try:
        d = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


async def _load_row(room_id: str) -> dict[str, Any]:
    rows = await db.query("interview_rooms", room_id=room_id)
    if not rows:
        raise SessionError(404, "This interview link is not valid.", "not_found")
    return rows[0]


def _room(row: dict[str, Any]) -> InterviewRoom:
    try:
        status = RoomStatus(row.get("status") or RoomStatus.SCHEDULED.value)
    except ValueError:
        status = RoomStatus.COMPLETED
    return InterviewRoom(room_id=str(row["room_id"]), candidate_id=row["candidate_id"],
                         interview_id=row["interview_id"], room_url=row.get("room_url", ""),
                         status=status, metadata=row.get("metadata") or {})


def _remaining(session: dict[str, Any]) -> int | None:
    deadline = _parse(session.get("deadline"))
    if deadline is None:
        return None
    return max(0, int((deadline - _now()).total_seconds()))


def is_stale(session: dict[str, Any]) -> bool:
    """An ACTIVE session nobody has touched for a while, or long past its deadline."""
    if session.get("state") != "ACTIVE":
        return False
    now = _now()
    last = _parse(session.get("last_activity")) or _parse(session.get("started_at"))
    deadline = _parse(session.get("deadline"))
    if last and now - last > dt.timedelta(minutes=IDLE_TIMEOUT_MIN):
        return True
    if deadline and now - deadline > dt.timedelta(minutes=GRACE_AFTER_DEADLINE_MIN):
        return True
    return False


async def _save(row: dict[str, Any], meta: dict[str, Any], **columns: Any) -> None:
    row["metadata"] = meta
    patch: dict[str, Any] = {"metadata": meta, **columns}
    row.update(columns)
    await db.update("interview_rooms", {"room_id": row["room_id"]}, patch)


async def _speech(text: str) -> dict[str, str]:
    """Server text-to-speech when available; {} means the browser speaks the text itself."""
    from app.config import settings
    from app.services.speech_engine import TTSService
    try:
        return await TTSService(settings.TTS_PROVIDER).synthesize_payload(text)
    except Exception as exc:  # never fail a turn because of audio
        logger.warning("TTS failed: %s", exc)
        return {}


async def _append_transcript(interview_id: str, speaker: str, text: str, turn: int) -> None:
    try:
        await db.append_transcript(interview_id, {"speaker": speaker, "text": text, "turn_number": turn,
                                                  "timestamp": _iso(_now())})
    except Exception as exc:
        logger.debug("append_transcript (%s) failed: %s", speaker, exc)


async def _load_context(room: InterviewRoom) -> dict[str, Any]:
    rubric = await load_room_rubric(room)
    name = (room.metadata or {}).get("candidate_name") or "there"
    resume = ""
    try:
        rows = await db.query("candidates", id=room.candidate_id)
        if rows:
            c = rows[0]
            name = c.get("name") or name
            projects = await db.query("projects", candidate_id=room.candidate_id)
            proj_lines = [f"- {p.get('title')}: {p.get('description', '')} (Tech: {', '.join(p.get('technologies') or [])})"
                          for p in projects]
            blocks = [
                f"Candidate Name: {name}",
                f"Summary: {c.get('summary')}" if c.get("summary") else "",
                f"Skills: {', '.join(c.get('skills') or [])}" if c.get("skills") else "",
                "Projects:\n" + "\n".join(proj_lines) if proj_lines else "",
                f"Resume:\n{c.get('raw_text') or ''}",
            ]
            resume = "\n\n".join(b for b in blocks if b)
    except Exception as exc:
        logger.warning("Could not load resume for %s: %s", room.candidate_id, exc)
    return {
        "candidate_name": name,
        "resume": resume[:6000],
        "role_title": rubric.get("role_title") or rubric.get("standard") or "this role",
        "jd": (rubric.get("jd") or "")[:3000],
        "competencies": rubric.get("competencies") or [],
    }


async def _pending_notes(room_id: str) -> list[dict[str, Any]]:
    """Staff notes waiting for the next question. A storage problem never blocks the interview."""
    from app.rooms import staff_notes
    try:
        return await staff_notes.pending(str(room_id))
    except Exception as exc:
        logger.warning("Could not load staff notes for room %s: %s", room_id, exc)
        return []


async def _mark_notes_applied(notes: list[dict[str, Any]], turn: int) -> None:
    if not notes:
        return
    from app.rooms import staff_notes
    try:
        await staff_notes.mark_applied(notes, turn)
    except Exception as exc:
        logger.warning("Could not mark staff notes as applied: %s", exc)


async def _generate_question(session: dict[str, Any], last_answer: str, guidance: list[str] | None = None) -> str:
    from app.agents.interviewer import generate_dynamic_question
    ctx = session.get("context") or {}
    history = session.get("history") or []
    covered = " ".join((h.get("answer") or "").lower() for h in history)
    uncovered = [c.get("competency_id", "") for c in ctx.get("competencies", [])
                 if not any(k.lower() in covered for k in c.get("keywords", []))]
    turn = int(session.get("turn") or 0)
    phase = "OPENING" if not history else ("CLOSING" if turn >= int(session.get("max_questions", 8)) - 1 else "INTERVIEW")
    return await generate_dynamic_question(
        job_title=ctx.get("role_title", "the role"),
        parsed_resume_text=ctx.get("resume") or f"Candidate {ctx.get('candidate_name', '')}",
        job_description=ctx.get("jd", ""),
        last_candidate_answer=last_answer,
        asked_questions_list=session.get("asked") or [],
        history=history,
        uncovered_competencies=uncovered,
        current_state=phase,
        guidance=guidance,
    )


def _with_prefix(question: str, prefix: str) -> str:
    """Keep the model's acknowledgement first: "Got it, so X. Okay, one last question. How…?"."""
    if not prefix:
        return question
    parts = re.split(r"(?<=[.!])\s+", question, maxsplit=1)
    if len(parts) == 2 and not parts[0].endswith("?"):
        return f"{parts[0]} {prefix}{parts[1]}"
    return prefix + question


def _active_payload(session: dict[str, Any], audio: dict[str, str], resumed: bool = False) -> dict[str, Any]:
    turn = int(session.get("turn") or 1)
    return {
        "status": "active",
        "resumed": resumed,
        "turn": turn,
        "question": {"text": session.get("current_text", ""), **audio},
        "transcript": session.get("transcript") or [],
        "progress": {"q": turn, "max": int(session.get("max_questions") or DEFAULT_MAX_QUESTIONS)},
        "remaining_seconds": _remaining(session),
    }


def _closing_text(reason: str, first_name: str) -> str:
    if reason == "completed":
        return (f"That's everything I wanted to ask. Thanks so much, {first_name}, I enjoyed hearing about your work. "
                "The hiring team will review our conversation and get back to you by email about next steps. "
                "Have a great rest of your day.")
    return "Thanks for your time today. The interview has ended and your answers have been saved."


# ── finishing + evaluation ──────────────────────────────────────────────────

async def finalize(row: dict[str, Any], reason: str, ended_by: str) -> dict[str, Any]:
    """End the interview exactly once (idempotent). Evaluation is queued, not run here."""
    meta = dict(row.get("metadata") or {})
    session = dict(meta.get("session") or {})
    answered = len(session.get("history") or [])
    if session.get("state") == "ENDED" or row.get("status") == RoomStatus.COMPLETED.value:
        return {"already_ended": True, "questions_answered": meta.get("questions_answered", answered),
                "reason": meta.get("end_reason") or reason}
    now = _now()
    session.update(state="ENDED", ended_at=_iso(now), processing=None)
    meta.update(
        session=session, ended_by=ended_by, end_reason=reason, questions_answered=answered,
        evaluation_status="queued" if answered else "skipped_no_answers",
    )
    await _save(row, meta, status=RoomStatus.COMPLETED.value, ended_at=_iso(now))
    try:
        await db.finalize_transcript(row["interview_id"])
    except Exception:
        pass
    log_event(run_id=meta.get("run_id") or str(row["room_id"]), source="interview_engine", event_type="interview_ended",
              payload={"room_id": str(row["room_id"]), "reason": reason, "ended_by": ended_by, "answers": answered})
    return {"already_ended": False, "questions_answered": answered, "reason": reason}


async def evaluate_room(room_id: str) -> dict[str, Any]:
    """Score a finished interview once. Safe to call repeatedly (and concurrently, best effort)."""
    row = await _load_row(room_id)
    meta = dict(row.get("metadata") or {})
    status = meta.get("evaluation_status")
    if status == "complete":
        return {"status": "complete"}
    if status == "skipped_no_answers":
        return {"status": "skipped"}
    if status == "running":
        started = _parse(meta.get("evaluation_started_at"))
        if started and (_now() - started).total_seconds() < EVALUATION_STALE_SEC:
            return {"status": "running"}
    if row.get("status") != RoomStatus.COMPLETED.value:
        return {"status": "not_finished"}

    session = meta.get("session") or {}
    turns = [{"speaker": t.get("speaker"), "text": t.get("text")} for t in (session.get("transcript") or [])
             if (t.get("text") or "").strip()]
    if not turns:  # interviews from before the session format: rebuild from the Q&A log
        logs = await db.query("interview_qa_logs", session_id=row["interview_id"])
        for log in sorted(logs, key=lambda x: x.get("question_number", 0)):
            if log.get("question_text"):
                turns.append({"speaker": "interviewer", "text": log["question_text"]})
            if log.get("candidate_answer_transcript"):
                turns.append({"speaker": "candidate", "text": log["candidate_answer_transcript"]})
    if not any(t["speaker"] == "candidate" for t in turns):
        meta["evaluation_status"] = "skipped_no_answers"
        await _save(row, meta)
        return {"status": "skipped"}

    meta.update(evaluation_status="running", evaluation_started_at=_iso(_now()))
    await _save(row, meta)
    room = _room(row)
    try:
        from app.agents.evaluator_agent import EvaluatorAgent
        rubric = await load_room_rubric(room)
        await EvaluatorAgent(run_id=meta.get("run_id") or f"run-room-{str(room_id)[:8]}").evaluate_transcript(
            interview_id=room.interview_id, candidate_id=room.candidate_id, rubric=rubric, transcript_turns=turns,
        )
        meta.update(evaluation_status="complete", evaluation_error="")
        await _save(row, meta)
        return {"status": "complete"}
    except Exception as exc:
        logger.error("Evaluation failed for room %s: %s", room_id, exc, exc_info=True)
        meta.update(evaluation_status="failed", evaluation_error=str(exc)[:300])
        await _save(row, meta)
        return {"status": "failed", "error": str(exc)[:300]}


async def expire_if_stale(row: dict[str, Any]) -> dict[str, Any]:
    """Lazily end an abandoned interview so it shows up for review."""
    session = (row.get("metadata") or {}).get("session") or {}
    if row.get("status") == RoomStatus.ACTIVE.value and is_stale(session):
        logger.info("Room %s abandoned — ending it", row.get("room_id"))
        await finalize(row, reason="abandoned", ended_by="system")
    return row


# ── candidate turns ──────────────────────────────────────────────────────────

async def start(room_id: str, consented: bool, consent_text: str = "") -> dict[str, Any]:
    from app.services.interview_scheduler import join_window

    row = await _load_row(room_id)
    meta = dict(row.get("metadata") or {})
    if meta.get("cancelled"):
        raise SessionError(409, "This interview has been cancelled.", "cancelled")
    await expire_if_stale(row)
    meta = dict(row.get("metadata") or {})
    session = dict(meta.get("session") or {})

    # Resume (refresh, network drop, second device)
    if session.get("state") == "ACTIVE":
        session["last_activity"] = _iso(_now())
        meta["session"] = session
        await _save(row, meta)
        return _active_payload(session, await _speech(session.get("current_text", "")), resumed=True)
    if session.get("state") == "ENDED" or row.get("status") == RoomStatus.COMPLETED.value:
        return {"status": "ended", "reason": meta.get("end_reason") or "completed",
                "questions_answered": meta.get("questions_answered", 0)}

    window = join_window(meta, row.get("status") or RoomStatus.SCHEDULED.value)
    if not window.get("can_join"):
        raise SessionError(409, window.get("message") or "This room is not open.", window.get("reason", "closed"))

    # Consent (rule-based agent; logs the consent event)
    granted = bool(consented)
    try:
        from app.agents.consent_agent import ConsentAgent
        result = await ConsentAgent().process_response(
            candidate_id=row["candidate_id"], response_text=consent_text or ("Yes, I consent to the recording." if consented else "No"),
            room_id=str(row["room_id"]), run_id=meta.get("run_id") or "run-room",
        )
        granted = bool(result.get("consent_granted"))
    except Exception as exc:
        logger.error("Consent processing failed for room %s: %s", room_id, exc)
    if not granted:
        meta["session"] = {"history": [], "transcript": []}
        row["metadata"] = meta
        await finalize(row, reason="consent_denied", ended_by="candidate")
        return {"status": "ended", "reason": "consent_denied", "questions_answered": 0}

    room = _room(row)
    context = await _load_context(room)
    now = _now()
    duration = int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN)
    max_q = int(meta.get("max_questions") or DEFAULT_MAX_QUESTIONS)
    session = {
        "state": "ACTIVE", "turn": 1, "asked": [], "history": [], "transcript": [], "warned": False,
        "started_at": _iso(now), "deadline": _iso(now + dt.timedelta(minutes=duration)),
        "last_activity": _iso(now), "max_questions": max_q, "duration_min": duration,
        "context": context, "processing": None,
    }
    notes = await _pending_notes(room_id)   # staff can brief the interviewer before the candidate joins
    first = await _generate_question(session, "", guidance=[n["text"] for n in notes])
    first_name = (context.get("candidate_name") or "there").split()[0]
    greeting = (
        f"Hi {first_name}, thanks for joining, and welcome. I'm the interviewer for the {context['role_title']} role. "
        f"This'll be a relaxed conversation of about {duration} minutes, around {max_q} questions, mostly about "
        f"your own experience. Take your time with each answer, and just pause when you're done. "
        f"Ready? Let's start. {first}"
    )
    session.update(current_text=greeting, question_text=first, asked=[first],
                   transcript=[{"speaker": "interviewer", "text": greeting, "turn": 1}])
    meta["session"] = session
    await _save(row, meta, status=RoomStatus.ACTIVE.value, started_at=_iso(now))
    await _append_transcript(room.interview_id, "interviewer", greeting, 1)
    await _mark_notes_applied(notes, 1)
    log_event(run_id=meta.get("run_id") or str(room_id), source="interview_engine", event_type="interview_started",
              payload={"room_id": str(room_id), "candidate_id": room.candidate_id})
    return _active_payload(session, await _speech(greeting))


async def answer(room_id: str, turn: int, text: str) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        raise SessionError(422, "The answer was empty.", "empty_answer")
    row = await _load_row(room_id)
    await expire_if_stale(row)
    meta = dict(row.get("metadata") or {})
    session = dict(meta.get("session") or {})
    if session.get("state") != "ACTIVE":
        return {"status": "ended", "reason": meta.get("end_reason") or "completed",
                "questions_answered": meta.get("questions_answered", 0)}

    current = int(session.get("turn") or 1)
    if turn < current:   # duplicate submit of an answered turn: return the current state
        return _active_payload(session, await _speech(session.get("current_text", "")))
    if turn > current:
        raise SessionError(409, "Out-of-order answer.", "bad_turn")
    processing = session.get("processing") or {}
    started = _parse(processing.get("at"))
    if processing.get("turn") == turn and started and (_now() - started).total_seconds() < PROCESSING_LOCK_SEC:
        raise SessionError(409, "This answer is already being processed.", "processing")

    # Claim the turn, then record the answer
    session["processing"] = {"turn": turn, "at": _iso(_now())}
    meta["session"] = session
    await _save(row, meta)

    question = session.get("question_text") or session.get("current_text", "")
    session.setdefault("history", []).append({"question": question, "answer": text})
    session.setdefault("transcript", []).append({"speaker": "candidate", "text": text, "turn": turn})
    session["last_activity"] = _iso(_now())
    await _append_transcript(row["interview_id"], "candidate", text, turn)
    try:
        await db.insert("interview_qa_logs", {
            "session_id": row["interview_id"], "question_number": turn, "question_text": question,
            "candidate_answer_transcript": text, "confidence_score": 0.85,
            "metadata": {"candidate_id": row["candidate_id"], "interview_id": row["interview_id"],
                         "role_id": meta.get("role_id"), "room_id": str(row["room_id"])},
            "timestamp": _iso(_now()),
        })
    except Exception as exc:
        logger.warning("interview_qa_logs insert failed for room %s: %s", room_id, exc)

    remaining = _remaining(session)
    max_q = int(session.get("max_questions") or DEFAULT_MAX_QUESTIONS)
    if turn >= max_q or (remaining is not None and remaining <= STOP_WHEN_REMAINING_SEC):
        return await _close(row, meta, session, reason="completed", ended_by="system")

    notes = await _pending_notes(room_id)
    try:
        nxt = await _generate_question(session, text, guidance=[n["text"] for n in notes])
    except Exception as exc:
        logger.error("Question generation failed for room %s: %s", room_id, exc)
        nxt = "Can you walk me through a challenging problem you solved recently and how you approached it?"
        notes = []   # the fallback question didn't follow them; keep them for the next one
    prefix = ""
    if remaining is not None and remaining <= WARN_WHEN_REMAINING_SEC and not session.get("warned"):
        session["warned"] = True
        prefix = "We're getting close to time, so just a couple more. "
    elif turn + 1 == max_q:
        prefix = "Okay, one last question. "
    spoken = _with_prefix(nxt, prefix)
    # The recruiter may have ended the interview while the question was being generated.
    latest = await _load_row(room_id)
    if latest.get("status") == RoomStatus.COMPLETED.value:
        lm = latest.get("metadata") or {}
        return {"status": "ended", "reason": lm.get("end_reason") or "ended", "questions_answered": lm.get("questions_answered", turn)}
    session.update(turn=turn + 1, current_text=spoken, question_text=nxt, processing=None,
                   last_activity=_iso(_now()))
    session.setdefault("asked", []).append(nxt)
    session["transcript"].append({"speaker": "interviewer", "text": spoken, "turn": turn + 1})
    meta["session"] = session
    await _save(row, meta)
    await _append_transcript(row["interview_id"], "interviewer", spoken, turn + 1)
    await _mark_notes_applied(notes, turn + 1)
    return _active_payload(session, await _speech(spoken))


async def _close(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], reason: str, ended_by: str) -> dict[str, Any]:
    first_name = ((session.get("context") or {}).get("candidate_name") or "there").split()[0]
    closing = _closing_text(reason, first_name)
    session.setdefault("transcript", []).append({"speaker": "interviewer", "text": closing, "turn": session.get("turn")})
    meta["session"] = session
    row["metadata"] = meta
    result = await finalize(row, reason=reason, ended_by=ended_by)
    await _append_transcript(row["interview_id"], "interviewer", closing, int(session.get("turn") or 0))
    return {"status": "ended", "reason": reason, "questions_answered": result["questions_answered"],
            "closing": {"text": closing, **(await _speech(closing))}, "transcript": session.get("transcript") or []}


async def monitor(room_id: str) -> dict[str, Any]:
    """Everything an observing recruiter or hiring manager sees. Never starts the interview."""
    from app.rooms import staff_notes
    from app.services.interview_scheduler import join_window

    row = await _load_row(room_id)
    await expire_if_stale(row)
    meta = dict(row.get("metadata") or {})
    session = dict(meta.get("session") or {})
    status = "CANCELLED" if meta.get("cancelled") else (row.get("status") or RoomStatus.SCHEDULED.value)
    processing = session.get("processing") or {}
    started = _parse(processing.get("at"))
    thinking = bool(processing) and started is not None and (_now() - started).total_seconds() < PROCESSING_LOCK_SEC
    try:
        notes = await staff_notes.for_room(str(room_id))
    except Exception as exc:
        logger.warning("Could not load staff notes for room %s: %s", room_id, exc)
        notes = []
    ctx = session.get("context") or {}
    return {
        "room_id": str(row["room_id"]),
        "candidate_name": ctx.get("candidate_name") or meta.get("candidate_name") or "Candidate",
        "candidate_email": meta.get("candidate_email"),
        "role_title": ctx.get("role_title") or meta.get("role_title") or "Interview",
        "slot_iso": meta.get("slot_iso"),
        "duration_minutes": int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN),
        "status": status,
        "join_window": join_window(meta, row.get("status") or RoomStatus.SCHEDULED.value),
        "session": {
            "state": session.get("state") or "NOT_STARTED",
            "turn": int(session.get("turn") or 0),
            "max_questions": int(session.get("max_questions") or meta.get("max_questions") or DEFAULT_MAX_QUESTIONS),
            "answered": len(session.get("history") or []),
            "remaining_seconds": _remaining(session) if session.get("state") == "ACTIVE" else None,
            "started_at": session.get("started_at"),
            "last_activity": session.get("last_activity"),
            "thinking": thinking,
            "transcript": session.get("transcript") or [],
        },
        "notes": notes,
        "ended_by": meta.get("ended_by"),
        "end_reason": meta.get("end_reason"),
        "evaluation_status": meta.get("evaluation_status"),
        "server_time": _iso(_now()),
    }


async def end(room_id: str, reason: str = "candidate_ended", ended_by: str = "candidate") -> dict[str, Any]:
    row = await _load_row(room_id)
    meta = dict(row.get("metadata") or {})
    session = dict(meta.get("session") or {})
    if session.get("state") != "ACTIVE":
        if row.get("status") in (RoomStatus.SCHEDULED.value, RoomStatus.WAITING.value) and ended_by == "candidate":
            return {"status": "not_started"}
        result = await finalize(row, reason=reason, ended_by=ended_by)
        return {"status": "ended", "reason": result["reason"], "questions_answered": result["questions_answered"]}
    return await _close(row, meta, session, reason=reason, ended_by=ended_by)
