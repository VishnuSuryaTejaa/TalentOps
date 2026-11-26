"""Small LLM helpers for HR: write a job description, screen an application, draft an email."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.config import settings

logger = logging.getLogger("talentops.hiring_assistant")


async def _json_chat(system: str, user: str, max_tokens: int = 2048) -> dict[str, Any]:
    from app.services.llm_clients import groq_chat
    raw = await groq_chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        json_mode=True, max_tokens=max_tokens, temperature=0.4, reasoning_effort="low",
    )
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw or "", re.S)
        if match:
            return json.loads(match.group(0))
        raise


async def draft_job_description(title: str, notes: str = "", department: str = "", location: str = "",
                                employment_type: str = "", workplace: str = "") -> dict[str, str]:
    system = (
        f"You write clear, inclusive job posts for {settings.COMPANY_NAME}. Plain text only (no markdown symbols "
        "except '- ' bullets). Avoid gendered language, jargon and exaggerated claims. Do not invent salary, "
        "benefits or company facts that were not given."
    )
    user = (
        f"Role: {title}\nDepartment: {department or 'n/a'}\nLocation: {location or 'n/a'} ({workplace or 'n/a'})\n"
        f"Employment type: {employment_type or 'n/a'}\nHiring manager notes: {notes or 'none'}\n\n"
        'Return JSON: {"summary": "2-sentence pitch", "description": "About the role + What you will do (bullets)", '
        '"requirements": "Must-have and nice-to-have bullets"}'
    )
    data = await _json_chat(system, user)
    return {k: str(data.get(k, "")).strip() for k in ("summary", "description", "requirements")}


async def screen_application(job: dict[str, Any], resume_text: str) -> dict[str, Any]:
    system = (
        "You are a fair, evidence-based recruiter screening a resume against a job. Judge only job-relevant "
        "skills and experience. Ignore name, gender, age, nationality, photos, schools' prestige and gaps. Refer to the candidate as 'the candidate' (never he or she)."
    )
    user = (
        f"JOB: {job.get('title')}\n{job.get('description', '')[:2500]}\nREQUIREMENTS:\n{job.get('requirements', '')[:1500]}\n\n"
        f"RESUME:\n{(resume_text or '')[:6000]}\n\n"
        'Return JSON: {"score": 0-100 integer match, "recommendation": "strong_match" | "match" | "weak_match" | '
        '"not_a_match", "summary": "2 sentences", "strengths": ["..."], "gaps": ["..."]}'
    )
    data = await _json_chat(system, user)
    try:
        score = max(0, min(100, int(float(data.get("score", 0)))))
    except (TypeError, ValueError):
        score = 0
    rec = str(data.get("recommendation") or "").lower()
    if rec not in ("strong_match", "match", "weak_match", "not_a_match"):
        rec = "strong_match" if score >= 80 else "match" if score >= 60 else "weak_match" if score >= 40 else "not_a_match"
    return {
        "score": score,
        "recommendation": rec,
        "summary": str(data.get("summary", ""))[:600],
        "strengths": [str(s)[:200] for s in (data.get("strengths") or [])][:5],
        "gaps": [str(s)[:200] for s in (data.get("gaps") or [])][:5],
    }


async def draft_candidate_email(instructions: str, candidate: dict[str, Any], context: dict[str, Any],
                                sender_name: str) -> dict[str, str]:
    system = (
        f"You write emails from the {settings.COMPANY_NAME} hiring team to job candidates. Warm, professional, "
        "concise, plain text. Follow the recruiter's instructions exactly; never promise an offer, salary or "
        "outcome they did not state. Never mention AI scores or internal notes. Sign off with the recruiter's name "
        f"and '{settings.COMPANY_NAME} Hiring Team'."
    )
    user = (
        f"Recruiter: {sender_name}\nCandidate: {candidate.get('name')}\n"
        f"Context: {json.dumps(context, default=str)[:1500]}\n\nInstructions from the recruiter:\n{instructions}\n\n"
        'Return JSON: {"subject": "...", "body": "..."}'
    )
    data = await _json_chat(system, user, max_tokens=1500)
    return {"subject": str(data.get("subject", "")).strip()[:200], "body": str(data.get("body", "")).strip()}
