"""HR interview scheduling service.

Flow
────
1. HR picks a candidate, role, date/time and duration → `schedule_interview()`
   creates the `interviews` row, a SCHEDULED interview room, and emails the
   candidate a join link.
2. The candidate opens the link. `public_room_info()` tells the lobby whether
   the room is open yet (`join_window()`): it opens JOIN_EARLY_MINUTES before
   the slot and closes JOIN_LATE_MINUTES after the slot ends.
3. HR can list, reschedule, cancel, or resend the invite, and set accommodations
   (extra time, typed answers; app/rooms/accommodations.py) until the interview
   starts: `set_accommodations()`. With extra time the slot is that much longer.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html as html_lib
import logging
import uuid
from typing import Any
from zoneinfo import ZoneInfo

from app.rooms import accommodations as adjustments
from app.services.database import db
from app.services.email_handler import send_email
from app.supabase_client import log_event

logger = logging.getLogger("talentops.interview_scheduler")

JOIN_EARLY_MINUTES = 15   # candidate may enter the room this long before the slot
JOIN_LATE_MINUTES = 30    # ...and up to this long after the scheduled end
DEFAULT_DURATION_MINUTES = 30
ACTIVE_STATUSES = {"SCHEDULED", "WAITING", "ACTIVE"}


# ── time helpers ─────────────────────────────────────────────────────────────

def parse_slot(slot_iso: str) -> dt.datetime:
    """Parse an ISO timestamp; naive values are treated as UTC."""
    value = dt.datetime.fromisoformat(slot_iso.strip().replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _tz(name: str | None) -> dt.tzinfo:
    try:
        return ZoneInfo(name or "UTC")
    except Exception:
        return dt.timezone.utc


def format_slot(slot_iso: str, tz_name: str | None) -> tuple[str, str]:
    try:
        local = parse_slot(slot_iso).astimezone(_tz(tz_name))
        return local.strftime("%A, %B %d, %Y"), local.strftime("%I:%M %p %Z").lstrip("0")
    except Exception:
        return slot_iso, ""


def join_window(metadata: dict[str, Any], status: str) -> dict[str, Any]:
    """Decide whether a candidate may enter the room right now."""
    status = (status or "SCHEDULED").upper()
    if metadata.get("cancelled"):
        return {"can_join": False, "reason": "cancelled", "message": "This interview has been cancelled."}
    if status not in ACTIVE_STATUSES:
        return {"can_join": False, "reason": "completed", "message": "This interview has already been completed."}

    slot_iso = metadata.get("slot_iso")
    if not slot_iso:
        return {"can_join": True, "reason": "open", "opens_at": None, "closes_at": None}

    try:
        slot = parse_slot(slot_iso)
    except Exception:
        return {"can_join": True, "reason": "open", "opens_at": None, "closes_at": None}

    duration = adjustments.length_minutes(metadata, int(metadata.get("duration_minutes") or DEFAULT_DURATION_MINUTES))
    opens_at = slot - dt.timedelta(minutes=JOIN_EARLY_MINUTES)
    closes_at = slot + dt.timedelta(minutes=duration + JOIN_LATE_MINUTES)
    now = _now()
    base = {"opens_at": opens_at.isoformat(), "closes_at": closes_at.isoformat(), "slot_iso": slot.isoformat()}

    if status == "ACTIVE":
        return {**base, "can_join": True, "reason": "in_progress"}
    if now < opens_at:
        return {**base, "can_join": False, "reason": "too_early",
                "message": f"The room opens {JOIN_EARLY_MINUTES} minutes before your scheduled time."}
    if now > closes_at:
        return {**base, "can_join": False, "reason": "expired",
                "message": "The window for this interview has passed. Please contact the recruiter to reschedule."}
    return {**base, "can_join": True, "reason": "open"}


# ── email rendering ──────────────────────────────────────────────────────────

def render_interview_invite_email(
    candidate_name: str,
    role_title: str,
    slot_iso: str,
    room_url: str,
    timezone_str: str = "UTC",
    duration_minutes: int = DEFAULT_DURATION_MINUTES,
    rescheduled: bool = False,
    accommodations: dict[str, Any] | None = None,
    updated: bool = False,
) -> tuple[str, str, str]:
    """Return (subject, html_body, plain_text) for an interview invitation. `duration_minutes` is the real
    length, with any extra time; `accommodations` what has been arranged; `updated`: they've just changed."""
    formatted_date, formatted_time = format_slot(slot_iso, timezone_str)
    verb = "Rescheduled" if rescheduled else "Updated" if updated else "Invitation"
    subject = f"Interview {verb}: {role_title} — {formatted_date}"
    arranged = adjustments.labels(accommodations)
    typed = bool((accommodations or {}).get("typed_answers"))

    intro = (
        f"Your interview for the {role_title} position has been rescheduled. The new details are below."
        if rescheduled else
        f"Your interview for the {role_title} position has been updated with the adjustments below."
        if updated else
        f"Thank you for your interest in the {role_title} position. We'd like to invite you to an interview."
    )
    fmt = ("AI-led interview: the questions are spoken and shown on screen, and you type your answers" if typed
           else "AI-led voice interview (you answer out loud)")
    arranged_line = f"- Arranged for you: {', '.join(arranged)}\n" if arranged else ""
    steps = (
        [f"Open the link on a laptop or desktop using Chrome or Edge. The room opens {JOIN_EARLY_MINUTES} minutes before your start time.",
         "In the room, a short check tests your speaker and browser, then you confirm consent.",
         "Find a quiet place with a stable internet connection.",
         "The interviewer asks each question out loud and shows it on screen. Type your answer and send it."]
        if typed else
        [f"Open the link on a laptop or desktop using Chrome or Edge. The room opens {JOIN_EARLY_MINUTES} minutes before your start time.",
         "Allow microphone access when your browser asks. A short check tests your microphone, speaker and browser.",
         "Find a quiet place with a stable internet connection.",
         "Once you join, the interviewer will ask questions out loud. Answer by speaking; your answer is sent after you pause."]
    )
    adjust = ("Need anything else adjusted? Reply to this email before the interview." if arranged else
              "Need an adjustment, such as extra time or typing your answers instead of speaking? Reply to this "
              "email before the interview and we'll arrange it.")

    plain_text = f"""Hi {candidate_name},

{intro}

Interview details
- Role: {role_title}
- Date: {formatted_date}
- Time: {formatted_time}
- Duration: about {duration_minutes} minutes
- Format: {fmt}
{arranged_line}- Join link: {room_url}

How to join
""" + "\n".join(f"{i}. {step}" for i, step in enumerate(steps, start=1)) + f"""

The session is recorded and transcribed for evaluation. You'll be asked to confirm consent before it starts.

{adjust}
If you need to reschedule, reply to this email.

Best regards,
The TalentOps Hiring Team
"""

    e = html_lib.escape
    html_body = f"""<!DOCTYPE html>
<html><body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;color:#1e293b;line-height:1.6;background:#f8fafc;padding:24px;">
<div style="max-width:600px;margin:0 auto;background:#fff;border:1px solid #e2e8f0;border-radius:8px;padding:28px;">
  <h2 style="margin-top:0;color:#0f172a;">Interview {e(verb.lower())} — {e(role_title)}</h2>
  <p>Hi {e(candidate_name)},</p>
  <p>{e(intro)}</p>
  <div style="background:#f0fdfa;border-left:4px solid #0891b2;padding:16px;border-radius:4px;margin:20px 0;">
    <p style="margin:4px 0;"><strong>Date:</strong> {e(formatted_date)}</p>
    <p style="margin:4px 0;"><strong>Time:</strong> {e(formatted_time)}</p>
    <p style="margin:4px 0;"><strong>Duration:</strong> about {duration_minutes} minutes</p>
    <p style="margin:4px 0;"><strong>Format:</strong> {e(fmt)}</p>
    {f'<p style="margin:4px 0;"><strong>Arranged for you:</strong> {e(", ".join(arranged))}</p>' if arranged else ""}
    <p style="margin:16px 0 0;"><a href="{e(room_url)}" style="display:inline-block;background:#0891b2;color:#fff;text-decoration:none;padding:12px 22px;border-radius:6px;font-weight:600;">Join interview room</a></p>
    <p style="margin:8px 0 0;font-size:13px;color:#64748b;">{e(room_url)}</p>
  </div>
  <h4 style="margin-bottom:4px;">Before you join</h4>
  <ul style="margin-top:4px;">
    {"".join(f"<li>{e(step)}</li>" for step in steps)}
  </ul>
  <p style="font-size:13px;color:#64748b;border-top:1px solid #e2e8f0;padding-top:14px;margin-top:24px;">
    The session is recorded and transcribed for evaluation; you'll confirm consent before it starts.
    {e(adjust)} To reschedule, reply to this email.<br><br>— The TalentOps Hiring Team
  </p>
</div></body></html>"""
    return subject, html_body, plain_text


