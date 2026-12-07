"""Stateless interview engine: one HTTP request per conversational turn.

The live interview is a sequence of short requests instead of one long WebSocket, so it
runs on serverless hosts (Vercel caps every request at 5 minutes on the Hobby plan) and
survives refreshes, network drops and server restarts. All state lives in
``interview_rooms.metadata["session"]``, so any server instance can handle any turn.

The interview is structured: its questions come from the job's approved interview kit, frozen
into the room when it was scheduled (app/services/interview_kits.py). Every candidate for a job
is asked the same questions, word for word and in the same order; the LLM only decides whether an
answer needs a follow-up (at most the kit's limit per question) and phrases it. Rooms without a
kit (created before kits existed, or not tied to a job) use the built-in general kit.

Candidate-facing endpoints (the unguessable room id is the capability):
  POST /api/rooms/{id}/session/start     consent, the pre-flight check and the answer mode → greeting + first
                                         question, or resume
  POST /api/rooms/{id}/session/answer    {turn, text, mode, pastes} → next question, or the closing line
  POST /api/rooms/{id}/session/end       candidate ends early → closing line
  POST /api/rooms/{id}/session/evaluate  scores the transcript once the interview has ended

Staff (signed in) never start the interview; they observe it:
  GET  /api/rooms/{id}/monitor           live state + transcript + notes (see monitor())
  POST /api/rooms/{id}/notes             a note the interviewer follows in its next question

Session document (metadata["session"])
  state            ACTIVE | ENDED
  turn             number of the prompt awaiting an answer (1-based; follow-ups count as turns)
  current_text     what the interviewer said for that prompt (greeting/acknowledgement included)
  question_text    the question itself (used for logs, history and evaluation)
  current_kind     "question" (a kit question) or "follow_up"
  plan             the kit questions chosen for this interview, in order
  plan_index       the plan question being discussed (0-based); follow_ups_used: follow-ups on it so far
  kit              version, hash, origin and follow-up limit of the frozen kit this interview uses
  decisions        why the interviewer followed up or moved on, turn by turn (shown to observers)
  asked, history   previous questions / {question, answer, qid, kit_q, kind} pairs
  transcript       [{speaker, text, turn, kind?, kit_q?, qid?, reason?}] shown to the candidate and evaluated;
                   a typed answer also has mode "typed" and the pastes into it ({chars, lines, src, how})
  answer_mode      "voice" or "typed": how the candidate joined; typed_reason says why they type
                   ("accommodation" or "no_microphone"; app/rooms/accommodations.py)
  started_at, deadline, last_activity, max_questions (= plan length), duration_min, warned
  context          resume, role title, job description and competencies (loaded once)
  processing       {turn, at} while a turn is being generated (guards double submits)
  stages           the stage plan and its clock (app/rooms/stages.py): Talk, then in coding formats Fix
                   (the workspace) and Defend (questions about their own work), then Close, where the
                   candidate asks their own questions (not scored). History and transcript entries
                   carry the stage they belong to.
  fix              the coding workspace and what the candidate did in it (app/workspace/controller.py)
  defend           {probes, index, follow_ups_used, record, by, …}: the questions planned about their
                   work (app/agents/probe_planner.py), the one being discussed, and the work record
                   they cite. Defend history and transcript entries carry the probe id ("P1").
  close            {asked}: how many of the candidate's questions the Close stage has answered

Extra time (an accommodation) makes every stage's clock longer (stages.build); the engine's own time-based
choices (follow-ups, how many Defend questions, whether Close still fits) are made on the time left divided
by it (_paced), so extra time gives more time for the same interview, not a longer one.

Abandoned interviews (tab closed, no network) are finished lazily: the next time anyone
looks at the room (HR list, evaluation, the candidate's own link) it is ended and queued
for evaluation, which then runs on demand.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from typing import Any

from app.rooms import accommodations, stages
from app.rooms.models import InterviewRoom, RoomStatus
from app.services import evidence, interview_kits, llm_metrics
from app.rooms.room_manager import load_room_rubric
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
GRADING_ATTEMPTS = 3                  # sandbox failures while grading the coding stage: retried with the evaluation
FOLLOW_UP_RESERVE_SEC = 75            # a follow-up needs at least this much time left …
SEC_PER_PLANNED_QUESTION = 150        # … plus this much for every kit question still to come
FALLBACK_ACKS = ("Thanks, that's helpful.", "Okay, thank you.", "Got it, thanks.", "Thanks for walking me through that.")
ASSESS_TIMEOUT_SEC = 12               # longest the turn waits for the evidence tags of an answer
RUNNABLE_STAGES = {"talk", "read", "fix", "build", "defend", "close"}   # every stage type this engine runs
FIX_LEAD = {"time_up": "We're at time for my questions.", "default": "That's all my questions for now."}
FIX_DONE = "Thanks, that's the end of the coding exercise."
READ_INTRO = ("Next, let's look at some code. On your screen is a small online orders service: take a moment to look "
              "around it. There's no AI help in this part, and you don't need to change anything. Just tell me what "
              "you find.")
READ_DONE = "Thanks."
READ_MAX_FOLLOW_UPS = 1                # per Read question
SEC_PER_READ_QUESTION = 120            # a Read question, the reading it needs, and its answer
DEFEND_INTRO = ("Now I'd like to ask a few questions about your own work on it. There are no trick questions: just "
                "tell me what you did and why.")
DEFEND_MIN_SEC = 45                    # less time than this left for Defend when it starts: skip it
DEFEND_MAX_FOLLOW_UPS = 1              # per Defend question
SEC_PER_PROBE = 75                     # a Defend question and its answer
NEXT_STAGE_WAIT_SEC = 30               # a second request waits this long while the first one starts the next stage
CLOSE_PROMPT = "Before we wrap up, do you have any questions for me about the role or what happens next?"
CLOSE_MORE = "Is there anything else you'd like to ask?"
CLOSE_MAX_QUESTIONS = 3                # the candidate's questions answered in the Close stage
CLOSE_MIN_SEC = 20                     # less time than this when Talk ends: skip straight to the goodbye
CLOSE_MORE_SEC = 25                    # invite another question only with at least this much time left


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


def _paced(session: dict[str, Any], seconds: int | None) -> int | None:
    """Time left as the engine's choices see it: without the candidate's extra time (accommodations.paced)."""
    return accommodations.paced(seconds, (session.get("stages") or {}).get("time_factor"))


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


async def _speech(text: str) -> dict[str, Any]:
    """How the room speaks a line: {"speech": {"parts": [...]}} when there's a server voice, or {} when the
    browser speaks the text itself. The browser asks for each part's audio (speech_audio) while the one
    before plays, so a turn no longer waits for its audio."""
    from app.config import settings
    from app.services.speech_engine import TTSService, split_for_speech
    try:
        parts = split_for_speech(text) if TTSService(settings.TTS_PROVIDER).server_voice() else []
    except Exception as exc:  # never fail a turn because of audio
        logger.warning("TTS unavailable: %s", exc)
        parts = []
    return {"speech": {"parts": parts}} if parts else {}


async def speech_audio(room_id: str, text: str) -> tuple[bytes, str] | None:
    """One part of something the interviewer says in this room, in the server voice: (audio, mime), or None
    when the browser should speak it. Only parts of the room's own lines are voiced (the line being asked,
    the transcript's, including the goodbye, and the lobby's speaker check), so the endpoint can't be used
    to voice anything else."""
    from app.config import settings
    from app.services.speech_engine import SPEAKER_TEST_LINE, TTSService, split_for_speech
    session = ((await _load_row(room_id)).get("metadata") or {}).get("session") or {}
    lines = [SPEAKER_TEST_LINE, session.get("current_text") or ""]
    lines += [t.get("text") or "" for t in session.get("transcript") or [] if t.get("speaker") == "interviewer"]
    if not any(text in split_for_speech(line) for line in lines if line):
        raise SessionError(403, "That isn't something the interviewer says in this interview.", "not_interviewer_text")
    tts = TTSService(settings.TTS_PROVIDER)
    return await tts.synthesize_part(text) if tts.server_voice() else None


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


# ── structured interviews (kit plan) ─────────────────────────────────────────

def _room_kit(meta: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """The frozen kit for this room; rooms without one use the built-in general kit."""
    from app.services import interview_kits
    kit = meta.get("kit")
    if isinstance(kit, dict) and kit.get("questions") and kit.get("competencies"):
        return kit
    return interview_kits.general_copy(context.get("role_title") or meta.get("role_title") or "")


async def _build_plan(kit: dict[str, Any], duration: int, context: dict[str, Any]) -> list[dict[str, Any]]:
    """Kit questions for this interview; the resume-based one is adapted to the candidate's resume."""
    from app.agents.interviewer import personalize_resume_question
    from app.services import interview_kits
    plan = interview_kits.plan_questions(kit, duration)
    for item in plan:
        if item["kind"] == "resume" and context.get("resume"):
            try:
                item["asked_text"] = await personalize_resume_question(item["text"], context["resume"],
                                                                       context.get("role_title", ""))
            except Exception as exc:  # the approved wording is always a safe fallback
                logger.warning("Could not adapt the resume question: %s", exc)
    return plan


