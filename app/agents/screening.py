"""Screening sub-agent: check each sourced resume against the role, with the same rules as job applications.

Candidates are ordered by score and never dropped: the recruiter decides who goes further.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("talentops.screening")


async def run_screening(run_id: str, goal: str, standard: str, candidates: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """`standard` is what the recruiter typed under Requirements. Raises when no resume could be screened."""
    from app.agents.hiring_assistant import screen_application
    from app.services.database import db

    job = {"title": goal, "requirements": standard, "description": ""}
    shortlist: list[dict[str, Any]] = []
    error: Exception | None = None
    for cand in candidates or []:
        try:
            rows = await db.query("candidates", id=cand["id"])
            resume = (rows[0].get("raw_text") if rows else "") or ""
            result = await screen_application(job, resume, cand.get("name") or "")
        except Exception as exc:
            logger.warning("Run %s: screening %s failed: %s", run_id, cand.get("id"), exc)
            error = exc
            continue
        judged = [r for r in result["requirements"] if r["check"] == "resume"]
        covered = [r["text"] for r in judged if r["level"] != "none"]
        shortlist.append({"ref_id": cand["id"], "score": result["score"], "recommendation": result["recommendation"],
                          "coverage_rate": round(len(covered) / len(judged), 3), "covered": covered, "screening": result})
    if not shortlist and error:
        raise error
    shortlist.sort(key=lambda s: -s["score"])
    top = shortlist[0] if shortlist else None
    return {
        "shortlist": shortlist,
        "needs_review": bool(top) and (top["recommendation"] in ("weak_match", "not_a_match") or bool(top["screening"]["checks"])),
        "reason": top["screening"]["summary"] if top else "",
    }