def render_cancellation_email(candidate_name: str, role_title: str, slot_iso: str, tz_name: str) -> tuple[str, str]:
    formatted_date, formatted_time = format_slot(slot_iso, tz_name) if slot_iso else ("", "")
    when = f" on {formatted_date} at {formatted_time}" if formatted_date else ""
    subject = f"Interview cancelled: {role_title}"
    body = (
        f"Hi {candidate_name},\n\n"
        f"Your interview for the {role_title} position{when} has been cancelled. "
        f"The previous interview link will no longer work.\n\n"
        f"The recruiter will reach out if there are next steps.\n\n"
        f"Best regards,\nThe TalentOps Hiring Team\n"
    )
    return subject, body


# ── lookups ──────────────────────────────────────────────────────────────────

async def _get_candidate(candidate_id: str) -> dict[str, Any]:
    rows = await db.query("candidates", id=candidate_id)
    if not rows:
        raise LookupError(f"Candidate not found: {candidate_id}")
    return rows[0]


async def _ensure_role(role_title: str, job_description: str) -> str:
    """Return a role id for this title, creating the `roles` row if needed (FK for interviews)."""
    slug = hashlib.sha1(role_title.strip().lower().encode()).hexdigest()[:10]
    role_id = f"role-{slug}"
    try:
        if not await db.query("roles", id=role_id):
            await db.insert("roles", {
                "id": role_id,
                "jd": job_description or role_title,
                "frozen": True,
                "difficulty_level": "L2",
                "rubric": {"standard": role_title, "difficulty_level": "L2", "competencies": []},
            })
    except Exception as exc:
        logger.warning("Could not ensure role row %s: %s", role_id, exc)
    return role_id