def _join_spoken(*parts: str) -> str:
    """Join spoken pieces, making sure each one before the last ends a sentence."""
    kept = [p.strip() for p in parts if p and p.strip()]
    return " ".join(p if i == len(kept) - 1 or p[-1] in ".!?" else p.rstrip(",;:-— ") + "."
                    for i, p in enumerate(kept))


def _turn_cap(plan: list[dict[str, Any]], max_follow_ups: int) -> int:
    """Safety limit on prompts per interview (questions + follow-ups + a few note-driven extras)."""
    return len(plan) * (1 + max_follow_ups) + 3


def _kit_competencies(meta: dict[str, Any]) -> list[dict[str, Any]]:
    kit = meta.get("kit") if isinstance(meta.get("kit"), dict) else {}
    return kit.get("competencies") or []


def _stage_plan(template: str | None, duration: int, now: dt.datetime, ai_policy: str | None = None,
                time_factor: float = 1.0) -> dict[str, Any]:
    """The interview's stages, started now. A format this deployment can't run yet (its stages need the
    coding workspace) falls back to the Q&A format with the same length, and says so. `ai_policy` is the
    assistant mode chosen when scheduling; `time_factor` the candidate's extra time."""
    wanted = template or stages.DEFAULT_TEMPLATE
    chosen = stages.resolve(wanted)
    flow = stages.build(chosen, duration, ai_policy, time_factor)   # a fixed-length format keeps its own minutes
    if chosen != wanted:
        flow["fallback_from"] = wanted
        logger.warning("Interview format %s can't run here (missing %s); using %s", wanted,
                       ", ".join(stages.missing_capabilities(wanted)) if wanted in stages.TEMPLATES else "definition", chosen)
    return stages.begin(flow, now)


def _planned_stages(meta: dict[str, Any]) -> list[dict[str, Any]]:
    """What the stages will be, for observers before the interview starts."""
    return stages.planned(meta.get("template"), int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN),
                          meta.get("ai_policy"), accommodations.factor(meta))


async def _assess(meta: dict[str, Any], session: dict[str, Any], question: str, answer: str, turn: int) -> dict[str, Any]:
    from app.agents.turn_assessor import assess_answer
    return await assess_answer(role_title=(session.get("context") or {}).get("role_title", ""),
                               competencies=_kit_competencies(meta), question=question, answer=answer, turn=turn)


async def _assessment(task: asyncio.Task, turn: int, idx: int, current: dict[str, Any], answer: str) -> dict[str, Any]:
    """The evidence tags for an answer. A slow or failed assessment never holds up the interview."""
    from app.agents.turn_assessor import heuristic_flags
    try:
        result = await asyncio.wait_for(task, timeout=ASSESS_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        result = {"status": "timeout", "evidence": [], "claims": [], "flags": heuristic_flags(answer)}
    except Exception as exc:
        logger.warning("Turn assessment failed for turn %s: %s", turn, exc)
        result = {"status": "failed", "error": str(exc)[:200], "evidence": [], "claims": [], "flags": heuristic_flags(answer)}
    return {**result, "turn": turn, "kit_q": idx + 1, "qid": current["qid"]}


async def _next_kit_turn(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], room_id: str,
                         turn: int, text: str, remaining: int | None) -> dict[str, Any]:
    """After an answer: ask a follow-up on the current kit question, move to the next one, or close.

    The answer's evidence is tagged at the same time (app/agents/turn_assessor.py), so the
    candidate doesn't wait longer; the tags are saved with the session on every path.
    """
    from app.agents.interviewer import kit_turn

    plan = session["plan"]
    idx = int(session.get("plan_index") or 0)
    used = int(session.get("follow_ups_used") or 0)
    max_fu = int((session.get("kit") or {}).get("max_follow_ups", 2))
    current = plan[idx]
    nxt = plan[idx + 1] if idx + 1 < len(plan) else None

    asked = (session.get("history") or [{}])[-1].get("question") or current.get("asked_text", "")
    assessing = asyncio.create_task(_assess(meta, session, asked, text, turn))
    recorded = False

    async def record() -> None:
        nonlocal recorded
        if not recorded:
            recorded = True
            session.setdefault("assessments", []).append(await _assessment(assessing, turn, idx, current, text))

    async def close(reason: str, ack: str = "") -> dict[str, Any]:
        await record()
        return await _after_talk(row, meta, session, turn, reason=reason, ack=ack)

    if remaining is not None and remaining <= STOP_WHEN_REMAINING_SEC:
        return await close("time_up")
    if turn >= _turn_cap(plan, max_fu):
        return await close("turn_cap")

    questions_left = len(plan) - idx - 1
    time_for_follow_up = remaining is None or remaining > FOLLOW_UP_RESERVE_SEC + questions_left * SEC_PER_PLANNED_QUESTION
    # A note from the hiring team earns one extra follow-up, as long as there's any time for it.
    notes = await _pending_notes(room_id) if (remaining is None or remaining > FOLLOW_UP_RESERVE_SEC) else []
    allow_follow_up = bool(notes) or (time_for_follow_up and used < max_fu)
    if not allow_follow_up and nxt is None:
        return await close("required_done")

    ctx = session.get("context") or {}
    thread = [h for h in (session.get("history") or [])[:-1] if h.get("qid") == current["qid"]]
    decision: dict[str, Any] | None = None
    try:
        decision = await kit_turn(
            role_title=ctx.get("role_title", "this role"), current=current, answer=text, thread=thread,
            follow_ups_used=used, max_follow_ups=max_fu, allow_follow_up=allow_follow_up,
            next_text=nxt["asked_text"] if nxt else None, guidance=[n["text"] for n in notes],
        )
    except Exception as exc:
        logger.error("Interviewer decision failed for room %s: %s", room_id, exc)
    await record()                       # ran in parallel with the decision; usually already done

    # The assessor found a gap the decision didn't act on (only the team's work, a hypothetical
    # instead of real experience, off topic): ask for one follow-up that fixes it, within the limit.
    flags = (session.get("assessments") or [{}])[-1].get("flags") or []
    gap = next((g for g in ("off_topic", "team_only", "hypothetical") if g in flags), None)
    if gap and used < max_fu and time_for_follow_up and not (decision and decision["action"] == "follow_up"):
        try:
            repaired = await kit_turn(
                role_title=ctx.get("role_title", "this role"), current=current, answer=text, thread=thread,
                follow_ups_used=used, max_follow_ups=max_fu, allow_follow_up=True,
                next_text=nxt["asked_text"] if nxt else None, guidance=[n["text"] for n in notes], gap=gap,
            )
            if repaired["action"] == "follow_up":
                decision = repaired
        except Exception as exc:
            logger.warning("Follow-up for a %s answer failed in room %s: %s", gap, room_id, exc)

    applied: list[dict[str, Any]] = []
    reordered = False
    if decision and decision["action"] == "follow_up" and allow_follow_up:
        kind, spoken, question_text, reason = "follow_up", decision["follow_up"], decision["follow_up"], decision["reason"]
        session["follow_ups_used"] = used + 1
        applied = notes
    elif nxt is not None:
        coverage = evidence.coverage(session.get("assessments") or [], _kit_competencies(meta))
        # Not enough time for every remaining question: ask the ones that fill evidence gaps first.
        if remaining is not None and questions_left > 1 and remaining < questions_left * SEC_PER_PLANNED_QUESTION:
            rest = interview_kits.reprioritize(plan[idx + 1:], coverage)
            if [p["qid"] for p in rest] != [p["qid"] for p in plan[idx + 1:]]:
                plan[idx + 1:] = rest
                nxt, reordered = plan[idx + 1], True
        # Same question for everyone, but say so when the candidate has already covered its skills well.
        level = {r["id"]: r["level"] for r in coverage}
        covered_note = ("You've touched on this already, so feel free to use a different example."
                        if nxt.get("competency_ids") and all(level.get(c) == "strong" for c in nxt["competency_ids"]) else "")
        prefix = ""
        if remaining is not None and remaining <= WARN_WHEN_REMAINING_SEC and not session.get("warned"):
            session["warned"] = True
            prefix = "We're getting close to time."
        elif idx + 2 == len(plan):
            prefix = "One last question."
        ack = (decision or {}).get("acknowledgement") or FALLBACK_ACKS[turn % len(FALLBACK_ACKS)]
        kind, spoken, question_text = "question", _join_spoken(ack, prefix, covered_note, nxt["asked_text"]), nxt["asked_text"]
        reason = (decision or {}).get("reason") or "fallback"
        session["plan_index"], session["follow_ups_used"] = idx + 1, 0
    else:
        return await close("required_done", ack=(decision or {}).get("acknowledgement") or "")

    # The recruiter may have ended the interview while the decision was being made.
    latest = await _load_row(room_id)
    if latest.get("status") == RoomStatus.COMPLETED.value:
        lm = latest.get("metadata") or {}
        return {"status": "ended", "reason": lm.get("end_reason") or "ended", "questions_answered": lm.get("questions_answered", turn)}

    pos = int(session["plan_index"])
    session.update(turn=turn + 1, current_text=spoken, question_text=question_text, current_kind=kind,
                   processing=None, last_activity=_iso(_now()))
    session.setdefault("asked", []).append(question_text)
    entry = {"speaker": "interviewer", "text": spoken, "turn": turn + 1, "kind": kind, "kit_q": pos + 1, "qid": plan[pos]["qid"],
             "at": _iso(_now())}
    if kind == "follow_up":
        entry["reason"] = reason
    session["transcript"].append(entry)
    session.setdefault("decisions", []).append({
        "turn": turn, "kit_q": idx + 1, "action": "follow_up" if kind == "follow_up" else "next",
        "reason": reason, "by_model": decision is not None, "at": _iso(_now()),
        **({"reordered": "evidence_gaps", "next_qid": nxt["qid"]} if reordered else {})})
    meta["session"] = session
    await _save(row, meta)
    await _append_transcript(row["interview_id"], "interviewer", spoken, turn + 1)
    await _mark_notes_applied(applied, turn + 1)
    return _active_payload(session, await _speech(spoken))


