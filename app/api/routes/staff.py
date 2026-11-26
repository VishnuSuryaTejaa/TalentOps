"""Staff API: sign-in, hiring decisions, role dashboards, and admin tools."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app import auth
from app.auth import current_user, require_roles

logger = logging.getLogger("talentops.staff")
router = APIRouter(tags=["staff"])


# ── auth ─────────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/api/auth/login")
async def login(req: LoginRequest) -> dict[str, Any]:
    user = auth.authenticate(req.email, req.password)
    if user is None:
        raise HTTPException(status_code=401, detail="Incorrect email or password.")
    return {"token": auth.issue_token(user), "user": auth.public_user(user)}


@router.get("/api/auth/me")
async def me(user: dict = Depends(current_user)) -> dict[str, Any]:
    return {"user": user}


# ── hiring decisions (hiring manager) ────────────────────────────────────────

DECISIONS = {
    "advance": "Advance to next round",
    "hire": "Hire",
    "hold": "On hold",
    "reject": "Reject",
}


class DecisionRequest(BaseModel):
    decision: str
    notes: str = ""
    notify_candidate: bool = False


def _decision_email(decision: str, name: str, role: str) -> tuple[str, str] | None:
    first = (name or "there").split()[0]
    if decision == "advance":
        return (f"Next steps for the {role} role",
                f"Hi {first},\n\nThank you for interviewing for the {role} position. We'd like to move you "
                f"forward to the next round. A member of our team will contact you shortly to arrange it.\n\n"
                f"Best regards,\nThe TalentOps Hiring Team\n")
    if decision == "hire":
        return (f"Good news about the {role} role",
                f"Hi {first},\n\nThank you for interviewing for the {role} position. We're delighted to let you "
                f"know we'd like to make you an offer. Our team will be in touch with the details.\n\n"
                f"Best regards,\nThe TalentOps Hiring Team\n")
    if decision == "reject":
        return (f"Update on your {role} application",
                f"Hi {first},\n\nThank you for taking the time to interview for the {role} position. After careful "
                f"review, we've decided not to move forward at this time. We appreciate your interest and wish "
                f"you the best in your search.\n\nBest regards,\nThe TalentOps Hiring Team\n")
    return None  # "hold" never emails the candidate


@router.post("/api/interviews/{room_id}/decision")
async def record_decision(room_id: str, req: DecisionRequest,
                          user: dict = Depends(require_roles("hiring_manager"))) -> dict[str, Any]:
    from app.rooms.room_manager import room_manager
    from app.services.database import db
    from app.services.email_handler import send_email
    from app.supabase_client import log_event

    if req.decision not in DECISIONS:
        raise HTTPException(status_code=422, detail=f"Decision must be one of: {', '.join(DECISIONS)}")
    rows = await db.query("interview_rooms", room_id=room_id)
    if not rows:
        raise HTTPException(status_code=404, detail="Interview not found.")
    row = rows[0]
    if row.get("status") != "COMPLETED" or (row.get("metadata") or {}).get("cancelled"):
        raise HTTPException(status_code=422, detail="Decisions can only be recorded for completed interviews.")

    meta = row.get("metadata") or {}
    email_record: dict[str, Any] = {"status": "skipped"}
    if req.notify_candidate and meta.get("candidate_email"):
        template = _decision_email(req.decision, meta.get("candidate_name") or "", meta.get("role_title") or "the")
        if template:
            email_record = await send_email(meta["candidate_email"], *template)

    decision = {
        "decision": req.decision,
        "label": DECISIONS[req.decision],
        "notes": req.notes.strip()[:2000],
        "decided_by": user["email"],
        "decided_by_name": user["name"],
        "decided_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "candidate_notified": email_record.get("status"),
    }
    await room_manager.update_metadata(room_id, {"decision": decision})
    if meta.get("application_id"):
        from app.api.routes.jobs import apply_decision
        apply_decision(meta["application_id"], req.decision, user["email"])
    log_event(run_id=meta.get("run_id") or room_id, source="hiring_manager", event_type="hiring_decision",
              payload={"room_id": room_id, "decision": req.decision, "by": user["email"]})
    return {"status": "recorded", "decision": decision, "email": email_record}


# ── dashboard summary (all staff) ────────────────────────────────────────────

@router.get("/api/dashboard/summary")
async def dashboard_summary(user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    from app.services.database import db
    from app.services.interview_scheduler import list_scheduled_interviews

    import asyncio
    interviews, candidates = await asyncio.gather(list_scheduled_interviews(), db.select("candidates", "id"))
    now = dt.datetime.now(dt.timezone.utc)
    today = now.date()

    def slot(i: dict[str, Any]) -> dt.datetime | None:
        try:
            return dt.datetime.fromisoformat(i["slot_iso"]) if i.get("slot_iso") else None
        except Exception:
            return None

    by_status: dict[str, int] = {}
    for i in interviews:
        by_status[i["status"]] = by_status.get(i["status"], 0) + 1

    upcoming = sorted(
        [i for i in interviews if i["status"] in ("SCHEDULED", "WAITING", "ACTIVE") and slot(i) and slot(i) >= now - dt.timedelta(hours=2)],
        key=lambda i: i["slot_iso"],
    )
    today_list = [i for i in upcoming if slot(i) and slot(i).astimezone().date() == today]
    completed = [i for i in interviews if i["status"] == "COMPLETED"]
    awaiting_decision = [i for i in completed if not i.get("decision") and (i.get("questions_answered") or 0) > 0]
    decided = [i for i in completed if i.get("decision")]
    decisions: dict[str, int] = {}
    for i in decided:
        k = i["decision"]["decision"]
        decisions[k] = decisions.get(k, 0) + 1
    scheduled_candidate_ids = {i["candidate_id"] for i in interviews if i["status"] != "CANCELLED"}

    return {
        "counts": {
            "candidates": len(candidates),
            "unscheduled_candidates": len([c for c in candidates if c.get("id") not in scheduled_candidate_ids]),
            "upcoming": len(upcoming),
            "today": len(today_list),
            "live": by_status.get("ACTIVE", 0),
            "completed": len(completed),
            "awaiting_decision": len(awaiting_decision),
            "missed": by_status.get("MISSED", 0),
            "cancelled": by_status.get("CANCELLED", 0),
            "invites_not_delivered": len([i for i in upcoming if i.get("invite_status") in ("not_configured", "delivery_error")]),
        },
        "by_status": by_status,
        "decisions": decisions,
        "today": today_list[:10],
        "upcoming": upcoming[:10],
        "awaiting_decision": sorted(awaiting_decision, key=lambda i: i.get("ended_at") or "", reverse=True)[:20],
        "recent_decisions": sorted(decided, key=lambda i: i["decision"]["decided_at"], reverse=True)[:10],
    }


# ── admin ────────────────────────────────────────────────────────────────────

@router.get("/api/admin/status", dependencies=[Depends(require_roles())])
async def admin_status() -> dict[str, Any]:
    from app.config import settings
    from app.services.database import db
    from app.services.email_handler import smtp_configured
    from app.services.speech_engine import resolve_stt_provider

    db_ok, db_error = False, ""
    try:
        client = db._sb()
        if client is not None:
            client.table("candidates").select("id").limit(1).execute()
            db_ok = True
        else:
            db_error = "Supabase is not configured — using in-memory storage (data is lost on restart)."
    except Exception as exc:
        db_error = str(exc)[:200]

    stt = resolve_stt_provider()
    from app.services import doc_store
    store_backend = doc_store.backend_name()
    store_detail = {
        "supabase": f"Supabase table app_documents (namespace '{settings.data_namespace}')",
        "file": "Local file data/documents.json (development only — run the app_documents migration for production)",
        "unavailable": "app_documents table missing or unreadable — run the migration and set SUPABASE_SERVICE_ROLE_KEY",
    }[store_backend]
    tts_detail = ("Browser voice (the candidate's browser speaks the questions)" if settings.TTS_PROVIDER == "browser"
                  else f"{settings.TTS_PROVIDER} (falls back to the browser voice)")
    return {
        "checks": [
            {"id": "database", "label": "Database (Supabase)", "ok": db_ok, "detail": db_error or "Connected"},
            {"id": "store", "label": "Accounts & jobs storage", "ok": store_backend == "supabase" or (store_backend == "file" and not settings.IS_PRODUCTION),
             "detail": store_detail},
            {"id": "db_key", "label": "Database key", "ok": bool(settings.SUPABASE_SERVICE_ROLE_KEY) or not settings.IS_PRODUCTION,
             "detail": "Server-only service-role key" if settings.SUPABASE_SERVICE_ROLE_KEY else "Public anon key (set SUPABASE_SERVICE_ROLE_KEY for production)"},
            {"id": "auth_secret", "label": "Sign-in token secret", "ok": bool(settings.AUTH_SECRET) or not settings.IS_PRODUCTION,
             "detail": "AUTH_SECRET set" if settings.AUTH_SECRET else "Local random secret (set AUTH_SECRET for production)"},
            {"id": "llm", "label": "AI model keys (Groq)", "ok": bool(settings.groq_api_keys),
             "detail": f"{len(settings.groq_api_keys)} key(s) configured" if settings.groq_api_keys else "No GROQ_API_KEY set"},
            {"id": "stt", "label": "Speech-to-text", "ok": stt != "browser",
             "detail": {"deepgram": "Deepgram", "whisper": "Groq Whisper", "browser": "Browser only (less accurate)"}[stt]},
            {"id": "tts", "label": "Text-to-speech", "ok": True, "detail": tts_detail},
            {"id": "email", "label": "Email delivery (SMTP)", "ok": smtp_configured(),
             "detail": f"{settings.SMTP_SERVER}:{settings.SMTP_PORT}" if smtp_configured() else "SMTP_SERVER not set — invites are not delivered"},
            {"id": "links", "label": "Interview link base URL", "ok": not settings.ROOM_BASE_URL.startswith("http://localhost") or not settings.IS_PRODUCTION,
             "detail": settings.ROOM_BASE_URL},
        ],
        "environment": "production" if settings.IS_PRODUCTION else "development",
        "offline_mode": settings.is_offline_mode,
    }


@router.get("/api/admin/users", dependencies=[Depends(require_roles())])
async def admin_users() -> dict[str, Any]:
    return {"users": auth.list_users(), "roles": [{"id": r, "label": auth.ROLE_LABELS[r]} for r in auth.ROLES]}


class CreateUserRequest(BaseModel):
    email: str
    name: str = ""
    role: str
    password: str


class UpdateUserRequest(BaseModel):
    role: str | None = None
    active: bool | None = None
    password: str | None = None


@router.post("/api/admin/users", dependencies=[Depends(require_roles())])
async def admin_create_user(req: CreateUserRequest) -> dict[str, Any]:
    try:
        return {"user": auth.create_user(req.email, req.name, req.role, req.password)}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.patch("/api/admin/users/{email}")
async def admin_update_user(email: str, req: UpdateUserRequest, user: dict = Depends(require_roles())) -> dict[str, Any]:
    try:
        return {"user": auth.update_user(email, role=req.role, active=req.active, password=req.password,
                                         acting_email=user["email"])}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


async def _recent(table: str, order_col: str, limit: int) -> list[dict[str, Any]]:
    """Newest rows first, sorted and limited in the database when Supabase is available."""
    import asyncio
    from app.services.database import db
    limit = max(1, min(limit, 200))
    client = db._sb()
    if client is not None:
        try:
            res = await asyncio.to_thread(
                lambda: client.table(table).select("*").order(order_col, desc=True).limit(limit).execute())
            return res.data or []
        except Exception as exc:
            logger.warning("Recent %s query failed: %s", table, exc)
    rows = await db.query(table)
    rows.sort(key=lambda r: str(r.get(order_col) or ""), reverse=True)
    return rows[:limit]


@router.get("/api/admin/emails", dependencies=[Depends(require_roles())])
async def admin_emails(limit: int = 50) -> dict[str, Any]:
    rows = await _recent("comms", "created_at", limit)
    return {"emails": [
        {"id": r.get("id"), "to": r.get("to"), "subject": r.get("subject"), "status": r.get("status"),
         "created_at": r.get("created_at")}
        for r in rows[: max(1, min(limit, 200))]
    ]}


@router.get("/api/admin/activity", dependencies=[Depends(require_roles())])
async def admin_activity(limit: int = 50) -> dict[str, Any]:
    rows = await _recent("events", "ts", limit)
    return {"events": [
        {"source": r.get("source"), "event_type": r.get("event_type"),
         "created_at": r.get("ts") or r.get("created_at"), "run_id": r.get("run_id")}
        for r in rows[: max(1, min(limit, 200))]
    ]}