async def _send_invite_for_room(room_meta: dict[str, Any], room_url: str, rescheduled: bool = False,
                                updated: bool = False) -> dict[str, Any]:
    subject, html_body, plain = render_interview_invite_email(
        candidate_name=room_meta.get("candidate_name") or "Candidate",
        role_title=room_meta.get("role_title") or "Open Position",
        slot_iso=room_meta.get("slot_iso") or "",
        room_url=room_url,
        timezone_str=room_meta.get("timezone") or "UTC",
        duration_minutes=adjustments.length_minutes(room_meta, int(room_meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES)),
        rescheduled=rescheduled,
        accommodations=adjustments.of(room_meta),
        updated=updated,
    )
    return await send_email(to=room_meta["candidate_email"], subject=subject, body=plain, html=html_body)


def _normalize_slot(raw: Any) -> str | None:
    if not raw:
        return None
    try:
        return parse_slot(str(raw)).isoformat()
    except Exception:
        return None


def _display_status(row: dict[str, Any], meta: dict[str, Any], window: dict[str, Any]) -> str:
    """HR-facing status. Adds CANCELLED / MISSED / INTERRUPTED to the DB states."""
    status = row.get("status") or "SCHEDULED"
    if meta.get("cancelled"):
        return "CANCELLED"
    if status in ("SCHEDULED", "WAITING") and window.get("reason") == "expired":
        return "MISSED"
    if status == "ACTIVE":
        from app.rooms.interview_engine import is_stale
        session = meta.get("session") or {}
        if not session or is_stale(session):
            return "INTERRUPTED"
    return status


def _room_to_dict(row: dict[str, Any], candidate: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = dict(row.get("metadata") or {})
    status = row.get("status") or "SCHEDULED"
    slot_iso = _normalize_slot(meta.get("slot_iso"))
    if meta.get("slot_iso") and not slot_iso:
        meta.pop("slot_iso")          # legacy free-text slot: treat as unscheduled
    window = join_window(meta, status)
    return {
        "room_id": str(row.get("room_id")),
        "room_url": row.get("room_url"),
        "interview_id": row.get("interview_id"),
        "candidate_id": row.get("candidate_id"),
        "candidate_name": meta.get("candidate_name") or (candidate or {}).get("name") or row.get("candidate_id"),
        "candidate_email": meta.get("candidate_email") or (candidate or {}).get("email"),
        "role_title": meta.get("role_title") or meta.get("role_id") or "—",
        "slot_iso": slot_iso,
        "timezone": meta.get("timezone") or "UTC",
        "duration_minutes": int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES),
        "length_minutes": adjustments.length_minutes(meta, int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES)),
        "accommodations": adjustments.staff_view(meta, int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES)),
        "answer_mode": (meta.get("session") or {}).get("answer_mode"),
        "typed_reason": (meta.get("session") or {}).get("typed_reason"),
        "typed_answers": sum(1 for t in (meta.get("session") or {}).get("transcript") or []
                             if t.get("speaker") == "candidate" and t.get("mode") == "typed"),
        "preflight": meta.get("preflight"),
        "template": meta.get("template") or "qa",
        "status": _display_status(row, meta, window),
        "invite_status": meta.get("invite_status"),
        "invite_error": meta.get("invite_error"),
        "ended_by": meta.get("ended_by"),
        "evaluation_status": meta.get("evaluation_status"),
        "questions_answered": meta.get("questions_answered"),
        "decision": meta.get("decision"),
        "role_id": meta.get("role_id"),
        "application_id": meta.get("application_id"),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at"),
        "join_window": window,
    }