async def _ended_meanwhile(room_id: str, turn: int) -> dict[str, Any] | None:
    """The recruiter may have ended the interview while this turn was being prepared."""
    latest = await _load_row(room_id)
    if latest.get("status") == RoomStatus.COMPLETED.value:
        lm = latest.get("metadata") or {}
        return {"status": "ended", "reason": lm.get("end_reason") or "ended", "questions_answered": lm.get("questions_answered", turn)}
    return None


async def _say(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, spoken: str,
               question_text: str, kind: str, stage: str, **extra: Any) -> dict[str, Any]:
    """Save and speak the interviewer's next prompt outside the kit questions (Fix, Defend and Close).
    `extra` goes into the transcript entry (e.g. the Defend question's id)."""
    session.update(turn=turn + 1, current_text=spoken, question_text=question_text, current_kind=kind,
                   processing=None, last_activity=_iso(_now()))
    session.setdefault("asked", []).append(question_text)
    session["transcript"].append({"speaker": "interviewer", "text": spoken, "turn": turn + 1, "kind": kind, "stage": stage,
                                  **extra, "at": _iso(_now())})
    meta["session"] = session
    await _save(row, meta)
    await _append_transcript(row["interview_id"], "interviewer", spoken, turn + 1)
    return _active_payload(session, await _speech(spoken))


async def _after_talk(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, *,
                      reason: str, ack: str = "") -> dict[str, Any]:
    """Talk is over (every kit question asked, or its time is up): on to the next stage."""
    flow = session.get("stages")
    if not flow:                                   # interviews started before stages existed
        return await _close(row, meta, session, reason="completed", ended_by="system")
    stages.complete(flow, _now(), reason)
    return await _next_stage(row, meta, session, turn, after="talk", reason=reason, ack=ack)


async def _next_stage(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, *,
                      after: str, reason: str = "", ack: str = "") -> dict[str, Any]:
    """A stage has just ended (`after`: talk, read, fix or defend): start the next one, or say goodbye if
    nothing is left. A Read stage without questions, a coding workspace that can't open, or a Defend stage
    without a coding stage or time is skipped and logged."""
    flow = session["stages"]
    while True:
        nxt = stages.current(flow)
        if nxt is None or nxt["type"] == "close":
            break
        if nxt["type"] == "read":
            opened = await _enter_read(row, meta, session, turn, reason=reason, ack=ack)
            if opened is not None:
                return opened
            continue                                   # nothing to read: skipped, carry on
        if nxt["type"] in ("fix", "build"):
            opened = await _enter_fix(row, meta, session, turn, reason=reason, ack=ack, after=after)
            if opened is not None:
                return opened
            after = "skipped"
            continue                                   # the workspace couldn't open: skipped, carry on
        if nxt["type"] == "defend" and (_paced(session, stages.time_left(flow, _now())) or 0) >= DEFEND_MIN_SEC:
            opened = await _enter_defend(row, meta, session, turn)
            if opened is not None:
                return opened
            continue                                   # nothing to defend: skipped, carry on
        stages.complete(flow, _now(), "time_up" if nxt["type"] == "defend" else "not_available")
    now = _now()
    if nxt is None or (_paced(session, stages.total_left(flow, now)) or 0) < CLOSE_MIN_SEC:
        if nxt is not None:
            stages.end(flow, now, "no_time")
        return await _close(row, meta, session, reason="completed", ended_by="system")
    ended = await _ended_meanwhile(str(row["room_id"]), turn)
    if ended:
        return ended
    session["close"] = {"asked": 0}
    if after == "fix":
        lead = FIX_DONE
    else:
        lead = _join_spoken(ack or FALLBACK_ACKS[turn % len(FALLBACK_ACKS)],
                            "We're at time for my questions." if reason == "time_up" else "That's all my questions.")
    return await _say(row, meta, session, turn, _join_spoken(lead, CLOSE_PROMPT), CLOSE_PROMPT, kind="close", stage="close")


def _fix_intro(tickets: int, after_read: bool = False, build_next: bool = False) -> str:
    more = (" When you think a ticket is fixed, press Submit fix, and the next one opens."
            if tickets > 1 else " When you think it's fixed, press Submit fix.")
    then = " After the bug tickets there's a small feature to build in the same code." if build_next else ""
    start = ("Now let's work in that code. On your screen there's a bug report from a customer." if after_read else
             "Next is a short coding exercise. On your screen there's a small online orders service and a bug "
             "report from a customer.")
    return (start + " Find the cause, fix it, and use Run tests to check your work." + more + then +
            " The timer is at the top of the screen. You can think out loud if it helps, but you don't have to.")


def _build_intro(after_read: bool = False) -> str:
    start = ("Now let's work in that code." if after_read else
             "Next is a short coding exercise in a small online orders service.")
    return (start + " On your screen there's a ticket for a small feature. Write a short plan first, then build it "
            "and add a test for it. Press Submit feature when it's done. The timer is at the top of the screen.")


async def _enter_fix(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, *,
                     reason: str, ack: str = "", after: str = "talk") -> dict[str, Any] | None:
    """Open the candidate's coding workspace (a sandbox with the task's bugs) for Fix, or for Build when the
    interview has no Fix stage or Fix couldn't run. It lasts through every coding stage that follows. If it
    can't open, the stage is skipped and noted, and the interview carries on."""
    from app.workspace import controller, tasks
    from app.workspace.runner import SandboxError

    flow = session["stages"]
    stage = stages.current(flow) or {}
    task_id = meta.get("task_id") or (stages.TEMPLATES.get(flow["template"]) or {}).get("task") or "py-fastapi-orders"
    try:
        fix = await controller.open_fix(str(row["room_id"]), task_id, flow)
    except (SandboxError, controller.FixError, tasks.TaskError) as exc:
        message = getattr(exc, "message", None) or str(exc)
        logger.error("The coding workspace for room %s couldn't open: %s", row.get("room_id"), message)
        session.setdefault("problems", []).append({"stage": stage.get("type") or "fix", "at": _iso(_now()),
                                                   "message": message})
        stages.complete(flow, _now(), "not_available")
        return None
    session["fix"] = fix
    ended = await _ended_meanwhile(str(row["room_id"]), turn)
    if ended:
        await controller.finish(fix)
        return ended
    after_read = after == "read"
    if stage.get("type") == "build":
        intro = _build_intro(after_read)
    else:
        i = flow["index"]
        build_next = i + 1 < len(flow["stages"]) and flow["stages"][i + 1]["type"] == "build"
        intro = _fix_intro(len(fix["tickets"]), after_read, build_next)
    lead = READ_DONE if after_read else "" if after == "skipped" else FIX_LEAD.get(reason, FIX_LEAD["default"])
    spoken = _join_spoken(ack or FALLBACK_ACKS[turn % len(FALLBACK_ACKS)], lead, intro)
    return await _say(row, meta, session, turn, spoken, "Coding exercise", kind="fix", stage=stage.get("type") or "fix")


def _fix_staff_view(session: dict[str, Any]) -> dict[str, Any] | None:
    if not session.get("fix"):
        return None
    from app.workspace import controller
    try:
        return controller.staff_view(session["fix"], session["stages"])
    except Exception as exc:
        logger.warning("Could not build the coding view: %s", exc)
        return None


