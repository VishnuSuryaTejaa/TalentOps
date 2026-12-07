"""Fairness: who passes each hiring stage, by group.

  GET /api/fairness/adverse-impact?job_id=&sample=      hiring managers (and admins)
      Selection rates, impact ratios (the four-fifths rule) and findings, for each hiring stage and
      each way of grouping people. Group counts only: nobody's own answers leave the server, and the
      smallest group size shown is settings.K_ANONYMITY (the caller cannot lower it).
      job_id   one job's applications; then only the groupings that do not use self-identification
      sample   made-up applicants instead of real ones, to show how the page reads

The numbers come from app/services/fairness.py (what is counted) and app/services/adverse_impact.py
(the statistics).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from app.auth import require_roles
from app.services import fairness
from app.services import hiring_store as store

router = APIRouter(tags=["fairness"])


@router.get("/api/fairness/adverse-impact")
async def adverse_impact_view(job_id: str = "", sample: bool = False,
                              user: dict = Depends(require_roles("hiring_manager"))) -> dict[str, Any]:
    if sample:
        return fairness.sample_report()
    from app.services.interview_scheduler import list_scheduled_interviews

    jobs = store.all_items("jobs")
    if job_id and not any(j["id"] == job_id for j in jobs):
        raise HTTPException(404, "That job doesn't exist.")
    return fairness.report(store.all_items("applications"), await list_scheduled_interviews(), fairness.self_ids(),
                           jobs, job_id or None)