def default_task(template: str) -> str:
    """The coding task a format with code uses when none is chosen."""
    from app.rooms import stages
    return (stages.TEMPLATES.get(template) or {}).get("task") or "py-fastapi-orders"


def task_problem(task_id: str, template: str) -> str | None:
    """Why a coding task can't be used for a format, or None when it fits: every bug ticket (Fix) and
    feature (Build) the format has must be proven by scripts/validate_task.py, and the Read stage needs
    enough questions about the code."""
    from app.rooms import stages
    from app.workspace import tasks as task_bank
    if task_id not in task_bank.task_ids():
        return f"There's no coding task called {task_id}."
    if (len(task_bank.validated_bugs(task_id)) < stages.items_of(template, "fix")
            or len(task_bank.validated_features(task_id)) < stages.items_of(template, "build")):
        return "That coding task hasn't been validated for this format. Run scripts/validate_task.py."
    if len(task_bank.read_questions(task_id)) < stages.items_of(template, "read"):
        return "That coding task doesn't have enough questions for the Read stage."
    return None


def task_choices(template: str) -> list[dict[str, Any]]:
    """The coding tasks a recruiter can pick for a format with code: the ones that fit it, the format's
    own task first."""
    from app.rooms import stages
    from app.workspace import stacks, tasks as task_bank
    if not stages.uses_task(template):
        return []
    default = default_task(template)
    out = []
    for task_id in sorted(task_bank.task_ids(), key=lambda t: (t != default, t)):
        if task_problem(task_id, template) is None:
            m = task_bank.manifest(task_id)
            out.append({"id": task_id, "title": m["title"], "summary": m.get("summary"),
                        "stack": stacks.label(m["stack"]), "default": task_id == default})
    return out


def _job_post_text(job: dict[str, Any]) -> str:
    """The job post as plain text: the facts the interviewer can share when the candidate asks about the role."""
    parts = [job.get("summary"), job.get("description"),
             f"Requirements:\n{job['requirements']}" if job.get("requirements") else "",
             " · ".join(str(x) for x in (job.get("department"), job.get("location"), job.get("workplace"),
                                          job.get("employment_type")) if x),
             f"Salary range: {job['salary_range']}" if job.get("salary_range") else ""]
    return "\n\n".join(str(p).strip() for p in parts if p and str(p).strip())


# ── public API ───────────────────────────────────────────────────────────────