class FixHost:
    """Where an interview's Fix stage lives: the room's session (see app/workspace/controller.perform).
    Requests carry the workspace token handed out when the stage opened."""

    def __init__(self, room_id: str, token: str) -> None:
        self.room_id, self.token = room_id, token
        self.events = ("iv", room_id)                 # where test runs and submissions are logged for the replay

    async def load(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        import hmac
        row = await _load_row(self.room_id)
        meta = dict(row.get("metadata") or {})
        session = dict(meta.get("session") or {})
        if session.get("state") != "ACTIVE":
            raise SessionError(409, "The interview has ended.", "ended")
        fix = session.get("fix")
        if not fix or not self.token or not hmac.compare_digest(str(fix.get("token")), str(self.token)):
            raise SessionError(403, "This workspace link isn't valid.", "bad_token")
        last = _parse(session.get("last_activity"))
        dirty = last is None or (_now() - last).total_seconds() > 60     # coding counts as activity
        return fix, session["stages"], {"row": row, "meta": meta, "session": session, "dirty": dirty}

    async def save(self, fix: dict[str, Any], flow: dict[str, Any], ctx: dict[str, Any]) -> None:
        session = ctx["session"]
        session.update(fix=fix, stages=flow, last_activity=_iso(_now()))
        ctx["meta"]["session"] = session
        await _save(ctx["row"], ctx["meta"])


async def check_event_token(room_id: str, token: str) -> None:
    """Event batches from the workspace: the workspace token, while the stage runs or shortly after."""
    import hmac
    from app.workspace import controller
    row = await _load_row(room_id)
    session = (row.get("metadata") or {}).get("session") or {}
    fix = session.get("fix")
    if not fix or not token or not hmac.compare_digest(str(fix.get("token")), str(token)):
        raise SessionError(403, "This workspace link isn't valid.", "bad_token")
    if not controller.accepts_events(session.get("stages")):
        raise SessionError(410, "The coding stage has ended.", "ended")


STAGE_FIELDS = ("id", "type", "label", "status", "started_at", "ended_at", "end_reason", "budget_s")


async def replay_data(room_id: str, summary: bool = False) -> dict[str, Any]:
    """The coding stage's replay for reviewers (or, with summary, what happened: the grading, how they
    worked (app/workspace/analytics.py) and the interview's stages, for the review page)."""
    from app.workspace import analytics, assistant, controller, events
    row = await _load_row(room_id)
    session = (row.get("metadata") or {}).get("session") or {}
    fix, flow = session.get("fix"), session.get("stages")
    if not fix or not flow:
        raise SessionError(404, "This interview had no coding stage.", "no_fix")
    if summary:
        from app.rooms import integrity
        view = controller.staff_view(fix, flow)
        where = ("iv", room_id)
        line, exchanges = events.timeline(*where)["events"], assistant.exchanges(where)
        try:                                     # where each paste's text came from (the integrity monitor's check)
            start, tickets = integrity.coding_inputs(fix)
            pastes = integrity.inserts(start, line, tickets=tickets, assistant=integrity.assistant_texts(exchanges))["pastes"]
        except Exception as exc:
            logger.warning("Could not check the pastes of room %s: %s", room_id, exc)
            pastes = None
        return {"task": view["task"], "tickets": view["tickets"], "feature": view.get("feature"),
                "runs": view["runs"], "final": view["final"],
                "closed": bool(fix.get("closed")), "grading": fix.get("grading"), "assistant": view["assistant"],
                "behavior": analytics.profile(fix, flow, line, exchanges, pastes=pastes),
                "stages": [{k: s.get(k) for k in STAGE_FIELDS} for s in flow.get("stages") or []]}
    return {**events.replay("iv", room_id, fix, flow),
            "transcript": [t for t in session.get("transcript") or [] if t.get("at")]}


LIVE_OVERLAP_S = 10        # each poll also asks again for this much before its cursor: writes still in flight


async def live_workspace(room_id: str, since: str | None = None) -> dict[str, Any]:
    """The coding stage as it happens, for observers (build item 16): the workspace's event batches and
    the assistant's exchanges, from which the monitor mirrors the candidate's editor. The first call (no
    `since`) brings the starting files and everything so far. Each later call passes the last `cursor`
    and gets only what was written since then (with an overlap; the browser keeps one copy of each
    document), without loading the room. Never changes the interview."""
    from app.workspace import assistant, events, tasks
    after = None
    if since:
        after = _parse(since)
        if after is None:
            raise SessionError(422, "since must be the cursor of the last response.", "bad_since")
        after -= dt.timedelta(seconds=LIVE_OVERLAP_S)
    cursor, where, out = _now(), ("iv", str(room_id)), {}
    if after is None:
        session = ((await _load_row(room_id)).get("metadata") or {}).get("session") or {}
        fix = session.get("fix")
        if not fix:
            raise SessionError(404, "The coding stage hasn't started.", "no_fix")
        out["start"] = tasks.workspace_files(fix["task_id"], (fix.get("workspace") or {}).get("bugs") or [],
                                             require_validated=False)
    docs = await asyncio.to_thread(events.documents, *where, after)
    exchanges = await asyncio.to_thread(assistant.exchanges, where, after)
    return {**out, "cursor": _iso(cursor), "full": after is None, "docs": docs, "exchanges": exchanges,
            "truncated": len(docs) >= events.LISTING_LIMIT}


@llm_metrics.track("next_stage")
async def continue_after_fix(room_id: str) -> dict[str, Any]:
    """After the coding stage: the interviewer's next prompt (Defend's first question, or Close), or the
    goodbye. Planning Defend's questions takes a few seconds; a second request meanwhile (the candidate
    refreshed) waits for the first one instead of planning again."""
    row = await _load_row(room_id)
    meta = dict(row.get("metadata") or {})
    session = dict(meta.get("session") or {})
    if session.get("state") != "ACTIVE":
        return {"status": "ended", "reason": meta.get("end_reason") or "completed",
                "questions_answered": meta.get("questions_answered", 0)}
    if session.get("current_kind") != "fix":
        return _active_payload(session, await _speech(session.get("current_text", "")), resumed=True)
    from app.workspace import controller
    flow = session["stages"]
    stages.tick(flow, _now())
    if controller.is_active(flow):
        raise SessionError(409, "The coding stage is still running.", "in_fix")
    claim = session.get("processing") or {}
    claimed = _parse(claim.get("at"))
    if claim.get("what") == "next_stage" and claimed and (_now() - claimed).total_seconds() < PROCESSING_LOCK_SEC:
        return await _wait_for_next_stage(room_id)
    turn = int(session.get("turn") or 1)
    session["processing"] = {"turn": turn, "at": _iso(_now()), "what": "next_stage"}
    meta["session"] = session
    await _save(row, meta)
    try:
        if session.get("fix") and not session["fix"].get("closed"):
            await controller.finish(session["fix"])
        return await _next_stage(row, meta, session, turn, after="fix")
    except Exception:
        session["processing"] = None
        meta["session"] = session
        await _save(row, meta)
        raise


async def _wait_for_next_stage(room_id: str) -> dict[str, Any]:
    """Another request is starting the stage after the coding exercise: return what it says once it's saved."""
    for _ in range(NEXT_STAGE_WAIT_SEC):
        await asyncio.sleep(1)
        row = await _load_row(room_id)
        meta = row.get("metadata") or {}
        session = meta.get("session") or {}
        if session.get("state") != "ACTIVE":
            return {"status": "ended", "reason": meta.get("end_reason") or "completed",
                    "questions_answered": meta.get("questions_answered", 0)}
        if session.get("current_kind") != "fix":
            return _active_payload(session, await _speech(session.get("current_text", "")), resumed=True)
    raise SessionError(409, "Your interviewer is still getting ready. Refresh the page in a moment.", "processing")


# ── Read: questions about code the candidate reads without AI ────────────────

def _read_files(r: dict[str, Any]) -> dict[str, str]:
    """The code the candidate reads: the task's repo and visible tests, with the bugs the Fix stage will hold."""
    from app.workspace import tasks
    return tasks.workspace_files(r["task_id"], r.get("bugs") or [], require_validated=False)


def _read_question(r: dict[str, Any], qid: str | None) -> dict[str, Any]:
    from app.workspace import tasks
    try:
        return next((q for q in tasks.read_questions(r["task_id"]) if q["id"] == qid), {})
    except Exception:                          # a task that's gone from the bank
        return {}


def _read_code(r: dict[str, Any], q: dict[str, Any]) -> str:
    """The files a Read question is about, for the interviewer's follow-up decision (never read out)."""
    try:
        files = _read_files(r)
    except Exception:
        return ""
    return "\n\n".join(f"FILE {p}\n{files[p]}" for p in q.get("files") or [] if p in files)


async def _enter_read(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, *,
                      reason: str, ack: str = "") -> dict[str, Any] | None:
    """Show the candidate the task's code, read-only and without AI (the same code the Fix stage will
    hold), and ask the first Read question. Without questions (the task changed) the stage is skipped (None)."""
    from app.workspace import controller, tasks
    flow = session["stages"]
    stage = stages.current(flow) or {}
    task_id = meta.get("task_id") or (stages.TEMPLATES.get(flow["template"]) or {}).get("task") or "py-fastapi-orders"
    try:
        questions = tasks.read_questions(task_id)[:max(1, int(stage.get("questions") or 2))]
        bugs = [t["bug"] for t in controller.planned_tickets(task_id, flow, str(row["room_id"]))]   # this interview's ladder
        tasks.workspace_files(task_id, bugs)               # the code exists and its bugs are proven
    except (tasks.TaskError, controller.FixError, OSError, KeyError, ValueError) as exc:
        message = getattr(exc, "message", None) or str(exc)
        logger.error("The Read stage for room %s couldn't start: %s", row.get("room_id"), message)
        session.setdefault("problems", []).append({"stage": "read", "at": _iso(_now()), "message": message[:300]})
        stages.complete(flow, _now(), "not_available")
        return None
    if not questions:
        stages.complete(flow, _now(), "not_available")
        return None
    session["read"] = {"task_id": task_id, "questions": [q["id"] for q in questions], "index": 0,
                       "follow_ups_used": 0, "decisions": [], "bugs": bugs, "started_at": _iso(_now())}
    ended = await _ended_meanwhile(str(row["room_id"]), turn)
    if ended:
        return ended
    first = questions[0]
    spoken = _join_spoken(ack or FALLBACK_ACKS[turn % len(FALLBACK_ACKS)], FIX_LEAD.get(reason, FIX_LEAD["default"]),
                          READ_INTRO, first["text"])
    return await _say(row, meta, session, turn, spoken, first["text"], kind="read", stage="read", read_q=first["id"])


async def _read_turn(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], room_id: str,
                     turn: int, text: str) -> dict[str, Any]:
    """After an answer in Read: one follow-up on the same question when it would add evidence and there's
    time, else the next question, else on to the next stage."""
    from app.agents.interviewer import kit_turn

    r = session.get("read")
    if not r or not r.get("questions"):
        return await _after_read(row, meta, session, turn, reason="not_available")
    flow = session["stages"]
    ids = r["questions"]
    idx = min(int(r.get("index") or 0), len(ids) - 1)
    used = int(r.get("follow_ups_used") or 0)
    q = _read_question(r, ids[idx])
    nxt = _read_question(r, ids[idx + 1]) if idx + 1 < len(ids) else None
    remaining = _paced(session, stages.time_left(flow, _now()))
    if remaining is not None and remaining <= STOP_WHEN_REMAINING_SEC:
        return await _after_read(row, meta, session, turn, reason="time_up")
    left = len(ids) - idx - 1
    time_for_follow_up = remaining is None or remaining > FOLLOW_UP_RESERVE_SEC + left * SEC_PER_READ_QUESTION
    notes = await _pending_notes(room_id) if (remaining is None or remaining > FOLLOW_UP_RESERVE_SEC) else []
    allow_follow_up = bool(notes) or (time_for_follow_up and used < READ_MAX_FOLLOW_UPS)
    if not allow_follow_up and not nxt:
        return await _after_read(row, meta, session, turn, reason="required_done")

    ctx = session.get("context") or {}
    thread = [h for h in (session.get("history") or [])[:-1] if h.get("read_q") == ids[idx]]
    current = {"asked_text": q.get("text") or session.get("question_text") or "", "good_answer": q.get("looks_for") or [],
               "facts": _read_code(r, q)}
    decision: dict[str, Any] | None = None
    try:
        decision = await kit_turn(
            role_title=ctx.get("role_title", "this role"), current=current, answer=text, thread=thread,
            follow_ups_used=used, max_follow_ups=READ_MAX_FOLLOW_UPS, allow_follow_up=allow_follow_up,
            next_text=(nxt or {}).get("text"), guidance=[n["text"] for n in notes], stage="read",
        )
    except Exception as exc:
        logger.error("Interviewer decision failed in Read for room %s: %s", room_id, exc)

    applied: list[dict[str, Any]] = []
    if decision and decision["action"] == "follow_up" and allow_follow_up:
        kind, spoken, question_text, reason = "follow_up", decision["follow_up"], decision["follow_up"], decision["reason"]
        r["follow_ups_used"] = used + 1
        applied = notes
    elif nxt:
        ack = (decision or {}).get("acknowledgement") or FALLBACK_ACKS[turn % len(FALLBACK_ACKS)]
        prefix = "One more about the code." if idx + 2 == len(ids) else ""
        kind, spoken, question_text = "read", _join_spoken(ack, prefix, nxt["text"]), nxt["text"]
        reason = (decision or {}).get("reason") or "fallback"
        r["index"], r["follow_ups_used"] = idx + 1, 0
    else:
        return await _after_read(row, meta, session, turn, reason="required_done",
                                 ack=(decision or {}).get("acknowledgement") or "")
    r.setdefault("decisions", []).append({"turn": turn, "read_q": ids[idx], "action": "follow_up" if kind == "follow_up" else "next",
                                          "reason": reason, "by_model": decision is not None, "at": _iso(_now())})
    ended = await _ended_meanwhile(room_id, turn)
    if ended:
        return ended
    out = await _say(row, meta, session, turn, spoken, question_text, kind=kind, stage="read",
                     read_q=ids[r["index"]], **({"reason": reason} if kind == "follow_up" else {}))
    await _mark_notes_applied(applied, turn + 1)
    return out


