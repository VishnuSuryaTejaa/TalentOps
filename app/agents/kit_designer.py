"""Kit designer: drafts a structured interview kit from a job post.

The draft is only a starting point. A person reviews and edits it, and the hiring manager
approves it before any interview uses it (see app/services/interview_kits.py).
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from app.config import settings
from app.services import interview_kits

logger = logging.getLogger("talentops.kit_designer")

SYSTEM_PROMPT = """You design structured interview kits for {company}. An AI interviewer uses the kit to talk \
with candidates by voice, and evaluators use it to score the conversation. Every candidate for the job \
gets the same kit, so it must be fair, job-related and consistent.

Rules for competencies:
- 4 to 6 competencies that matter most for THIS job, taken from its description and requirements. Prefer \
job-specific skills (e.g. "API design", "SQL performance", "stakeholder management"); add a general one \
(ownership, communication, learning) only if the job clearly needs it.
- Mark 1 to 3 as must_have (the non-negotiables). Weights reflect importance and add up to 1.
- Each competency gets a 1-4 rating scale. Each level says what an ANSWER at that level contains: observable \
evidence such as specific examples, correct reasoning, measured results. Never personality, confidence, \
accent, fluency or grammar. 1 = no evidence or incorrect, 2 = partial with clear gaps, 3 = meets the bar for \
this job, 4 = clearly exceeds it. Each level under 30 words.

Rules for questions:
- 6 to 8 questions, answerable aloud in 2 to 3 minutes without writing code. Mostly about real past experience \
("Tell me about a time...", "Walk me through...") plus job-knowledge questions ("How would you...", "What \
trade-offs..."). Under 40 words each, natural to say aloud, one question at a time (no "and also...").
- Each question gives evidence for 1 or 2 competencies (use their exact names). Cover every competency at \
least once and every must-have competency at least twice.
- Exactly one question has kind "resume": a template about the candidate's own project that the interviewer \
will adapt to their resume, e.g. "Pick the project on your resume that best shows <skill>. Walk me through ...".
- For each question, "good_answer": 2 to 4 observable things a strong answer includes; "follow_up_hints": 1 or \
2 short follow-up questions for when an answer stays vague.
- Never ask about age, family, marital status, pregnancy, religion, health, disability, nationality, ethnicity, \
gender, sexual orientation, salary history or politics. No brain-teasers or trick questions.

Return only JSON."""

OUTPUT_SHAPE = """{
  "competencies": [
    {"name": "...", "description": "one sentence", "weight": 0.25, "must_have": true,
     "anchors": {"1": "...", "2": "...", "3": "...", "4": "..."}}
  ],
  "questions": [
    {"text": "...", "competencies": ["exact competency name"], "kind": "core",
     "good_answer": ["...", "..."], "follow_up_hints": ["..."]}
  ]
}"""


def _job_brief(job: dict[str, Any]) -> str:
    parts = [
        f"JOB TITLE: {job.get('title') or 'Untitled role'}",
        f"TEAM: {job.get('department') or 'n/a'}",
        f"TYPE: {job.get('employment_type') or 'n/a'}, {job.get('workplace') or 'n/a'}",
        f"DESCRIPTION:\n{(job.get('description') or '')[:5000]}",
        f"REQUIREMENTS:\n{(job.get('requirements') or '')[:3000]}",
    ]
    notes = (job.get("requisition_notes") or "").strip()
    if notes:
        parts.append(f"HIRING MANAGER NOTES:\n{notes[:1500]}")
    return "\n\n".join(parts)


def _parse(raw: str) -> dict[str, Any]:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        found = re.search(r"\{.*\}", raw or "", re.S)
        if not found:
            raise
        return json.loads(found.group(0))


async def draft_content(job: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Ask the LLM for a kit and validate it. One retry with the validation error if needed."""
    from app.services.llm_clients import groq_chat

    system = SYSTEM_PROMPT.format(company=settings.COMPANY_NAME)
    user = f"{_job_brief(job)}\n\nDesign the interview kit for this job. Return JSON shaped like:\n{OUTPUT_SHAPE}"
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_error: Exception | None = None
    for attempt in range(2):
        raw = await groq_chat(messages, json_mode=True, max_tokens=6000, temperature=0.4, reasoning_effort="medium")
        try:
            return interview_kits.normalize(_parse(raw))
        except (ValueError, json.JSONDecodeError) as exc:     # KitError is a ValueError
            last_error = exc
            logger.warning("Kit draft attempt %d was invalid: %s", attempt + 1, exc)
            messages = messages + [
                {"role": "assistant", "content": (raw or "")[:6000]},
                {"role": "user", "content": f"That kit can't be used: {exc} Fix it and return the complete JSON again."},
            ]
    raise RuntimeError(f"The AI draft wasn't usable: {last_error}")
