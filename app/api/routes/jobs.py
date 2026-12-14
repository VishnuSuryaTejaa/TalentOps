"""Hiring requests → job posts → applications.

* Hiring managers raise hiring requests ("hire for X"), which become recruiter tasks.
* Recruiters turn a request into a job post, publish it on the careers site (and any
  connected job boards), review applications, and email candidates.
* Candidates apply on the public careers site without an account; updates reach them by
  email, and they can write back on their private message page (app/api/routes/messages.py).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import auth
from app.auth import require_roles
from app.config import settings
from app.services import hiring_store as store
from app.services import interview_kits
from app.services import job_boards

logger = logging.getLogger("talentops.jobs")
router = APIRouter(tags=["jobs"])

PRIORITIES = ("low", "normal", "high", "urgent")
EMPLOYMENT_TYPES = ("Full-time", "Part-time", "Contract", "Internship", "Temporary")
WORKPLACES = ("On-site", "Hybrid", "Remote")
APP_STATUSES = ("new", "reviewing", "shortlisted", "interviewing", "offer", "hired", "rejected", "withdrawn")
def _log(event_type: str, payload: dict[str, Any], source: str = "hiring") -> None:
    try:
        from app.supabase_client import log_event
        log_event(run_id=payload.get("job_id") or payload.get("requisition_id") or "hiring", source=source,
                  event_type=event_type, payload=payload)
    except Exception as exc:
        logger.debug("log_event failed: %s", exc)


def _clean(text: Any, limit: int = 200) -> str:
    return str(text or "").strip()[:limit]


# ── hiring requests (manager → recruiter task) ───────────────────────────────

class RequisitionIn(BaseModel):
    title: str
    department: str = ""
    location: str = ""
    workplace: str = "On-site"
    employment_type: str = "Full-time"
    headcount: int = 1
    priority: str = "normal"
    target_date: str = ""
    notes: str = ""
    assigned_to: str = ""          # recruiter email; blank = any recruiter


def _req_view(req: dict[str, Any], jobs_by_id: dict[str, dict], apps_by_job: dict[str, list],
              kits_by_job: dict[str, dict] | None = None) -> dict[str, Any]:
    job = jobs_by_id.get(req.get("job_id") or "")
    out = dict(req)
    out["job"] = {"id": job["id"], "status": job["status"], "slug": job["slug"],
                  "kit": interview_kits.summary((kits_by_job or {}).get(job["id"]))} if job else None
    out["applications"] = len(apps_by_job.get(job["id"], [])) if job else 0
    out["hired"] = sum(1 for a in apps_by_job.get(job["id"], []) if a["status"] == "hired") if job else 0
    return out


def _indexes() -> tuple[dict[str, dict], dict[str, list]]:
    jobs = {j["id"]: j for j in store.all_items("jobs")}
    apps: dict[str, list] = defaultdict(list)
    for a in store.all_items("applications"):
        apps[a["job_id"]].append(a)
    return jobs, apps


@router.get("/api/staff/recruiters")
async def list_recruiters(user: dict = Depends(require_roles("hiring_manager", "recruiter"))) -> dict[str, Any]:
    users = [u for u in auth.list_users() if u.get("role") in ("recruiter", "admin") and u.get("active", True)]
    return {"recruiters": [{"email": u["email"], "name": u["name"], "role": u["role"]} for u in users]}


@router.post("/api/requisitions")
async def create_requisition(body: RequisitionIn, user: dict = Depends(require_roles("hiring_manager"))) -> dict[str, Any]:
    title = _clean(body.title, 120)
    if len(title) < 2:
        raise HTTPException(422, "Enter the role you want to hire for.")
    if body.priority not in PRIORITIES:
        raise HTTPException(422, f"Priority must be one of {', '.join(PRIORITIES)}.")
    assignee = None
    if body.assigned_to:
        match = [u for u in auth.list_users() if u["email"].lower() == body.assigned_to.strip().lower()]
        if not match or match[0].get("role") not in ("recruiter", "admin"):
            raise HTTPException(422, "Assign the request to a recruiter.")
        assignee = {"email": match[0]["email"], "name": match[0]["name"]}
    req = store.insert("requisitions", {
        "id": store.new_id("req"),
        "title": title,
        "department": _clean(body.department, 80),
        "location": _clean(body.location, 120),
        "workplace": body.workplace if body.workplace in WORKPLACES else "On-site",
        "employment_type": body.employment_type if body.employment_type in EMPLOYMENT_TYPES else "Full-time",
        "headcount": max(1, min(int(body.headcount or 1), 100)),
        "priority": body.priority,
        "target_date": _clean(body.target_date, 32),
        "notes": _clean(body.notes, 4000),
        "status": "open",           # open → in_progress (recruiter picked it up) → posted → filled | cancelled
        "requested_by": {"email": user["email"], "name": user["name"]},
        "assigned_to": assignee,
        "job_id": None,
        "created_at": store.now_iso(),
    })
    _log("hiring_request_created", {"requisition_id": req["id"], "title": title, "by": user["email"]}, "hiring_manager")
    return {"requisition": req}


@router.get("/api/requisitions")
async def list_requisitions(user: dict = Depends(require_roles("hiring_manager", "recruiter"))) -> dict[str, Any]:
    reqs = store.all_items("requisitions")
    if user["role"] == "hiring_manager":
        reqs = [r for r in reqs if r["requested_by"]["email"] == user["email"]]
    jobs, apps = _indexes()
    kits = interview_kits.all_by_job()
    items = [_req_view(r, jobs, apps, kits) for r in reqs]
    items.sort(key=lambda r: r["created_at"], reverse=True)
    return {"requisitions": items}


def _load_req(req_id: str) -> dict[str, Any]:
    req = store.get("requisitions", req_id)
    if not req:
        raise HTTPException(404, "Hiring request not found.")
    return req


@router.post("/api/requisitions/{req_id}/accept")
async def accept_requisition(req_id: str, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    req = _load_req(req_id)
    if req["status"] in ("cancelled", "filled"):
        raise HTTPException(422, f"This request is {req['status']}.")
    patch: dict[str, Any] = {"assigned_to": {"email": user["email"], "name": user["name"]}}
    if req["status"] == "open":
        patch["status"] = "in_progress"
    return {"requisition": store.update("requisitions", req_id, patch)}


class RequisitionStatusIn(BaseModel):
    status: str


@router.post("/api/requisitions/{req_id}/status")
async def set_requisition_status(req_id: str, body: RequisitionStatusIn,
                                 user: dict = Depends(require_roles("hiring_manager", "recruiter"))) -> dict[str, Any]:
    req = _load_req(req_id)
    if body.status not in ("cancelled", "filled", "open"):
        raise HTTPException(422, "Status must be cancelled, filled or open.")
    if user["role"] == "hiring_manager" and req["requested_by"]["email"] != user["email"]:
        raise HTTPException(403, "Only the manager who raised this request can change it.")
    updated = store.update("requisitions", req_id, {"status": body.status if body.status != "open" else
                                                   ("posted" if req.get("job_id") else "open")})
    _log("hiring_request_status", {"requisition_id": req_id, "status": body.status, "by": user["email"]})
    return {"requisition": updated}


# ── job posts (recruiter) ────────────────────────────────────────────────────

class JobIn(BaseModel):
    requisition_id: str | None = None
    title: str = ""
    department: str = ""
    location: str = ""
    workplace: str = "On-site"
    employment_type: str = "Full-time"
    salary_range: str = ""
    summary: str = ""
    description: str = ""
    requirements: str = ""


JOB_FIELDS = {"title": 120, "department": 80, "location": 120, "salary_range": 80, "summary": 800,
              "description": 12000, "requirements": 8000}


def _job_patch(body: dict[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    for key, limit in JOB_FIELDS.items():
        if key in body and body[key] is not None:
            patch[key] = _clean(body[key], limit)
    if body.get("workplace") in WORKPLACES:
        patch["workplace"] = body["workplace"]
    if body.get("employment_type") in EMPLOYMENT_TYPES:
        patch["employment_type"] = body["employment_type"]
    return patch


def _job_view(job: dict[str, Any], apps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out = dict(job)
    out["public_url"] = job_boards.job_url(job)
    if apps is not None:
        out["applications"] = len(apps)
        out["new_applications"] = sum(1 for a in apps if a["status"] == "new")
    return out


def _load_job(job_id: str) -> dict[str, Any]:
    job = store.get("jobs", job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    return job


@router.get("/api/jobs")
async def list_jobs(user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    _, apps = _indexes()
    kits = interview_kits.all_by_job()
    jobs = [{**_job_view(j, apps.get(j["id"], [])), "kit": interview_kits.summary(kits.get(j["id"]))}
            for j in store.all_items("jobs")]
    jobs.sort(key=lambda j: j.get("updated_at") or j["created_at"], reverse=True)
    return {"jobs": jobs}


@router.post("/api/jobs")
async def create_job(body: JobIn, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    data = body.model_dump()
    req = None
    if body.requisition_id:
        req = _load_req(body.requisition_id)
        if req.get("job_id"):
            raise HTTPException(409, "This hiring request already has a job post.")
        for key in ("title", "department", "location", "workplace", "employment_type"):
            if key not in body.model_fields_set or not data.get(key):
                data[key] = req.get(key, "") or data.get(key, "")
    patch = _job_patch(data)
    if len(patch.get("title", "")) < 2:
        raise HTTPException(422, "Enter a job title.")
    job = store.insert("jobs", {
        "id": store.new_id("job"),
        "slug": store.slugify(patch["title"]),
        "workplace": "On-site", "employment_type": "Full-time",
        **{k: "" for k in JOB_FIELDS}, **patch,
        "status": "draft",            # draft → published → closed
        "requisition_id": req["id"] if req else None,
        "hiring_manager": req["requested_by"] if req else None,
        "requisition_notes": req.get("notes", "") if req else "",
        "created_by": {"email": user["email"], "name": user["name"]},
        "created_at": store.now_iso(),
        "published_at": None,
        "syndication": {},
    })
    if req:
        store.update("requisitions", req["id"], {
            "job_id": job["id"], "status": "in_progress" if req["status"] == "open" else req["status"],
            "assigned_to": req.get("assigned_to") or {"email": user["email"], "name": user["name"]},
        })
    return {"job": _job_view(job, [])}


@router.get("/api/jobs/{job_id}")
async def get_job(job_id: str, user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    job = _load_job(job_id)
    apps = store.find("applications", lambda a: a["job_id"] == job_id)
    return {"job": {**_job_view(job, apps), "kit": interview_kits.summary(interview_kits.get(job_id))}}


@router.patch("/api/jobs/{job_id}")
async def update_job(job_id: str, body: dict[str, Any], user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    _load_job(job_id)
    patch = _job_patch(body)
    if "title" in patch and len(patch["title"]) < 2:
        raise HTTPException(422, "Enter a job title.")
    return {"job": _job_view(store.update("jobs", job_id, patch))}


class DraftJDIn(BaseModel):
    title: str
    notes: str = ""
    department: str = ""
    location: str = ""
    employment_type: str = ""
    workplace: str = ""


@router.post("/api/jobs/draft-description")
async def draft_description(body: DraftJDIn, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    from app.agents.hiring_assistant import draft_job_description
    try:
        return await draft_job_description(body.title, body.notes, body.department, body.location,
                                           body.employment_type, body.workplace)
    except Exception as exc:
        logger.warning("JD draft failed: %s", exc)
        raise HTTPException(502, "The writing assistant is unavailable right now. Try again or write it yourself.")


@router.post("/api/jobs/{job_id}/publish")
async def publish_job(job_id: str, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    job = _load_job(job_id)
    missing = [label for key, label in (("title", "title"), ("description", "description")) if len(job.get(key, "")) < 2]
    if missing:
        raise HTTPException(422, f"Add a {' and '.join(missing)} before publishing.")
    if job["status"] == "published":
        raise HTTPException(409, "This job is already published.")
    job = store.update("jobs", job_id, {"status": "published", "published_at": store.now_iso(), "closed_at": None})
    if job.get("requisition_id"):
        store.update("requisitions", job["requisition_id"], lambda r: r.update(
            status="posted" if r["status"] in ("open", "in_progress") else r["status"]))
    results = await job_boards.post_job(job)
    _log("job_published", {"job_id": job_id, "title": job["title"], "by": user["email"],
                           "boards": {k: v["status"] for k, v in results.items()}})
    return {"job": _job_view(_load_job(job_id)), "syndication": results}


@router.post("/api/jobs/{job_id}/close")
async def close_job(job_id: str, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    job = _load_job(job_id)
    if job["status"] != "published":
        raise HTTPException(422, "Only published jobs can be closed.")
    job = store.update("jobs", job_id, {"status": "closed", "closed_at": store.now_iso()})
    posted = [p for p, s in (job.get("syndication") or {}).items() if s.get("status") == "posted"]
    if posted:
        await job_boards.post_job(job, providers=posted, event="job.closed")
    _log("job_closed", {"job_id": job_id, "by": user["email"]})
    return {"job": _job_view(_load_job(job_id))}


class SyndicateIn(BaseModel):
    providers: list[str] | None = None


@router.post("/api/jobs/{job_id}/syndicate")
async def syndicate_job(job_id: str, body: SyndicateIn, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    job = _load_job(job_id)
    if job["status"] != "published":
        raise HTTPException(422, "Publish the job first.")
    results = await job_boards.post_job(job, providers=body.providers)
    return {"job": _job_view(_load_job(job_id)), "syndication": results}


# ── job-board connections ────────────────────────────────────────────────────

@router.get("/api/integrations")
async def list_integrations(user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    return {"integrations": list(job_boards.public_integrations().values()),
            "careers_url": f"{job_boards.public_site_url()}/careers"}


@router.put("/api/integrations/{provider}")
async def connect_integration(provider: str, body: dict[str, Any],
                              user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    try:
        integ = job_boards.connect(provider, body or {}, user)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    _log("job_board_connected", {"provider": provider, "by": user["email"]})
    return {"integration": integ}


class AutoPostIn(BaseModel):
    auto_post: bool


@router.patch("/api/integrations/{provider}")
async def toggle_integration(provider: str, body: AutoPostIn, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    try:
        job_boards.set_auto_post(provider, body.auto_post)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    return {"integration": job_boards.public_integrations()[provider]}


@router.delete("/api/integrations/{provider}")
async def disconnect_integration(provider: str, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    job_boards.disconnect(provider)
    _log("job_board_disconnected", {"provider": provider, "by": user["email"]})
    return {"status": "disconnected"}


@router.post("/api/integrations/{provider}/test")
async def test_integration(provider: str, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    try:
        return await job_boards.test_connection(provider)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"Test failed: {exc}")


# ── applications (recruiter) ─────────────────────────────────────────────────

def _app_view(app: dict[str, Any], jobs: dict[str, dict] | None = None) -> dict[str, Any]:
    out = dict(app)
    job = (jobs or {}).get(app["job_id"]) if jobs is not None else store.get("jobs", app["job_id"])
    out["job"] = {"id": job["id"], "title": job["title"], "slug": job["slug"], "status": job["status"]} if job else None
    return out


@router.get("/api/applications")
async def list_applications(job_id: str | None = None,
                            user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    jobs = {j["id"]: j for j in store.all_items("jobs")}
    apps = store.all_items("applications")
    if job_id:
        apps = [a for a in apps if a["job_id"] == job_id]
    apps.sort(key=lambda a: a["created_at"], reverse=True)
    return {"applications": [_app_view(a, jobs) for a in apps]}


def _load_app(app_id: str) -> dict[str, Any]:
    app = store.get("applications", app_id)
    if not app:
        raise HTTPException(404, "Application not found.")
    return app


@router.get("/api/applications/{app_id}")
async def get_application(app_id: str, user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    from app.services.database import db
    app = _load_app(app_id)
    rows = await db.query("candidates", id=app["candidate_id"])
    cand = rows[0] if rows else {}
    view = _app_view(app)
    view["candidate"] = {
        "id": app["candidate_id"], "skills": cand.get("skills") or [], "summary": cand.get("summary") or "",
        "experience": cand.get("experience") or [], "education": cand.get("education") or [],
        "resume_text": (cand.get("raw_text") or "")[:20000],
    }
    # The candidate's messages: recruiters answer them; hiring managers don't see them (adjustment requests).
    if user["role"] in ("recruiter", "admin"):
        from app.services import threads
        view["thread"] = threads.application_summary(app_id)
    return {"application": view}


class AppStatusIn(BaseModel):
    status: str
    notify: bool = False


def _status_email(status: str, name: str, job_title: str) -> tuple[str, str] | None:
    first = (name or "there").split()[0]
    sign = f"\n\nBest regards,\nThe {settings.COMPANY_NAME} Hiring Team\n"
    if status == "rejected":
        return (f"Your application for {job_title}",
                f"Hi {first},\n\nThank you for applying for the {job_title} role and for the time you put into "
                f"your application. After careful review, we've decided not to move forward at this stage. "
                f"We'd be glad to see you apply for future roles that match your experience.{sign}")
    if status == "shortlisted":
        return (f"Update on your {job_title} application",
                f"Hi {first},\n\nGood news: your application for the {job_title} role has been shortlisted. "
                f"We'll email you shortly with next steps, including an interview invitation.{sign}")
    return None


@router.patch("/api/applications/{app_id}")
async def update_application(app_id: str, body: AppStatusIn,
                             user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    from app.services.email_handler import send_email
    app = _load_app(app_id)
    if body.status not in APP_STATUSES:
        raise HTTPException(422, f"Status must be one of {', '.join(APP_STATUSES)}.")
    email_record: dict[str, Any] = {"status": "skipped"}
    job = store.get("jobs", app["job_id"]) or {"title": "the"}
    if body.notify:
        template = _status_email(body.status, app["name"], job["title"])
        if template:
            email_record = await send_email(app["email"], *template)

    def apply(item: dict[str, Any]) -> None:
        item["status"] = body.status
        item.setdefault("history", []).append({"status": body.status, "by": user["email"], "at": store.now_iso()})
        if email_record.get("status") != "skipped":
            item.setdefault("communications", []).append({
                "subject": _status_email(body.status, app["name"], job["title"])[0], "status": email_record["status"],
                "by": user["email"], "at": store.now_iso(), "kind": "status_update"})
    updated = store.update("applications", app_id, apply)
    _log("application_status", {"application_id": app_id, "job_id": app["job_id"], "status": body.status, "by": user["email"]})
    return {"application": _app_view(updated), "email": email_record}


async def _screen(app_id: str) -> None:
    from app.agents.hiring_assistant import screen_application
    from app.services.database import db
    app = store.get("applications", app_id)
    if not app:
        return
    job = store.get("jobs", app["job_id"]) or {}
    store.update("applications", app_id, {"screening": {"status": "running"}})
    try:
        rows = await db.query("candidates", id=app["candidate_id"])
        resume_text = (rows[0].get("raw_text") if rows else "") or ""
        result = await screen_application(job, resume_text, app.get("name") or "")
        store.update("applications", app_id, {"screening": {"status": "done", **result, "at": store.now_iso()}})
    except Exception as exc:
        logger.warning("Screening %s failed: %s", app_id, exc)
        store.update("applications", app_id, {"screening": {"status": "failed", "error": str(exc)[:200]}})


@router.post("/api/applications/{app_id}/screen")
async def rescreen_application(app_id: str, user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    _load_app(app_id)
    await _screen(app_id)
    return {"application": _app_view(_load_app(app_id))}


def withdraw_application(app_id: str) -> bool:
    """The candidate withdraws (from their private message page). True when an interview is still booked."""
    app = _load_app(app_id)
    if app["status"] == "withdrawn":
        raise HTTPException(409, "You've already withdrawn this application.")
    if app["status"] in ("hired", "rejected"):
        raise HTTPException(409, "This application is already closed.")

    def apply(item: dict[str, Any]) -> None:
        item["status"] = "withdrawn"
        item.setdefault("history", []).append({"status": "withdrawn", "by": "candidate", "at": store.now_iso()})
    store.update("applications", app_id, apply)
    _log("application_withdrawn", {"application_id": app_id, "job_id": app["job_id"]}, "careers_site")
    return any((i.get("slot_iso") or "") > store.now_iso() for i in app.get("interviews") or [])


def link_interview(app_id: str, room_id: str, slot_iso: str) -> None:
    """Called after HR schedules an interview for an application."""
    def apply(item: dict[str, Any]) -> None:
        item["status"] = "interviewing"
        item.setdefault("interviews", []).append({"room_id": room_id, "slot_iso": slot_iso, "at": store.now_iso()})
        item.setdefault("history", []).append({"status": "interviewing", "by": "scheduler", "at": store.now_iso()})
    store.update("applications", app_id, apply)


def apply_decision(app_id: str, decision: str, by: str) -> None:
    """Mirror a hiring manager's interview decision onto the application."""
    status = {"hire": "hired", "reject": "rejected"}.get(decision)
    if not status or not store.get("applications", app_id):
        return

    def apply(item: dict[str, Any]) -> None:
        item["status"] = status
        item.setdefault("history", []).append({"status": status, "by": by, "at": store.now_iso()})
    store.update("applications", app_id, apply)