async def _after_read(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, *,
                      reason: str, ack: str = "") -> dict[str, Any]:
    stages.complete(session["stages"], _now(), reason)
    return await _next_stage(row, meta, session, turn, after="read", reason=reason, ack=ack)


def _read_staff_view(session: dict[str, Any]) -> dict[str, Any] | None:
    """For observers and reviewers: the Read questions, what a good answer covers, and how far Read got."""
    r = session.get("read")
    if not r:
        return None
    answers: dict[str, int] = {}
    for h in session.get("history") or []:
        if h.get("stage") == "read" and h.get("read_q"):
            answers[h["read_q"]] = answers.get(h["read_q"], 0) + 1
    stage = stages.current(session.get("stages"))
    questions = []
    for qid in r.get("questions") or []:
        q = _read_question(r, qid)
        questions.append({"id": qid, "text": q.get("text"), "looks_for": q.get("looks_for") or [],
                          "files": q.get("files") or [], "answers": answers.get(qid, 0)})
    return {"task_id": r.get("task_id"), "index": int(r.get("index") or 0),
            "active": bool(stage and stage["type"] == "read") and session.get("state") == "ACTIVE",
            "questions": questions, "decisions": r.get("decisions") or []}


def _read_payload(session: dict[str, Any]) -> dict[str, Any] | None:
    """What the candidate's page shows in Read: the code, read-only."""
    from app.workspace import tasks
    r = session.get("read") or {}
    try:
        m = tasks.manifest(r["task_id"])
        return {"task": {"id": m["id"], "title": m["title"], "summary": m.get("summary")}, "files": _read_files(r)}
    except Exception as exc:
        logger.warning("The Read stage's code couldn't be shown: %s", exc)
        return None


# ── Defend: questions about the candidate's own work ─────────────────────────

async def _enter_defend(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int) -> dict[str, Any] | None:
    """Plan the questions about the candidate's coding work (one model call, with plain-code questions to
    fall back on) and ask the first. Without a finished coding stage there's nothing to defend: the stage
    is skipped (None)."""
    from app.agents import probe_planner
    flow = session["stages"]
    fix = session.get("fix")
    room_id = str(row["room_id"])
    if not fix or not fix.get("closed"):
        stages.complete(flow, _now(), "not_available")
        return None
    try:
        record = probe_planner.work_record(fix, flow, ("iv", room_id))
    except Exception as exc:                   # never block the interview on the record
        logger.error("The work record for room %s couldn't be built: %s", room_id, exc, exc_info=True)
        session.setdefault("problems", []).append({"stage": "defend", "at": _iso(_now()),
                                                   "message": f"The work record couldn't be built: {exc}"[:300]})
        stages.complete(flow, _now(), "not_available")
        return None
    notes = await _pending_notes(room_id)
    ctx = session.get("context") or {}
    plan = await probe_planner.plan_probes(record, role_title=ctx.get("role_title", ""),
                                           seconds=_paced(session, stages.time_left(flow, _now())),
                                           guidance=[n["text"] for n in notes])
    session["defend"] = {"probes": plan["probes"], "index": 0, "follow_ups_used": 0, "decisions": [], "record": record,
                         **{k: plan.get(k) for k in ("by", "model", "error", "dropped", "planned_at", "latency_ms",
                                                    "used_guidance")}}
    ended = await _ended_meanwhile(room_id, turn)
    if ended:
        return ended
    first = plan["probes"][0]
    out = await _say(row, meta, session, turn, _join_spoken(FIX_DONE, DEFEND_INTRO, first["text"]), first["text"],
                     kind="probe", stage="defend", probe=first["id"])
    if plan.get("used_guidance"):
        await _mark_notes_applied(notes, turn + 1)
    return out