async def schedule_interview(
    candidate_id: str,
    slot_iso: str,
    duration_minutes: int = DEFAULT_DURATION_MINUTES,
    timezone_str: str = "UTC",
    role_title: str = "",
    job_description: str = "",
    run_id: str | None = None,
    send_invite: bool = True,
    application_id: str | None = None,
    template: str | None = None,
    ai_policy: str | None = None,
    accommodations: dict[str, Any] | None = None,
    scheduled_by: dict[str, Any] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """HR schedules an interview: create interview + room, then email the candidate. `accommodations`:
    extra time and typed answers, if the candidate asked for them (app/rooms/accommodations.py).
    `task_id`: the coding task for a format with code (the format's own task when not given)."""
    candidate = await _get_candidate(candidate_id)
    candidate_email = (candidate.get("email") or "").strip()
    if not candidate_email or "@" not in candidate_email:
        raise ValueError(f"Candidate {candidate.get('name') or candidate_id} has no valid email address on file.")

    slot = parse_slot(slot_iso)
    if slot < _now() - dt.timedelta(minutes=5):
        raise ValueError("The interview time must be in the future.")
    # Interview format (app/rooms/stages.py): which stages the interview has. A fixed-length format sets the length.
    from app.rooms import stages
    template = template or stages.DEFAULT_TEMPLATE
    if template not in stages.TEMPLATES or stages.TEMPLATES[template].get("internal"):
        raise ValueError(f"Unknown interview format: {template}.")
    if stages.replaced_by(template):
        newer = stages.TEMPLATES[stages.replaced_by(template)]["name"]
        raise ValueError(f"The {stages.TEMPLATES[template]['name']} format has been replaced by {newer}. "
                         "Choose that one instead.")
    if not stages.is_available(template):
        raise ValueError(f"The {stages.TEMPLATES[template]['name']} format needs "
                         f"{stages.missing_text(stages.missing_capabilities(template))}, which isn't built yet. "
                         "Choose another format.")
    duration_minutes = max(5, min(int(stages.duration_of(template, duration_minutes) or DEFAULT_DURATION_MINUTES), 180))
    arranged = adjustments.clean(accommodations)
    # The AI assistant's mode in the coding stages (app/workspace/assistant.py); formats without one ignore it.
    if ai_policy is not None and ai_policy not in stages.CHOOSABLE_AI_POLICIES:
        raise ValueError(f"Unknown assistant mode: {ai_policy}. Choose pair, explain or off.")
    ai_policy = ai_policy if stages.has_assistant(template) else None
    if stages.uses_task(template):
        from app.workspace.runner import runner_kind
        if stages.work_items(template) and runner_kind() == "none":
            raise ValueError("Coding formats need Vercel Sandbox, which isn't set up on this server yet.")
        task_id = task_id or default_task(template)
        problem = task_problem(task_id, template)
        if problem:
            raise ValueError(problem)
    else:
        task_id = None                             # a format without code ignores a task sent with it

    # Interview kit: an interview for a job uses the job's approved kit, frozen into the room so
    # later edits can't change it. Interviews that aren't tied to a job use the general kit.
    from app.services import hiring_store, interview_kits
    job = None
    if application_id:
        application = hiring_store.get("applications", application_id)
        job = hiring_store.get("jobs", application["job_id"]) if application else None
    if job:
        kit = interview_kits.approved_copy(job["id"])
        if not kit:
            raise ValueError(f"The interview kit for {job.get('title') or 'this job'} hasn't been approved yet. "
                             "Open the job's Interview kit tab, review it and approve it, then schedule the interview.")
        role_title = role_title or job.get("title") or ""
        job_description = job_description or _job_post_text(job)   # what the interviewer may tell the candidate
    else:
        kit = interview_kits.general_copy(role_title)

    # Role / rubric context: explicit values win, then the pipeline run's rubric.
    if run_id and not (role_title and job_description):
        try:
            rubric_rows = await db.query("rubrics", run_id=run_id)
            if rubric_rows:
                role_title = role_title or rubric_rows[0].get("role_title") or ""
                job_description = job_description or rubric_rows[0].get("standard") or ""
        except Exception as exc:
            logger.warning("Could not load rubric for run %s: %s", run_id, exc)
    role_title = (role_title or "Open Position").strip()
    job_description = (job_description or role_title).strip()
    role_id = await _ensure_role(role_title, job_description)
    run_id = run_id or f"run-hr-{uuid.uuid4().hex[:8]}"

    interview_id = f"iv-{uuid.uuid4().hex[:12]}"
    try:
        await db.insert("interviews", {
            "id": interview_id, "candidate_id": candidate_id, "role_id": role_id, "transcript": [],
        })
    except Exception as exc:
        logger.warning("Could not create interviews row %s: %s", interview_id, exc)

    metadata = {
        "role_id": role_id,
        "role_title": role_title,
        "job_description": job_description,
        "run_id": run_id,
        "slot_iso": slot.isoformat(),
        "timezone": timezone_str or "UTC",
        "duration_minutes": duration_minutes,
        "template": template,
        "task_id": task_id,
        "ai_policy": ai_policy,
        "candidate_name": candidate.get("name") or "Candidate",
        "candidate_email": candidate_email,
        "scheduled_by": "hr",
        "scheduled_at": _now().isoformat(),
        "kit": kit,
        "job_id": job["id"] if job else None,
    }
    if arranged:
        metadata["accommodations"] = _stamped(arranged, scheduled_by)
    if application_id:
        metadata["application_id"] = application_id

    from app.rooms.room_manager import room_manager
    room = await room_manager.create_room(
        candidate_id=candidate_id, interview_id=interview_id, run_id=run_id, metadata=metadata,
    )

    email_record: dict[str, Any] = {"status": "skipped"}
    if send_invite:
        email_record = await _send_invite_for_room(metadata, room.room_url)
    await room_manager.update_metadata(room.room_id, {
        "invite_status": email_record.get("status"),
        "invite_error": email_record.get("error", ""),
    })

    log_event(run_id=run_id, source="interview_scheduler", event_type="interview_scheduled", payload={
        "candidate_id": candidate_id, "room_id": room.room_id, "slot_iso": metadata["slot_iso"],
        "invite_status": email_record.get("status"),
    })

    row = {
        "room_id": room.room_id, "room_url": room.room_url, "interview_id": interview_id,
        "candidate_id": candidate_id, "status": room.status.value,
        "metadata": {**metadata, "invite_status": email_record.get("status"), "invite_error": email_record.get("error", "")},
    }
    return {"status": "scheduled", "interview": _room_to_dict(row, candidate), "email": email_record}


async def list_scheduled_interviews() -> list[dict[str, Any]]:
    import asyncio
    rows, cand_rows, scorecard_rows = await asyncio.gather(
        db.select("interview_rooms"),
        db.select("candidates", "id,name,email"),
        db.select("scorecards", "interview_id,created_at,final_recommendation"),
    )
    candidates = {c.get("id"): c for c in cand_rows}
    # Interviews abandoned mid-way (tab closed, network lost) are wrapped up here so they reach review.
    from app.rooms.interview_engine import expire_if_stale, is_stale
    for r in rows:
        if r.get("status") == "ACTIVE" and is_stale((r.get("metadata") or {}).get("session") or {}):
            try:
                await expire_if_stale(r)
            except Exception as exc:
                logger.warning("Could not end abandoned interview %s: %s", r.get("room_id"), exc)
    items = [_room_to_dict(r, candidates.get(r.get("candidate_id"))) for r in rows if not str(r.get("interview_id", "")).startswith("debrief")]

    # Attach the AI recommendation for completed interviews (one scorecards query)
    try:
        scorecards: dict[str, dict[str, Any]] = {}
        for sc in scorecard_rows:
            key = sc.get("interview_id")
            if key and (key not in scorecards or str(sc.get("created_at") or "") > str(scorecards[key].get("created_at") or "")):
                scorecards[key] = sc
        for item in items:
            sc = scorecards.get(item["interview_id"]) or scorecards.get(item["room_id"])
            rec = (sc or {}).get("final_recommendation") or {}
            item["ai_recommendation"] = rec.get("hiring_recommendation")
            score = rec.get("overall_suitability_score")
            item["ai_score"] = round(float(score)) if isinstance(score, (int, float)) or (isinstance(score, str) and score.replace(".", "", 1).isdigit()) else None
    except Exception as exc:
        logger.warning("Could not attach scorecards to interview list: %s", exc)

    items.sort(key=lambda i: i.get("slot_iso") or i.get("created_at") or "", reverse=True)
    return items


async def _load_room_row(room_id: str) -> dict[str, Any]:
    rows = await db.query("interview_rooms", room_id=room_id)
    if not rows:
        raise LookupError(f"Interview room not found: {room_id}")
    return rows[0]


async def reschedule_interview(room_id: str, slot_iso: str, duration_minutes: int | None = None,
                               timezone_str: str | None = None, notify: bool = True) -> dict[str, Any]:
    row = await _load_room_row(room_id)
    meta = dict(row.get("metadata") or {})
    if meta.get("cancelled") or row.get("status") not in ("SCHEDULED", "WAITING"):
        raise ValueError("Only upcoming interviews that haven't started can be rescheduled.")
    slot = parse_slot(slot_iso)
    if slot < _now() - dt.timedelta(minutes=5):
        raise ValueError("The new interview time must be in the future.")

    patch: dict[str, Any] = {"slot_iso": slot.isoformat(), "rescheduled_at": _now().isoformat()}
    from app.rooms import stages
    template = meta.get("template") or stages.DEFAULT_TEMPLATE
    fixed = (stages.TEMPLATES.get(template) or {}).get("minutes")
    if duration_minutes and not fixed:               # a fixed-length format keeps its length
        patch["duration_minutes"] = max(5, min(int(duration_minutes), 180))
    if timezone_str:
        patch["timezone"] = timezone_str
    meta.update(patch)

    email_record: dict[str, Any] = {"status": "skipped"}
    if notify and meta.get("candidate_email"):
        email_record = await _send_invite_for_room(meta, row["room_url"], rescheduled=True)
        patch["invite_status"] = email_record.get("status")
        patch["invite_error"] = email_record.get("error", "")

    from app.rooms.room_manager import room_manager
    await room_manager.update_metadata(room_id, patch)
    row["metadata"] = {**meta, **patch}
    return {"status": "rescheduled", "interview": _room_to_dict(row), "email": email_record}


async def cancel_interview(room_id: str, notify: bool = True) -> dict[str, Any]:
    row = await _load_room_row(room_id)
    meta = dict(row.get("metadata") or {})
    if meta.get("cancelled"):
        return {"status": "cancelled", "interview": _room_to_dict(row), "email": {"status": "skipped"}}
    if row.get("status") == "ACTIVE":
        raise ValueError("This interview is in progress and can't be cancelled. End it instead.")
    if row.get("status") not in ("SCHEDULED", "WAITING"):
        raise ValueError("This interview has already taken place and can't be cancelled.")

    email_record: dict[str, Any] = {"status": "skipped"}
    if notify and meta.get("candidate_email"):
        subject, body = render_cancellation_email(
            meta.get("candidate_name") or "Candidate", meta.get("role_title") or "Open Position",
            meta.get("slot_iso") or "", meta.get("timezone") or "UTC",
        )
        email_record = await send_email(meta["candidate_email"], subject, body)

    from app.rooms.room_manager import room_manager
    await room_manager.update_metadata(room_id, {"cancelled": True, "cancelled_at": _now().isoformat()})
    row["metadata"] = {**meta, "cancelled": True}
    return {"status": "cancelled", "interview": _room_to_dict(row), "email": email_record}


async def resend_invite(room_id: str) -> dict[str, Any]:
    row = await _load_room_row(room_id)
    meta = dict(row.get("metadata") or {})
    if meta.get("cancelled") or row.get("status") not in ACTIVE_STATUSES:
        raise ValueError("Invites can only be resent for upcoming interviews.")
    if not meta.get("candidate_email"):
        raise ValueError("No candidate email on file for this interview.")
    email_record = await _send_invite_for_room(meta, row["room_url"])
    from app.rooms.room_manager import room_manager
    await room_manager.update_metadata(room_id, {
        "invite_status": email_record.get("status"), "invite_error": email_record.get("error", ""),
    })
    row["metadata"] = {**meta, "invite_status": email_record.get("status")}
    return {"status": "resent", "interview": _room_to_dict(row), "email": email_record}


def _stamped(arranged: dict[str, Any], user: dict[str, Any] | None) -> dict[str, Any]:
    return {**arranged, "set_at": _now().isoformat(),
            "set_by": {"name": (user or {}).get("name") or "A recruiter", "role": (user or {}).get("role")}}


async def set_accommodations(room_id: str, accommodations: dict[str, Any] | None, user: dict[str, Any] | None = None,
                             notify: bool = True) -> dict[str, Any]:
    """Set or change the candidate's accommodations, until the interview starts (None clears them). With
    `notify`, the candidate gets the updated invitation."""
    row = await _load_room_row(room_id)
    meta = dict(row.get("metadata") or {})
    if meta.get("cancelled") or row.get("status") not in ("SCHEDULED", "WAITING") or (meta.get("session") or {}).get("state"):
        raise ValueError("Accommodations can only be changed before the interview starts.")
    arranged = adjustments.clean(accommodations)
    patch = {"accommodations": _stamped(arranged, user) if arranged else None}
    meta.update(patch)
    email_record: dict[str, Any] = {"status": "skipped"}
    if notify and meta.get("candidate_email"):
        email_record = await _send_invite_for_room(meta, row["room_url"], updated=True)
        patch.update(invite_status=email_record.get("status"), invite_error=email_record.get("error", ""))
    from app.rooms.room_manager import room_manager
    await room_manager.update_metadata(room_id, patch)
    row["metadata"] = {**meta, **patch}
    log_event(run_id=meta.get("run_id") or room_id, source="interview_scheduler", event_type="accommodations_set",
              payload={"room_id": room_id, "labels": adjustments.labels(arranged), "notified": email_record.get("status")})
    return {"status": "updated", "interview": _room_to_dict(row), "email": email_record}


def _ai_rules(meta: dict[str, Any]) -> dict[str, Any] | None:
    """The AI assistant's rules in the coding exercise, for the lobby: the mode, the messages and the
    hypothesis gate, as the exercise will apply them (app/workspace/assistant.py), with the Build stage's
    own rules under "build" when it follows Fix. None without a coding stage."""
    from app.rooms import stages
    flow = stages.build(stages.resolve(meta.get("template")), int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES),
                        meta.get("ai_policy"))
    work = [s for s in flow["stages"] if s["type"] in ("fix", "build")]
    if not work:
        return None
    try:
        from app.workspace import assistant
        rules = {s["type"]: assistant.resolve_policy(meta.get("task_id") or "", s.get("ai_policy"), s["type"])
                 for s in work}
    except Exception as exc:                     # a task no longer in the bank: say nothing rather than guess
        logger.warning("The assistant's rules for %s couldn't be read: %s", meta.get("task_id"), exc)
        return None
    first = rules[work[0]["type"]]
    return {**first, **({"build": rules["build"]} if "build" in rules and first.get("stage") != "build" else {})}


