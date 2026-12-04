"""Interview kit API: draft, edit and approve the structured interview for a job.

  GET  /api/jobs/{job_id}/kit           the kit (or null) + who may approve it
  POST /api/jobs/{job_id}/kit/draft     {"source": "ai" | "general"} → a new draft
  PUT  /api/jobs/{job_id}/kit           edited content → saved as a draft (new version if it was approved)
  POST /api/jobs/{job_id}/kit/approve   {"content_hash"} → approved and frozen for new interviews
"""
from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.routes.jobs import _load_job, _log
from app.auth import require_roles
from app.services import interview_kits as kits

logger = logging.getLogger("talentops.kits")
router = APIRouter(tags=["interview-kits"])
EDITORS = ("recruiter", "hiring_manager")


def _view(kit: dict[str, Any] | None, job: dict[str, Any], user: dict[str, Any],
          warnings: list[str] | None = None) -> dict[str, Any]:
    manager = job.get("hiring_manager") or {}
    out: dict[str, Any] = {
        "kit": None,
        "can_approve": kits.can_approve(user, job),
        "approver": {"name": manager.get("name"), "email": manager.get("email")} if manager.get("email") else None,
        "warnings": warnings or [],
    }
    if kit:
        view = {k: v for k, v in kit.items() if k != "approved_snapshot"}
        view["approved_version"] = (kit.get("approved_snapshot") or {}).get("version")
        out["kit"] = view
        if warnings is None:
            try:
                out["warnings"] = kits.normalize(kit)[1]
            except kits.KitError as exc:
                out["warnings"] = [str(exc)]
    return out


@router.get("/api/jobs/{job_id}/kit")
async def get_kit(job_id: str, user: dict = Depends(require_roles(*EDITORS))) -> dict[str, Any]:
    job = _load_job(job_id)
    return _view(kits.get(job_id), job, user)


class DraftIn(BaseModel):
    source: Literal["ai", "general"] = "ai"


@router.post("/api/jobs/{job_id}/kit/draft")
async def draft_kit(job_id: str, body: DraftIn, user: dict = Depends(require_roles(*EDITORS))) -> dict[str, Any]:
    job = _load_job(job_id)
    if body.source == "ai":
        if len((job.get("description") or "") + (job.get("requirements") or "")) < 40:
            raise HTTPException(422, "Write the job description and requirements first. The AI drafts the kit from them.")
        from app.agents.kit_designer import draft_content
        try:
            content, _ = await draft_content(job)
        except Exception as exc:
            logger.warning("Kit draft failed for %s: %s", job_id, exc)
            raise HTTPException(502, "The AI couldn't draft a kit right now. Try again, or start from the general kit.")
    else:
        content = kits.general_content(job.get("title", ""))
    try:
        kit, warnings = kits.save_draft(job_id, content, user, origin=body.source)
    except kits.KitError as exc:
        raise HTTPException(422, str(exc))
    _log("interview_kit_drafted", {"job_id": job_id, "source": body.source, "version": kit["version"], "by": user["email"]})
    return _view(kit, job, user, warnings)


class KitIn(BaseModel):
    competencies: list[dict[str, Any]] = Field(default_factory=list)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    settings: dict[str, Any] = Field(default_factory=dict)


@router.put("/api/jobs/{job_id}/kit")
async def save_kit(job_id: str, body: KitIn, user: dict = Depends(require_roles(*EDITORS))) -> dict[str, Any]:
    job = _load_job(job_id)
    try:
        kit, warnings = kits.save_draft(job_id, body.model_dump(), user)
    except kits.KitError as exc:
        raise HTTPException(422, str(exc))
    _log("interview_kit_saved", {"job_id": job_id, "version": kit["version"], "status": kit["status"], "by": user["email"]})
    return _view(kit, job, user, warnings)


class ApproveIn(BaseModel):
    content_hash: str | None = None


@router.post("/api/jobs/{job_id}/kit/approve")
async def approve_kit(job_id: str, body: ApproveIn, user: dict = Depends(require_roles(*EDITORS))) -> dict[str, Any]:
    job = _load_job(job_id)
    if not kits.can_approve(user, job):
        manager = (job.get("hiring_manager") or {}).get("name") or "The hiring manager"
        raise HTTPException(403, f"{manager} approves this job's interview kit. Save your changes and let them know it's ready.")
    try:
        kit = kits.approve(job_id, user, expected_hash=body.content_hash)
    except kits.KitError as exc:
        raise HTTPException(409 if "changed" in str(exc) else 422, str(exc))
    _log("interview_kit_approved", {"job_id": job_id, "version": kit["version"], "hash": kit["approved_hash"],
                                    "by": user["email"]})
    return _view(kit, job, user)