async def _defend_turn(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], room_id: str,
                       turn: int, text: str) -> dict[str, Any]:
    """After an answer in Defend: one follow-up on the same question when it would add evidence and there's
    time, else the next planned question, else on to Close."""
    from app.agents import probe_planner
    from app.agents.interviewer import kit_turn

    d = session.get("defend")
    if not d or not d.get("probes"):
        return await _after_defend(row, meta, session, turn, reason="not_available")
    flow = session["stages"]
    probes = d["probes"]
    idx = min(int(d.get("index") or 0), len(probes) - 1)
    used = int(d.get("follow_ups_used") or 0)
    probe = probes[idx]
    nxt = probes[idx + 1] if idx + 1 < len(probes) else None
    remaining = _paced(session, stages.time_left(flow, _now()))
    if remaining is not None and remaining <= STOP_WHEN_REMAINING_SEC:
        return await _after_defend(row, meta, session, turn, reason="time_up")
    left = len(probes) - idx - 1
    time_for_follow_up = remaining is None or remaining > FOLLOW_UP_RESERVE_SEC + left * SEC_PER_PROBE
    notes = await _pending_notes(room_id) if (remaining is None or remaining > FOLLOW_UP_RESERVE_SEC) else []
    allow_follow_up = bool(notes) or (time_for_follow_up and used < DEFEND_MAX_FOLLOW_UPS)
    if not allow_follow_up and nxt is None:
        return await _after_defend(row, meta, session, turn, reason="required_done")

    ctx = session.get("context") or {}
    thread = [h for h in (session.get("history") or [])[:-1] if h.get("probe") == probe["id"]]
    current = {"asked_text": probe["text"], "good_answer": probe.get("looks_for") or [],
               "facts": probe_planner.facts_block(d.get("record") or {}, probe.get("cites") or [])}
    decision: dict[str, Any] | None = None
    try:
        decision = await kit_turn(
            role_title=ctx.get("role_title", "this role"), current=current, answer=text, thread=thread,
            follow_ups_used=used, max_follow_ups=DEFEND_MAX_FOLLOW_UPS, allow_follow_up=allow_follow_up,
            next_text=nxt["text"] if nxt else None, guidance=[n["text"] for n in notes], stage="defend",
        )
    except Exception as exc:
        logger.error("Interviewer decision failed in Defend for room %s: %s", room_id, exc)

    applied: list[dict[str, Any]] = []
    if decision and decision["action"] == "follow_up" and allow_follow_up:
        kind, spoken, question_text, reason = "follow_up", decision["follow_up"], decision["follow_up"], decision["reason"]
        d["follow_ups_used"] = used + 1
        applied = notes
    elif nxt is not None:
        ack = (decision or {}).get("acknowledgement") or FALLBACK_ACKS[turn % len(FALLBACK_ACKS)]
        prefix = ("Last one, a hypothetical." if nxt.get("kind") == "scenario"
                  else "One last question about your work." if idx + 2 == len(probes) else "")
        kind, spoken, question_text = "probe", _join_spoken(ack, prefix, nxt["text"]), nxt["text"]
        reason = (decision or {}).get("reason") or "fallback"
        d["index"], d["follow_ups_used"] = idx + 1, 0
    else:
        return await _after_defend(row, meta, session, turn, reason="required_done",
                                   ack=(decision or {}).get("acknowledgement") or "")
    d.setdefault("decisions", []).append({"turn": turn, "probe": probe["id"], "action": "follow_up" if kind == "follow_up" else "next",
                                          "reason": reason, "by_model": decision is not None, "at": _iso(_now())})
    ended = await _ended_meanwhile(room_id, turn)
    if ended:
        return ended
    out = await _say(row, meta, session, turn, spoken, question_text, kind=kind, stage="defend",
                     probe=probes[d["index"]]["id"], **({"reason": reason} if kind == "follow_up" else {}))
    await _mark_notes_applied(applied, turn + 1)
    return out


async def _after_defend(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], turn: int, *,
                        reason: str, ack: str = "") -> dict[str, Any]:
    stages.complete(session["stages"], _now(), reason)
    return await _next_stage(row, meta, session, turn, after="defend", reason=reason, ack=ack)


def _defend_staff_view(session: dict[str, Any]) -> dict[str, Any] | None:
    """For observers and reviewers: the planned questions, the facts each cites, and how far Defend got."""
    from app.agents import probe_planner
    d = session.get("defend")
    if not d:
        return None
    answers: dict[str, int] = {}
    for h in session.get("history") or []:
        if h.get("stage") == "defend" and h.get("probe"):
            answers[h["probe"]] = answers.get(h["probe"], 0) + 1
    stage = stages.current(session.get("stages"))
    record = d.get("record") or {}
    return {"by": d.get("by"), "model": d.get("model"), "error": d.get("error"), "planned_at": d.get("planned_at"),
            "index": int(d.get("index") or 0),
            "active": bool(stage and stage["type"] == "defend") and session.get("state") == "ACTIVE",
            "probes": [{**p, "answers": answers.get(p["id"], 0)} for p in probe_planner.with_cites(d["probes"], record)],
            "competency_names": probe_planner.competency_names(record),
            "decisions": d.get("decisions") or []}


async def _close_turn(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], room_id: str,
                      turn: int, text: str) -> dict[str, Any]:
    """The candidate's turn in the Close stage. Their questions are answered from the job post only, and
    nothing here is scored or tells them how they did."""
    from app.agents.interviewer import CLOSE_FALLBACK_ANSWER, close_reply, no_more_questions

    flow = session["stages"]
    state = session.setdefault("close", {"asked": 0})
    reply: dict[str, Any] = {"has_question": False, "answer": ""}
    if not no_more_questions(text):
        ctx = session.get("context") or {}
        lines = [t for t in session.get("transcript") or [] if t.get("stage") == "close"][:-1]
        earlier = [(a["text"], b["text"]) for a, b in zip(lines, lines[1:])
                   if a["speaker"] == "candidate" and b["speaker"] == "interviewer"]
        try:
            reply = await close_reply(role_title=ctx.get("role_title", ""), job_description=ctx.get("jd", ""),
                                      said=text, earlier=earlier)
        except Exception as exc:
            logger.warning("Answering the candidate's question failed in room %s: %s", room_id, exc)
            reply = {"has_question": True, "answer": CLOSE_FALLBACK_ANSWER}
    now = _now()
    if not reply["has_question"]:
        stages.complete(flow, now, "candidate_done")
        return await _close(row, meta, session, reason="completed", ended_by="system")
    state["asked"] = int(state.get("asked") or 0) + 1
    left = _paced(session, stages.time_left(flow, now))
    if state["asked"] >= CLOSE_MAX_QUESTIONS or (left is not None and left <= CLOSE_MORE_SEC):
        stages.complete(flow, now, "required_done" if state["asked"] >= CLOSE_MAX_QUESTIONS else "time_up")
        return await _close(row, meta, session, reason="completed", ended_by="system", lead=reply["answer"])
    ended = await _ended_meanwhile(room_id, turn)
    if ended:
        return ended
    return await _say(row, meta, session, turn, _join_spoken(reply["answer"], CLOSE_MORE), CLOSE_MORE,
                      kind="close", stage="close")


def _with_prefix(question: str, prefix: str) -> str:
    """Keep the model's acknowledgement first: "Got it, so X. Okay, one last question. How…?"."""
    if not prefix:
        return question
    parts = re.split(r"(?<=[.!])\s+", question, maxsplit=1)
    if len(parts) == 2 and not parts[0].endswith("?"):
        return f"{parts[0]} {prefix}{parts[1]}"
    return prefix + question