def _coding_task(meta: dict[str, Any]) -> dict[str, Any] | None:
    """The coding task's language and a few of its files, for the lobby: the candidate learns the language
    before joining, and the workspace tour shows the task's own files. Only what the workspace shows anyway:
    the first two code files by name and the visible test file, never chosen by where the bugs are. None
    without a task, or with one no longer in the bank."""
    task_id = meta.get("task_id")
    if not task_id:
        return None
    try:
        from app.workspace import stacks, tasks
        lang = tasks.language(task_id)
        code = sorted(p for p in tasks.repo_files(task_id)
                      if p.endswith(".py" if lang == stacks.PYTHON else stacks.JS_EXTENSIONS)
                      and not p.endswith("__init__.py") and ".config." not in p)
        test = sorted(p for p in tasks.visible_tests(task_id) if tasks.is_test_file(p, lang))
        return {"stack": stacks.label(tasks.manifest(task_id)["stack"]), "files": code[:2] + test[:1]}
    except Exception as exc:                     # a task no longer in the bank: say nothing rather than guess
        logger.warning("The coding task %s couldn't be read for the lobby: %s", task_id, exc)
        return None


async def public_room_info(room_id: str) -> dict[str, Any]:
    """Candidate-safe room details for the lobby (no scores, no internal notes)."""
    row = await _load_room_row(room_id)
    meta = row.get("metadata") or {}
    return {
        "room_id": row["room_id"],
        "candidate_name": meta.get("candidate_name") or "Candidate",
        "role_title": meta.get("role_title") or "Interview",
        "slot_iso": meta.get("slot_iso"),
        "timezone": meta.get("timezone") or "UTC",
        "duration_minutes": int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES),
        "length_minutes": adjustments.length_minutes(meta, int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES)),
        "accommodations": adjustments.public(meta),
        "status": "CANCELLED" if meta.get("cancelled") else row.get("status"),
        "join_window": join_window(meta, row.get("status") or "SCHEDULED"),
        "stages": [{"type": s["type"], "label": s["candidate_label"], "minutes": s["minutes"]}
                   for s in _planned_stages(meta)],
        "ai_rules": _ai_rules(meta),
        "coding_task": _coding_task(meta),
    }


async def room_contact(room_id: str) -> dict[str, Any]:
    """Who is in a room and where they are, for a message sent from it (app/services/threads.py): the
    candidate, their application, and the stage and question the interview is on."""
    from app.rooms import stages
    row = await _load_room_row(room_id)
    meta = row.get("metadata") or {}
    session = meta.get("session") or {}
    stage = stages.current(session.get("stages"))
    return {
        "room_id": row["room_id"],
        "application_id": meta.get("application_id"),
        "candidate_id": row.get("candidate_id"),
        "candidate_name": meta.get("candidate_name") or "Candidate",
        "candidate_email": meta.get("candidate_email") or "",
        "role_title": meta.get("role_title") or "Interview",
        "status": "CANCELLED" if meta.get("cancelled") else row.get("status"),
        "turn": int(session.get("turn") or 0),
        "stage": {"type": stage["type"], "label": stage.get("candidate_label") or stage.get("label")} if stage else None,
    }


def _planned_stages(meta: dict[str, Any]) -> list[dict[str, Any]]:
    from app.rooms import stages
    return stages.planned(meta.get("template"), int(meta.get("duration_minutes") or DEFAULT_DURATION_MINUTES),
                          meta.get("ai_policy"), adjustments.factor(meta))
