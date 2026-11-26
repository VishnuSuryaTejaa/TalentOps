"""Reporting sub-agent: synthesizes run summary, scorecards, & candidate outcome decision."""
from __future__ import annotations

import logging
from typing import Any

from app.agents.communication import send_decision, send_rejection

logger = logging.getLogger("talentops.reporting")


async def run_reporting(run_id: str, state: dict[str, Any]) -> dict[str, Any]:
    shortlist = state.get("shortlist") or []
    top = state.get("top_candidate")
    results = state.get("results") or {}
    # Support both canonical 'assessment' key and legacy 'interview' key
    interview = results.get("assessment") or results.get("interview") or {}
    needs_review = state.get("needs_review", False) or interview.get("needs_review", False)

    emails_sent = []
    email_errors = []
    decision = "NO_CANDIDATES"

    if top:
        decision = "HOLD_FOR_REVIEW" if needs_review else "ADVANCE"
        try:
            email = await send_decision(run_id, top, decision)
            emails_sent.append(email)
        except ValueError as exc:
            logger.warning("Decision email skipped for %s: %s", top, exc)
            email_errors.append({"candidate_id": top, "kind": "decision", "error": str(exc)})
        except Exception as exc:
            logger.warning("Decision email error for %s: %s", top, exc)
            email_errors.append({"candidate_id": top, "kind": "decision", "error": str(exc)})

    for item in shortlist:
        cid = item.get("ref_id")
        if cid and cid != top:
            try:
                rej = await send_rejection(run_id, cid)
                emails_sent.append(rej)
            except ValueError as exc:
                logger.warning("Rejection email skipped for %s: %s", cid, exc)
                email_errors.append({"candidate_id": cid, "kind": "rejection", "error": str(exc)})
            except Exception as exc:
                logger.warning("Rejection email error for %s: %s", cid, exc)
                email_errors.append({"candidate_id": cid, "kind": "rejection", "error": str(exc)})

    return {
        "run_id": run_id,
        "goal": state.get("goal"),
        "top_candidate": top,
        "decision": decision,
        "needs_human_review": needs_review,
        "shortlist_count": len(shortlist),
        "emails_sent": emails_sent,
        "email_errors": email_errors,
    }