def _active_payload(session: dict[str, Any], speech: dict[str, Any], resumed: bool = False) -> dict[str, Any]:
    turn = int(session.get("turn") or 1)
    plan = session.get("plan") or []
    flow, now = session.get("stages"), _now()
    current_type = (stages.current(flow) or {}).get("type")
    defend = session.get("defend") if current_type == "defend" else None
    read = session.get("read") if current_type == "read" else None
    follow_up = session.get("current_kind") == "follow_up"
    if defend and defend.get("probes"):          # Defend counts its own questions
        progress = {"q": int(defend.get("index") or 0) + 1, "max": len(defend["probes"]), "follow_up": follow_up,
                    "stage": "defend"}
    elif read and read.get("questions"):         # so does Read
        progress = {"q": int(read.get("index") or 0) + 1, "max": len(read["questions"]), "follow_up": follow_up,
                    "stage": "read"}
    elif plan:
        progress = {"q": int(session.get("plan_index") or 0) + 1, "max": len(plan), "follow_up": follow_up}
    else:
        progress = {"q": turn, "max": int(session.get("max_questions") or DEFAULT_MAX_QUESTIONS)}
    return {
        "status": "active",
        "resumed": resumed,
        "turn": turn,
        "question": {"text": session.get("current_text", ""), **speech},
        "transcript": session.get("transcript") or [],
        "progress": progress,
        "remaining_seconds": _remaining(session),
        "answer_mode": session.get("answer_mode") or "voice",
        "stage": stages.current_view(flow, now),
        "stages": stages.timeline(flow, now),
        **({"read": _read_payload(session)} if read else {}),
        **({"workspace": {"token": session["fix"]["token"]}}
           if current_type in ("fix", "build") and session.get("fix") and not session["fix"].get("closed")
           else {}),
    }


def _closing_text(reason: str, first_name: str, after_questions: bool = False, next_steps_said: bool = False) -> str:
    if reason == "completed" and after_questions:
        return (f"Thanks for your questions, {first_name}, and for your time today. "
                + ("" if next_steps_said else "The hiring team will review our conversation and get back to you by "
                   "email about next steps. ")
                + "Have a great rest of your day.")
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
    answered = len([h for h in session.get("history") or [] if h.get("stage") != "close"])
    if session.get("state") == "ENDED" or row.get("status") == RoomStatus.COMPLETED.value:
        return {"already_ended": True, "questions_answered": meta.get("questions_answered", answered),
                "reason": meta.get("end_reason") or reason}
    now = _now()
    if session.get("stages") and not stages.finished(session["stages"]):
        stages.end(session["stages"], now, reason)
    if session.get("fix") and not session["fix"].get("closed"):
        from app.workspace import controller
        try:
            await controller.finish(session["fix"])
        except Exception as exc:                        # never block ending the interview on the sandbox
            logger.warning("Closing the workspace of room %s failed: %s", row.get("room_id"), exc)
    session.update(state="ENDED", ended_at=_iso(now), processing=None)
    meta.update(
        session=session, ended_by=ended_by, end_reason=reason, questions_answered=answered,
        evaluation_status="queued" if answered or session.get("fix") else "skipped_no_answers",
    )
    await _save(row, meta, status=RoomStatus.COMPLETED.value, ended_at=_iso(now))
    try:
        await db.finalize_transcript(row["interview_id"])
    except Exception:
        pass
    log_event(run_id=meta.get("run_id") or str(row["room_id"]), source="interview_engine", event_type="interview_ended",
              payload={"room_id": str(row["room_id"]), "reason": reason, "ended_by": ended_by, "answers": answered})
    return {"already_ended": False, "questions_answered": answered, "reason": reason}


@llm_metrics.track("evaluation")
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
    if not any(t["speaker"] == "candidate" for t in turns) and not session.get("fix"):
        meta["evaluation_status"] = "skipped_no_answers"
        await _save(row, meta)
        return {"status": "skipped"}

    meta.update(evaluation_status="running", evaluation_started_at=_iso(_now()))
    await _save(row, meta)
    room = _room(row)
    try:
        await _grade_coding(row, meta)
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


async def _grade_coding(row: dict[str, Any], meta: dict[str, Any]) -> None:
    """The coding stage's final hidden grading, before the judges (plan §5.3 step 2). It's saved with
    the session straight away, so a later step that fails doesn't redo it. A sandbox failure fails this
    evaluation (it's retried when the report is next opened) until GRADING_ATTEMPTS, after which the
    scorecard says the coding task couldn't be graded."""
    from app.workspace import grading
    session = meta.get("session") or {}
    fix = session.get("fix")
    if not fix or not fix.get("closed") or grading.current(fix):
        return
    result = await grading.grade(fix, session.get("stages"))
    attempts = int(fix.get("grading_attempts") or 0) + 1
    fix.update(grading=result, grading_attempts=attempts)
    meta["session"] = session
    await _save(row, meta)
    if result["status"] == "error" and attempts < GRADING_ATTEMPTS:
        raise RuntimeError(result["reason"])


async def expire_if_stale(row: dict[str, Any]) -> dict[str, Any]:
    """Lazily end an abandoned interview so it shows up for review."""
    session = (row.get("metadata") or {}).get("session") or {}
    if row.get("status") == RoomStatus.ACTIVE.value and is_stale(session):
        logger.info("Room %s abandoned — ending it", row.get("room_id"))
        await finalize(row, reason="abandoned", ended_by="system")
    return row


# ── candidate turns ──────────────────────────────────────────────────────────

