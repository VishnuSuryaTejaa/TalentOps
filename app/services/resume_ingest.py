"""Turn an uploaded resume into a row in the Supabase `candidates` table.

Shared by the recruiter upload (`/upload_resume`) and the public job application form.
"""
from __future__ import annotations

import base64
import logging
import os
import re
import uuid
from typing import Any

logger = logging.getLogger("talentops.resume_ingest")

MAX_RESUME_BYTES = 3 * 1024 * 1024   # base64 in JSON must stay under the 4.5 MB request cap on Vercel


def decode_upload(content: str) -> bytes:
    """Accept a data: URL, bare base64, or plain text and return the raw bytes."""
    content = content or ""
    if content.startswith("data:") and "," in content:
        try:
            return base64.b64decode(content.split(",", 1)[1])
        except Exception:
            return content.encode("utf-8")
    if "\n" not in content and len(content) > 20:
        try:
            return base64.b64decode(content, validate=True)
        except Exception:
            return content.encode("utf-8")
    return content.encode("utf-8")


async def ingest_resume(raw_bytes: bytes, file_name: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse the resume and insert a candidate. `overrides` (name/email/phone) win over parsed values.

    Raises ResumeParseError for unreadable files and RuntimeError if the DB insert fails.
    """
    from app.services.database import db
    from app.services.parser import clean_candidate_name, extract_candidate_metadata, parse_resume_bytes

    overrides = {k: v for k, v in (overrides or {}).items() if v}
    filename = os.path.basename(file_name or "resume.pdf")
    parsed = await parse_resume_bytes(raw_bytes, file_name=filename)
    meta = extract_candidate_metadata(parsed.raw_text, file_name=filename)

    name = overrides.get("name") or meta.get("full_name") or parsed.candidate_name or clean_candidate_name(filename) or "Candidate"
    email = (overrides.get("email") or meta.get("email") or parsed.email or "").strip()
    phone = overrides.get("phone") or parsed.phone or ""

    prefix = re.sub(r"[^a-zA-Z0-9_-]", "_", (overrides.get("name") or filename.rsplit(".", 1)[0]))[:20]
    cand_id = f"{prefix}_{uuid.uuid4().hex[:8]}"
    try:
        await db.insert("candidates", {
            "id": cand_id,
            "name": name,
            "email": email or None,
            "phone": phone,
            "summary": parsed.summary or "",
            "skills": parsed.skills or [],
            "experience": [e.model_dump() for e in parsed.experience] if parsed.experience else [],
            "education": [e.model_dump() for e in parsed.education] if parsed.education else [],
            "raw_text": parsed.raw_text,
            "resume_path": "",
        })
    except Exception as exc:
        logger.error("Candidate insert failed: %s", exc)
        raise RuntimeError("Failed to save the candidate") from exc

    for proj in parsed.projects:
        try:
            await db.insert("projects", {
                "candidate_id": cand_id, "title": proj.title, "description": proj.description,
                "technologies": proj.technologies, "url": proj.url,
            })
        except Exception as exc:
            logger.warning("Project insert failed for %s: %s", cand_id, exc)

    return {
        "candidate_id": cand_id,
        "name": name,
        "email": email,
        "phone": phone,
        "skills": parsed.skills or [],
        "summary": parsed.summary or "",
        "raw_text": parsed.raw_text,
        "projects_count": len(parsed.projects),
    }
