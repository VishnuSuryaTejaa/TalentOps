"""Interview scheduling API: HR schedules, reschedules, cancels and re-sends interview invites, and sets a
candidate's accommodations (extra time, typed answers) until the interview starts."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from app.auth import require_roles
from pydantic import BaseModel, Field


router = APIRouter(prefix="/api/interviews", tags=["interviews"])


# ── HR scheduling ────────────────────────────────────────────────────────────

class AccommodationsIn(BaseModel):
    """What the candidate asked for (app/rooms/accommodations.py)."""
    extra_time: float | None = None   # 1.25, 1.5 or 2: every stage's clock runs this much longer
    typed_answers: bool = False       # they type their answers instead of speaking
    note: str = Field("", max_length=300)   # for the hiring team only, e.g. what was asked for and why


class ScheduleRequest(BaseModel):
    candidate_id: str
    slot_iso: str                      # ISO-8601; include an offset or Z
    duration_minutes: int = 30
    timezone: str = "UTC"              # IANA name used to format the invite
    role_title: str = ""
    job_description: str = ""
    run_id: str | None = None          # pipeline run whose rubric should be used
    send_invite: bool = True
    application_id: str | None = None  # job application this interview belongs to
    template: str = "qa"               # interview format (stages); see GET /api/interviews/formats
    ai_policy: str | None = None       # the AI assistant in its coding stages: "pair", "explain" or "off"
    task_id: str | None = Field(None, max_length=80)   # the coding task (a format's "tasks"); its own when not given
    accommodations: AccommodationsIn | None = None


class AccommodationsRequest(AccommodationsIn):
    notify: bool = True                # email the candidate the updated invitation


class RescheduleRequest(BaseModel):
    slot_iso: str
    duration_minutes: int | None = None
    timezone: str | None = None
    notify: bool = True


class CancelRequest(BaseModel):
    notify: bool = True


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=500, detail=str(exc))


@router.post("/schedule")
async def schedule(req: ScheduleRequest, user: dict[str, Any] = Depends(require_roles("recruiter"))):
    from app.services.interview_scheduler import schedule_interview
    try:
        result = await schedule_interview(
            candidate_id=req.candidate_id, slot_iso=req.slot_iso, duration_minutes=req.duration_minutes,
            timezone_str=req.timezone, role_title=req.role_title, job_description=req.job_description,
            run_id=req.run_id, send_invite=req.send_invite, application_id=req.application_id,
            template=req.template, ai_policy=req.ai_policy, task_id=req.task_id or None,
            accommodations=req.accommodations.model_dump() if req.accommodations else None, scheduled_by=user,
        )
    except Exception as exc:
        raise _http_error(exc)
    if req.application_id:
        from app.api.routes.jobs import link_interview
        link_interview(req.application_id, result["interview"]["room_id"], result["interview"].get("slot_iso") or req.slot_iso)
    return result


@router.get("/formats", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def formats(duration: int = 30):
    """Interview formats (stage templates): their stages and minutes at this length, whether they can run
    yet, and for a format with code the coding tasks that fit it ("tasks", its own first)."""
    from app.rooms import stages
    from app.services.interview_scheduler import task_choices
    from app.workspace.runner import runner_kind
    formats = stages.catalog(max(5, min(int(duration), 180)))
    for f in formats:
        f["tasks"] = task_choices(f["id"])
    if runner_kind() == "none":                   # coding formats need a sandbox runner on this server
        for f in formats:
            if stages.work_items(f["id"]):
                f["available"], f["missing"] = False, sorted(set(f["missing"]) | {"sandbox"})
                f["waiting_for"] = stages.missing_text(f["missing"])
    return {"formats": formats, "default": stages.DEFAULT_TEMPLATE}


@router.get("/scheduled", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def list_scheduled():
    from app.services.interview_scheduler import list_scheduled_interviews
    from app.services.email_handler import smtp_configured
    return {"interviews": await list_scheduled_interviews(), "email_configured": smtp_configured()}


@router.post("/{room_id}/reschedule", dependencies=[Depends(require_roles("recruiter"))])
async def reschedule(room_id: str, req: RescheduleRequest):
    from app.services.interview_scheduler import reschedule_interview
    try:
        return await reschedule_interview(room_id, req.slot_iso, req.duration_minutes, req.timezone, req.notify)
    except Exception as exc:
        raise _http_error(exc)


@router.post("/{room_id}/accommodations")
async def accommodations(room_id: str, req: AccommodationsRequest,
                         user: dict[str, Any] = Depends(require_roles("recruiter"))):
    """Set or change the candidate's accommodations before the interview starts (all off clears them)."""
    from app.services.interview_scheduler import set_accommodations
    try:
        return await set_accommodations(room_id, req.model_dump(exclude={"notify"}), user=user, notify=req.notify)
    except Exception as exc:
        raise _http_error(exc)


@router.post("/{room_id}/cancel", dependencies=[Depends(require_roles("recruiter"))])
async def cancel(room_id: str, req: CancelRequest | None = None):
    from app.services.interview_scheduler import cancel_interview
    try:
        return await cancel_interview(room_id, notify=(req.notify if req else True))
    except Exception as exc:
        raise _http_error(exc)


@router.post("/{room_id}/resend-invite", dependencies=[Depends(require_roles("recruiter"))])
async def resend(room_id: str):
    from app.services.interview_scheduler import resend_invite
    try:
        return await resend_invite(room_id)
    except Exception as exc:
        raise _http_error(exc)