# ── custom candidate emails (recruiter tells the agent what to send) ────────

class EmailDraftIn(BaseModel):
    instructions: str = Field(..., min_length=3, max_length=4000)
    application_id: str | None = None


class EmailSendIn(BaseModel):
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=20000)
    application_id: str | None = None


async def _candidate_context(candidate_id: str, application_id: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    from app.services.database import db
    rows = await db.query("candidates", id=candidate_id)
    if not rows:
        raise HTTPException(404, "Candidate not found.")
    cand = rows[0]
    context: dict[str, Any] = {}
    if application_id:
        app = _load_app(application_id)
        job = store.get("jobs", app["job_id"]) or {}
        context = {"applied_for": job.get("title"), "application_status": app["status"],
                   "applied_on": app["created_at"][:10], "location": job.get("location")}
    return cand, context


@router.post("/api/candidates/{candidate_id}/email/draft")
async def draft_email(candidate_id: str, body: EmailDraftIn,
                      user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    from app.agents.hiring_assistant import draft_candidate_email
    cand, context = await _candidate_context(candidate_id, body.application_id)
    if not cand.get("email"):
        raise HTTPException(422, "This candidate has no email address on file.")
    try:
        draft = await draft_candidate_email(body.instructions, cand, context, user["name"])
    except Exception as exc:
        logger.warning("Email draft failed: %s", exc)
        raise HTTPException(502, "The email assistant is unavailable right now. Write the email yourself or try again.")
    return {"to": cand["email"], **draft}


@router.post("/api/candidates/{candidate_id}/email/send")
async def send_candidate_email(candidate_id: str, body: EmailSendIn,
                               user: dict = Depends(require_roles("recruiter"))) -> dict[str, Any]:
    from app.services.email_handler import send_email
    cand, _ = await _candidate_context(candidate_id, body.application_id)
    to = (cand.get("email") or "").strip()
    if "@" not in to:
        raise HTTPException(422, "This candidate has no email address on file.")
    record = await send_email(to, body.subject.strip(), body.body.strip())
    if body.application_id:
        store.update("applications", body.application_id, lambda a: a.setdefault("communications", []).append({
            "subject": body.subject.strip(), "status": record.get("status"), "by": user["email"],
            "at": store.now_iso(), "kind": "custom"}))
    _log("candidate_emailed", {"candidate_id": candidate_id, "status": record.get("status"), "by": user["email"]})
    return {"email": {"to": to, "status": record.get("status"), "error": record.get("error", "")}}


# ── hiring summary for dashboards ────────────────────────────────────────────

@router.get("/api/hiring/summary")
async def hiring_summary(user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    reqs = store.all_items("requisitions")
    jobs = store.all_items("jobs")
    apps = store.all_items("applications")
    if user["role"] == "hiring_manager":
        reqs = [r for r in reqs if r["requested_by"]["email"] == user["email"]]
    jobs_by_id = {j["id"]: j for j in jobs}
    return {
        "open_requests": [r for r in reqs if r["status"] == "open"],
        "requests_in_progress": sum(1 for r in reqs if r["status"] in ("in_progress", "posted")),
        "published_jobs": sum(1 for j in jobs if j["status"] == "published"),
        "new_applications": sum(1 for a in apps if a["status"] == "new"),
        "total_applications": len(apps),
        "recent_applications": [_app_view(a, jobs_by_id) for a in sorted(apps, key=lambda a: a["created_at"], reverse=True)[:6]],
    }


# ── public careers site (no login) ───────────────────────────────────────────

PUBLIC_JOB_FIELDS = ("id", "slug", "title", "department", "location", "workplace", "employment_type",
                     "salary_range", "summary", "description", "requirements", "published_at")


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    return {k: job.get(k, "") for k in PUBLIC_JOB_FIELDS}


@router.get("/api/public/site")
async def public_site() -> dict[str, Any]:
    return {"company_name": settings.COMPANY_NAME}


@router.get("/api/public/jobs")
async def public_jobs() -> dict[str, Any]:
    jobs = [j for j in store.all_items("jobs") if j["status"] == "published"]
    jobs.sort(key=lambda j: j.get("published_at") or "", reverse=True)
    return {"company_name": settings.COMPANY_NAME, "jobs": [_public_job(j) for j in jobs]}


def _published_job(slug: str) -> dict[str, Any]:
    jobs = store.find("jobs", lambda j: j["slug"] == slug or j["id"] == slug)
    if not jobs or jobs[0]["status"] != "published":
        raise HTTPException(404, "This job is no longer accepting applications.")
    return jobs[0]


@router.get("/api/public/jobs/{slug}")
async def public_job(slug: str) -> dict[str, Any]:
    from app.services.fairness import SELF_ID_QUESTIONS
    return {"company_name": settings.COMPANY_NAME, "job": _public_job(_published_job(slug)),
            "self_id_questions": SELF_ID_QUESTIONS}


class ResumeIn(BaseModel):
    file_name: str
    content: str


class ApplyIn(BaseModel):
    name: str
    email: str
    phone: str = ""
    location: str = ""
    linkedin_url: str = ""
    portfolio_url: str = ""
    cover_letter: str = ""
    resume: ResumeIn
    consent: bool = False
    source: str = ""
    website: str = ""              # honeypot: real people never fill this hidden field
    self_id: dict[str, Any] = Field(default_factory=dict)   # voluntary {"gender", "age_band"}: stored apart, see services/fairness.py


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_apply_hits: dict[str, deque] = defaultdict(deque)
APPLY_LIMIT_PER_HOUR = 10


def _rate_limit(ip: str) -> None:
    now = time.monotonic()
    hits = _apply_hits[ip]
    while hits and now - hits[0] > 3600:
        hits.popleft()
    if len(hits) >= APPLY_LIMIT_PER_HOUR:
        raise HTTPException(429, "Too many applications from this connection. Please try again later.")
    hits.append(now)


def _url_or_blank(value: str) -> str:
    value = _clean(value, 300)
    if value and not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    return value


def _confirmation_email(name: str, job_title: str, link: str) -> tuple[str, str]:
    first = (name or "there").split()[0]
    return (f"We received your application: {job_title}",
            f"Hi {first},\n\nThanks for applying for the {job_title} role at {settings.COMPANY_NAME}. "
            f"We've received your application and resume.\n\nOur team reviews every application. If your "
            f"experience is a good match, we'll email you to arrange an interview. All updates about your "
            f"application will come to this email address.\n\nIf you have a question, need an adjustment "
            f"or want to withdraw, you can message us here:\n{link}\n\n"
            f"Best regards,\nThe {settings.COMPANY_NAME} Hiring Team\n")


@router.post("/api/public/jobs/{slug}/apply")
async def apply_to_job(slug: str, body: ApplyIn, request: Request) -> dict[str, Any]:
    from app.services.email_handler import send_email
    from app.services.parser import ResumeParseError
    from app.services.resume_ingest import MAX_RESUME_BYTES, decode_upload, ingest_resume

    job = _published_job(slug)
    if body.website:  # bot: pretend success, store nothing
        return {"status": "received"}
    _rate_limit(request.client.host if request.client else "unknown")

    name = _clean(body.name, 120)
    email = _clean(body.email, 200).lower()
    if len(name) < 2:
        raise HTTPException(422, "Enter your full name.")
    if not _EMAIL_RE.match(email):
        raise HTTPException(422, "Enter a valid email address.")
    if not body.consent:
        raise HTTPException(422, "Please agree to the privacy notice so we can process your application.")
    ext = (body.resume.file_name.rsplit(".", 1)[-1] if "." in body.resume.file_name else "").lower()
    if ext not in ("pdf", "docx", "txt"):
        raise HTTPException(422, "Upload your resume as a PDF, Word (.docx) or text file.")
    if store.find("applications", lambda a: a["job_id"] == job["id"] and a["email"] == email and a["status"] != "withdrawn"):
        raise HTTPException(409, "You've already applied for this job with this email address. We'll be in touch by email.")

    raw = decode_upload(body.resume.content)
    if len(raw) > MAX_RESUME_BYTES:
        raise HTTPException(413, "Your resume is larger than 3 MB. Please upload a smaller file.")
    try:
        cand = await ingest_resume(raw, body.resume.file_name, {"name": name, "email": email, "phone": _clean(body.phone, 40)})
    except ResumeParseError:
        raise HTTPException(422, "We couldn't read that file. Please upload a PDF or Word document with selectable text.")
    except RuntimeError:
        raise HTTPException(503, "We couldn't save your application right now. Please try again in a few minutes.")

    source = re.sub(r"[^a-z0-9_-]", "", (body.source or "direct").lower())[:30] or "direct"
    app = store.insert("applications", {
        "id": store.new_id("app"),
        "job_id": job["id"],
        "candidate_id": cand["candidate_id"],
        "name": name,
        "email": email,
        "phone": _clean(body.phone, 40),
        "location": _clean(body.location, 120),
        "linkedin_url": _url_or_blank(body.linkedin_url),
        "portfolio_url": _url_or_blank(body.portfolio_url),
        "cover_letter": _clean(body.cover_letter, 5000),
        "resume_file_name": _clean(body.resume.file_name, 200),
        "skills": cand["skills"][:12],
        "source": source,
        "status": "new",
        "screening": {"status": "pending"},
        "history": [{"status": "new", "by": "candidate", "at": store.now_iso()}],
        "communications": [],
        "created_at": store.now_iso(),
    })
    # Voluntary self-identification never goes into the application above, the screening below, an email
    # or a log: it is stored apart and only ever read as group counts (app/services/fairness.py).
    try:
        from app.services import fairness
        fairness.save_self_id(app["id"], body.self_id)
    except Exception as exc:
        logger.warning("Could not store the self-identification of %s (%s)", app["id"], type(exc).__name__)

    from app.services import threads
    thread_id = threads.application_thread_id(app["id"])
    confirmation = _confirmation_email(name, job["title"], threads.absolute_link(thread_id))
    record = await send_email(email, *confirmation)
    store.update("applications", app["id"], lambda a: a["communications"].append({
        "subject": confirmation[0], "status": record.get("status"),
        "by": "system", "at": store.now_iso(), "kind": "confirmation"}))
    # Screen now rather than in the background: a serverless instance may be paused as soon as the
    # response is sent. Capped so the candidate never waits long; the recruiter can re-run it.
    try:
        await asyncio.wait_for(_screen(app["id"]), timeout=25)
    except Exception as exc:
        logger.warning("Screening for %s did not finish in time: %s", app["id"], exc)
        store.update("applications", app["id"], {"screening": {"status": "failed", "error": "Timed out — re-run from the application page."}})
    _log("application_received", {"application_id": app["id"], "job_id": job["id"], "source": source}, "careers_site")
    # The private message page: questions, adjustments and withdrawing, with or without email.
    return {"status": "received", "job_title": job["title"], "messages_path": threads.link_for(thread_id),
            "email_status": record.get("status")}