@llm_metrics.track("start")
async def start(room_id: str, consented: bool, consent_text: str = "", preflight: dict[str, Any] | None = None,
                answer_mode: str = "voice") -> dict[str, Any]:
    """Consent, then the greeting and the first question (or, for an interview under way, where it was).
    `preflight` is what the lobby's checks found and `answer_mode` "voice" or "typed"
    (app/rooms/accommodations.py); both are kept for the hiring team."""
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
        if session.get("current_kind") == "fix" and session.get("stages"):
            from app.workspace import controller
            stages.tick(session["stages"], _now())
            if not controller.is_active(session["stages"]):      # the coding stage ended while they were away
                return await continue_after_fix(room_id)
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
    kit = _room_kit(meta, context)
    meta.setdefault("kit", kit)           # older rooms: record the kit used, so evaluation matches it
    flow = _stage_plan(meta.get("template"), duration, now, meta.get("ai_policy"), accommodations.factor(meta))
    plan = await _build_plan(kit, stages.minutes_of(flow, "talk") or duration, context)   # extra time: the same questions
    minutes = max(1, -(-int(flow["total_s"]) // 60))     # rounded up, like the lobby's length (accommodations.length_minutes)
    mode, typed_reason = accommodations.answer_mode(meta, answer_mode)
    session = {
        "state": "ACTIVE", "turn": 1, "asked": [], "history": [], "transcript": [], "warned": False,
        "started_at": _iso(now), "deadline": flow["deadline"], "stages": flow,
        "last_activity": _iso(now), "max_questions": len(plan), "duration_min": duration,
        "context": context, "processing": None,
        "kit": {"version": kit.get("version"), "hash": kit.get("hash"), "origin": kit.get("origin"),
                "job_id": kit.get("job_id"), "max_follow_ups": int((kit.get("settings") or {}).get("max_follow_ups", 2))},
        "plan": plan, "plan_index": 0, "follow_ups_used": 0, "current_kind": "question", "decisions": [],
        "answer_mode": mode, **({"typed_reason": typed_reason} if typed_reason else {}),
    }
    meta["preflight"] = {**accommodations.preflight(preflight), "at": _iso(now)}
    # Notes the hiring team left before the start are used after the first answer: the first
    # question itself is the kit's, the same for every candidate.
    first = plan[0]["asked_text"]
    first_name = (context.get("candidate_name") or "there").split()[0]
    greeting = (
        f"Hi {first_name}, thanks for joining, and welcome. I'm the interviewer for the {context['role_title']} role. "
        f"We have about {minutes} minutes and {len(plan)} main questions, mostly about your own experience, and I "
        f"might ask a follow-up or two along the way."
        + (" At the end there's time for your questions, too." if stages.has_stage(flow, "close") else "")
        + (" Take your time with each answer, and send it when you're done." if mode == "typed" else
           " Take your time with each answer, and just pause when you're done.")
        + f" Ready? Let's start. {first}"
    )
    session.update(current_text=greeting, question_text=first, asked=[first],
                   transcript=[{"speaker": "interviewer", "text": greeting, "turn": 1, "kind": "question", "at": _iso(now),
                                "kit_q": 1, "qid": plan[0]["qid"]}])
    meta["session"] = session
    await _save(row, meta, status=RoomStatus.ACTIVE.value, started_at=_iso(now))
    await _append_transcript(room.interview_id, "interviewer", greeting, 1)
    log_event(run_id=meta.get("run_id") or str(room_id), source="interview_engine", event_type="interview_started",
              payload={"room_id": str(room_id), "candidate_id": room.candidate_id, "template": flow["template"],
                       "kit_hash": kit.get("hash"), "kit_version": kit.get("version"), "questions": len(plan),
                       "answer_mode": mode, "time_factor": flow.get("time_factor")})
    return _active_payload(session, await _speech(greeting))


@llm_metrics.track("answer")
async def answer(room_id: str, turn: int, text: str, mode: str = "voice",
                 pastes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The candidate's answer to the prompt `turn`. `mode` says whether they spoke or typed it; a typed answer
    brings the text pasted into it ({chars, lines, src, how}; accommodations.pastes) for the integrity monitor."""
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

    if (stages.current(session.get("stages")) or {}).get("type") in ("fix", "build"):
        raise SessionError(409, "The coding exercise is in progress.", "in_fix")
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
    plan = session.get("plan") or []
    flow = session.get("stages")
    stage = stages.current(flow)
    in_close = bool(stage and stage["type"] == "close")
    in_defend = bool(stage and stage["type"] == "defend")
    in_read = bool(stage and stage["type"] == "read")
    kit_ref: dict[str, Any] = {}
    if plan and not in_close and not in_defend and not in_read:
        pos = min(int(session.get("plan_index") or 0), len(plan) - 1)
        kit_ref = {"qid": plan[pos]["qid"], "kit_q": pos + 1}
    if in_defend and (session.get("defend") or {}).get("probes"):
        probes = session["defend"]["probes"]
        kit_ref["probe"] = probes[min(int(session["defend"].get("index") or 0), len(probes) - 1)]["id"]
    if in_read and (session.get("read") or {}).get("questions"):
        ids = session["read"]["questions"]
        kit_ref["read_q"] = ids[min(int(session["read"].get("index") or 0), len(ids) - 1)]
    if stage:
        kit_ref["stage"] = stage["type"]
    typed = {"mode": "typed"} if mode == "typed" else {}
    pasted = accommodations.pastes(pastes) if typed else []
    session.setdefault("history", []).append({"question": question, "answer": text, **kit_ref, **typed,
                                              "kind": session.get("current_kind") or "question"})
    session.setdefault("transcript", []).append({"speaker": "candidate", "text": text, "turn": turn, **kit_ref,
                                                 **typed, **({"pastes": pasted} if pasted else {}), "at": _iso(_now())})
    session["last_activity"] = _iso(_now())
    await _append_transcript(row["interview_id"], "candidate", text, turn)
    try:
        await db.insert("interview_qa_logs", {
            "session_id": row["interview_id"], "question_number": turn, "question_text": question,
            "candidate_answer_transcript": text,
            "metadata": {"candidate_id": row["candidate_id"], "interview_id": row["interview_id"],
                         "role_id": meta.get("role_id"), "room_id": str(row["room_id"]),
                         "kind": session.get("current_kind") or "question", **kit_ref, **typed,
                         "kit_hash": (session.get("kit") or {}).get("hash")},
            "timestamp": _iso(_now()),
        })
    except Exception as exc:
        logger.warning("interview_qa_logs insert failed for room %s: %s", room_id, exc)

    if in_close:
        return await _close_turn(row, meta, session, room_id, turn, text)
    if in_defend:
        return await _defend_turn(row, meta, session, room_id, turn, text)
    if in_read:
        return await _read_turn(row, meta, session, room_id, turn, text)
    # Talk runs on its own stage clock, so the Close stage keeps its minutes.
    remaining = _paced(session, stages.time_left(flow, _now()) if stage else _remaining(session))
    if plan:
        return await _next_kit_turn(row, meta, session, room_id, turn, text, remaining)

    # Sessions started before interview kits existed keep their original free-form questioning.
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
    session["transcript"].append({"speaker": "interviewer", "text": spoken, "turn": turn + 1, "at": _iso(_now())})
    meta["session"] = session
    await _save(row, meta)
    await _append_transcript(row["interview_id"], "interviewer", spoken, turn + 1)
    await _mark_notes_applied(notes, turn + 1)
    return _active_payload(session, await _speech(spoken))


async def _close(row: dict[str, Any], meta: dict[str, Any], session: dict[str, Any], reason: str, ended_by: str,
                 lead: str = "") -> dict[str, Any]:
    first_name = ((session.get("context") or {}).get("candidate_name") or "there").split()[0]
    asked_questions = any(h.get("stage") == "close" for h in session.get("history") or [])
    closing = _join_spoken(lead, _closing_text(reason, first_name, after_questions=asked_questions,
                                               next_steps_said="email" in lead.lower()))
    session.setdefault("transcript", []).append({"speaker": "interviewer", "text": closing, "turn": session.get("turn"), "at": _iso(_now()),
                                                 "kind": "closing"})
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
    flow = session.get("stages")

    # The interview plan: what has been / will be asked, with the competencies each question covers.
    kit = meta.get("kit") if isinstance(meta.get("kit"), dict) else {}
    names = {c.get("id"): c.get("name") for c in kit.get("competencies") or []}
    # Evidence so far: what each answer showed, and how well each competency is covered.
    assessments = session.get("assessments") or []
    assessed = [{"turn": a.get("turn"), "kit_q": a.get("kit_q"), "status": a.get("status"),
                 "specificity": a.get("specificity"), "flags": a.get("flags") or [], "claims": a.get("claims") or [],
                 "evidence": [{**e, "name": names.get(e.get("competency_id"), e.get("competency_id"))}
                              for e in a.get("evidence") or []]}
                for a in assessments]
    plan = session.get("plan") or (interview_kits.plan_questions(kit, int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN))
                                   if kit.get("questions") else [])
    plan_view = [{"qid": p["qid"], "kind": p.get("kind", "core"), "text": p.get("asked_text") or p.get("text"),
                  "competencies": [names.get(c, c) for c in p.get("competency_ids") or []]} for p in plan]
    kit_view = {"version": kit.get("version"), "hash": (kit.get("hash") or "")[:12], "origin": kit.get("origin"),
                "approved_by": (kit.get("approved_by") or {}).get("name"),
                "max_follow_ups": int((kit.get("settings") or {}).get("max_follow_ups", 2))} if kit else None
    return {
        "room_id": str(row["room_id"]),
        "kit": kit_view,
        "candidate_name": ctx.get("candidate_name") or meta.get("candidate_name") or "Candidate",
        "candidate_email": meta.get("candidate_email"),
        "role_title": ctx.get("role_title") or meta.get("role_title") or "Interview",
        "slot_iso": meta.get("slot_iso"),
        "duration_minutes": int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN),
        "length_minutes": accommodations.length_minutes(meta, int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN)),
        "accommodations": accommodations.staff_view(meta, int(meta.get("duration_minutes") or DEFAULT_DURATION_MIN)),
        "preflight": meta.get("preflight"),
        "status": status,
        "join_window": join_window(meta, row.get("status") or RoomStatus.SCHEDULED.value),
        "session": {
            "answer_mode": session.get("answer_mode"),
            "typed_reason": session.get("typed_reason"),
            "state": session.get("state") or "NOT_STARTED",
            "turn": int(session.get("turn") or 0),
            "max_questions": int(session.get("max_questions") or len(plan) or meta.get("max_questions") or DEFAULT_MAX_QUESTIONS),
            "answered": len([h for h in session.get("history") or [] if h.get("stage") != "close"]),
            "remaining_seconds": _remaining(session) if session.get("state") == "ACTIVE" else None,
            "started_at": session.get("started_at"),
            "last_activity": session.get("last_activity"),
            "thinking": thinking,
            # "next_stage" while the coding stage hands over (e.g. while the Defend questions are planned)
            "thinking_about": processing.get("what") if thinking else None,
            "transcript": session.get("transcript") or [],
            "plan": plan_view,
            "plan_index": int(session.get("plan_index") or 0),
            "current_kind": session.get("current_kind") or "question",
            "follow_ups_used": int(session.get("follow_ups_used") or 0),
            "decisions": session.get("decisions") or [],
            "coverage": evidence.coverage(assessments, kit.get("competencies") or []),
            "assessments": assessed,
            "template": ({"id": flow["template"], "name": flow.get("name"), "fallback_from": flow.get("fallback_from"),
                          "fallback_name": (stages.TEMPLATES.get(flow.get("fallback_from") or "") or {}).get("name")}
                         if flow else None),
            "stage": stages.current_view(flow, _now()) if session.get("state") == "ACTIVE" else None,
            "stages": stages.timeline(flow, _now()) if flow else _planned_stages(meta),
            "stage_log": (flow or {}).get("log") or [],
            "read": _read_staff_view(session),
            "fix": _fix_staff_view(session),
            "defend": _defend_staff_view(session),
        },
        "notes": notes,
        "ended_by": meta.get("ended_by"),
        "end_reason": meta.get("end_reason"),
        "evaluation_status": meta.get("evaluation_status"),
        "server_time": _iso(_now()),
    }


async def reliability(room_id: str) -> dict[str, Any]:
    """The interview's model calls added up (time, tokens, estimated cost) and what was degraded, for staff."""
    row = await _load_row(room_id)
    flow = ((row.get("metadata") or {}).get("session") or {}).get("stages") or {}
    out = llm_metrics.summary(str(row["room_id"]))
    if flow.get("fallback_from"):
        wanted = (stages.TEMPLATES.get(flow["fallback_from"]) or {}).get("name") or flow["fallback_from"]
        out["degradations"].insert(0, {"kind": "template", "count": 1,
                                       "text": f"Scheduled as {wanted}, but it could not run here; the interview "
                                               f"switched to {flow.get('name') or flow.get('template')}."})
    return out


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
