"""Interview kits: the approved, structured plan behind every interview for a job.

A kit holds:
* the competencies the job is assessed on, each with a weight, a must-have flag and a 1–4
  behaviorally anchored rating scale (what an answer at each level contains), and
* the questions every candidate for the job is asked, each linked to the competencies it
  gives evidence for, with a "good answer" checklist and follow-up ideas for the interviewer.

The AI drafts a kit from the job post (app/agents/kit_designer.py); a person reviews and edits
it, and a hiring manager approves it. Approval freezes the kit: its content is hashed
(SHA-256) and a snapshot is kept, and every interview scheduled afterwards carries its own copy
of that snapshot in the room metadata. Later edits create a new draft version and never change
an interview that is already scheduled.

Storage: one document per job in the ``interview_kits`` collection (app/services/doc_store.py),
id = job id.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
from typing import Any

from app.services import doc_store

COLLECTION = "interview_kits"

MIN_COMPETENCIES, MAX_COMPETENCIES = 2, 8
MIN_QUESTIONS, MAX_QUESTIONS = 3, 12
MAX_FOLLOW_UPS_LIMIT = 3
DEFAULT_MAX_FOLLOW_UPS = 2
LEVELS = ("1", "2", "3", "4")
LEVEL_LABELS = {"1": "No evidence", "2": "Partial", "3": "Meets the bar", "4": "Exceeds"}
MINUTES_PER_QUESTION = 5          # a main question plus its follow-ups, on average


class KitError(ValueError):
    """The kit can't be saved or approved as it is; the message is shown to the user."""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _lines(value: Any, max_items: int, limit: int) -> list[str]:
    """A list of short strings from a list or from newline-separated text."""
    if isinstance(value, str):
        value = value.splitlines()
    items = [_text(re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", str(v)), limit) for v in (value or [])]
    return [i for i in items if i][:max_items]


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:40] or "competency"


# ── validation ───────────────────────────────────────────────────────────────

def normalize(data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Clean and check kit content. Returns ({competencies, questions, settings}, warnings).

    Raises KitError for problems that must be fixed before the kit can be saved.
    """
    raw_comps = data.get("competencies") or []
    if not isinstance(raw_comps, list):
        raise KitError("Competencies must be a list.")

    competencies: list[dict[str, Any]] = []
    by_key: dict[str, str] = {}          # lower-case id or name → id
    for i, raw in enumerate(raw_comps, start=1):
        if not isinstance(raw, dict):
            continue
        name = _text(raw.get("name"), 60)
        if len(name) < 2:
            raise KitError(f"Competency {i} needs a name.")
        given = str(raw.get("id") or "")
        cid = _slug(name if (not given or given.startswith("tmp_")) else given)   # tmp_: added in the editor, not saved yet
        base, n = cid, 2
        while any(c["id"] == cid for c in competencies):
            cid, n = f"{base}_{n}", n + 1
        anchors_in = raw.get("anchors") or {}
        if isinstance(anchors_in, list):
            anchors_in = {str(k + 1): v for k, v in enumerate(anchors_in)}
        anchors = {level: _text(anchors_in.get(level) or anchors_in.get(int(level)), 300) for level in LEVELS}
        missing = [level for level, text in anchors.items() if len(text) < 3]
        if missing:
            raise KitError(f"“{name}” needs a description for every rating level (missing {', '.join(missing)}).")
        try:
            weight = max(0.0, float(raw.get("weight") if raw.get("weight") is not None else 0))
        except (TypeError, ValueError):
            weight = 0.0
        competencies.append({
            "id": cid, "name": name, "description": _text(raw.get("description"), 300),
            "weight": weight, "must_have": bool(raw.get("must_have")), "anchors": anchors,
        })
        by_key[cid] = cid
        by_key[name.lower()] = cid
        if raw.get("id"):
            by_key[str(raw["id"]).lower()] = cid

    if len(competencies) < MIN_COMPETENCIES:
        raise KitError(f"Add at least {MIN_COMPETENCIES} competencies.")
    if len(competencies) > MAX_COMPETENCIES:
        raise KitError(f"Use at most {MAX_COMPETENCIES} competencies, so each one gets enough evidence.")

    # Weights: proportional, summing to exactly 1 (equal weights when none are given).
    total = sum(c["weight"] for c in competencies)
    if total <= 0:
        for c in competencies:
            c["weight"] = 1.0
        total = float(len(competencies))
    for c in competencies:
        c["weight"] = round(c["weight"] / total, 3)
    drift = round(1.0 - sum(c["weight"] for c in competencies), 3)
    if drift:
        heaviest = max(competencies, key=lambda c: c["weight"])
        heaviest["weight"] = round(heaviest["weight"] + drift, 3)

    raw_questions = data.get("questions") or []
    if not isinstance(raw_questions, list):
        raise KitError("Questions must be a list.")
    questions: list[dict[str, Any]] = []
    for i, raw in enumerate(raw_questions, start=1):
        if not isinstance(raw, dict):
            continue
        text = _text(raw.get("text"), 400)
        if not text:
            continue
        if len(text) < 10:
            raise KitError(f"Question {i} is too short.")
        refs = raw.get("competency_ids") or raw.get("competencies") or []
        if isinstance(refs, str):
            refs = [refs]
        ids: list[str] = []
        for ref in refs:
            key = str(ref.get("id") or ref.get("name") if isinstance(ref, dict) else ref).strip().lower()
            cid = by_key.get(key) or by_key.get(_slug(key))
            if cid and cid not in ids:
                ids.append(cid)
        if not ids:
            raise KitError(f"Question {i} (“{text[:50]}…”) isn't linked to any competency.")
        kind = "resume" if str(raw.get("kind") or "").lower() == "resume" else "core"
        questions.append({
            "id": "", "text": text, "competency_ids": ids, "kind": kind,
            "good_answer": _lines(raw.get("good_answer"), 5, 200),
            "follow_up_hints": _lines(raw.get("follow_up_hints"), 3, 200),
        })

    if len(questions) < MIN_QUESTIONS:
        raise KitError(f"Add at least {MIN_QUESTIONS} questions.")
    if len(questions) > MAX_QUESTIONS:
        raise KitError(f"Use at most {MAX_QUESTIONS} questions.")
    if sum(1 for q in questions if q["kind"] == "resume") > 1:
        raise KitError("Only one question can be resume-based.")
    for n, q in enumerate(questions, start=1):
        q["id"] = f"q{n}"

    settings_in = data.get("settings") or {}
    try:
        max_fu = int(settings_in.get("max_follow_ups", DEFAULT_MAX_FOLLOW_UPS))
    except (TypeError, ValueError):
        max_fu = DEFAULT_MAX_FOLLOW_UPS
    settings = {"max_follow_ups": max(0, min(MAX_FOLLOW_UPS_LIMIT, max_fu))}

    warnings: list[str] = []
    asked = {cid for q in questions for cid in q["competency_ids"]}
    for c in competencies:
        if c["id"] not in asked:
            warnings.append(f"No question covers “{c['name']}”{' (a must-have)' if c['must_have'] else ''}. "
                            "Add one, or its score will have little evidence.")
    if not any(c["must_have"] for c in competencies):
        warnings.append("No competency is marked must-have. Must-haves cap the recommendation when they score low.")

    return {"competencies": competencies, "questions": questions, "settings": settings}, warnings


def content_of(kit: dict[str, Any]) -> dict[str, Any]:
    return {"competencies": kit.get("competencies") or [], "questions": kit.get("questions") or [],
            "settings": kit.get("settings") or {}}


def content_hash(content: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON of the content: the kit's fingerprint."""
    canonical = json.dumps(content_of(content), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ── storage ──────────────────────────────────────────────────────────────────

def get(job_id: str) -> dict[str, Any] | None:
    return doc_store.get_doc(COLLECTION, job_id)


def all_by_job() -> dict[str, dict[str, Any]]:
    return {k.get("job_id"): k for k in doc_store.list_docs(COLLECTION) if k.get("job_id")}


def _who(user: dict[str, Any]) -> dict[str, str]:
    return {"email": user.get("email", ""), "name": user.get("name") or user.get("email", ""), "role": user.get("role", "")}


def save_draft(job_id: str, data: dict[str, Any], user: dict[str, Any], origin: str | None = None) -> tuple[dict[str, Any], list[str]]:
    """Save new content as the kit's draft. Editing an approved kit starts the next version."""
    content, warnings = normalize(data)
    digest = content_hash(content)
    existing = get(job_id)
    now = _now()
    if existing:
        if digest == existing.get("content_hash") and (existing.get("status") == "approved" or origin is None):
            return existing, warnings            # nothing changed
        snapshot = existing.get("approved_snapshot") or {}
        if snapshot and digest == existing.get("approved_hash"):
            # Edited back to exactly the approved version: it's approved again, no new version.
            kit = {**existing, **content, "version": snapshot.get("version", existing.get("version", 1)),
                   "status": "approved", "content_hash": digest, "updated_at": now, "updated_by": _who(user)}
            doc_store.put_doc(COLLECTION, job_id, kit)
            return kit, warnings
        version = int(existing.get("version") or 1)
        if existing.get("status") == "approved":
            version += 1
        kit = {**existing, **content, "version": version, "status": "draft", "content_hash": digest,
               "updated_at": now, "updated_by": _who(user)}
        if origin:
            kit["origin"] = origin
            kit["edited"] = False
        else:
            kit["edited"] = True
    else:
        kit = {
            "id": job_id, "job_id": job_id, **content, "version": 1, "status": "draft",
            "origin": origin or "manual", "edited": origin is None, "content_hash": digest,
            "approved_hash": None, "approved_by": None, "approved_at": None, "approved_snapshot": None,
            "approvals": [], "created_at": now, "created_by": _who(user), "updated_at": now, "updated_by": _who(user),
        }
    doc_store.put_doc(COLLECTION, job_id, kit)
    return kit, warnings


def can_approve(user: dict[str, Any], job: dict[str, Any]) -> bool:
    """The job's hiring manager approves its kit; a recruiter can when the job has none."""
    if user.get("role") in ("admin", "hiring_manager"):
        return True
    return user.get("role") == "recruiter" and not (job.get("hiring_manager") or {}).get("email")


def approve(job_id: str, user: dict[str, Any], expected_hash: str | None = None) -> dict[str, Any]:
    kit = get(job_id)
    if not kit:
        raise KitError("There's no interview kit for this job yet.")
    content, _ = normalize(kit)                 # re-check what is being approved
    digest = content_hash(content)
    if expected_hash and expected_hash != digest:
        raise KitError("The kit changed after you opened it. Reload it and review the latest version.")
    if kit.get("status") == "approved" and kit.get("approved_hash") == digest:
        return kit
    now = _now()
    kit.update(content)
    kit.update(status="approved", content_hash=digest, approved_hash=digest, approved_by=_who(user), approved_at=now)
    kit["approved_snapshot"] = _snapshot(kit)
    kit.setdefault("approvals", []).append({"version": kit.get("version", 1), "hash": digest, "by": _who(user), "at": now})
    doc_store.put_doc(COLLECTION, job_id, kit)
    return kit


def _snapshot(kit: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": kit.get("job_id"), "version": kit.get("version", 1), "hash": kit.get("approved_hash"),
        "origin": kit.get("origin"), "approved_by": kit.get("approved_by"), "approved_at": kit.get("approved_at"),
        **copy.deepcopy(content_of(kit)),
    }


def approved_copy(job_id: str) -> dict[str, Any] | None:
    """The frozen copy an interview should use: the last approved version, even while a newer draft is edited."""
    kit = get(job_id)
    if not kit or not kit.get("approved_snapshot"):
        return None
    return copy.deepcopy(kit["approved_snapshot"])


def summary(kit: dict[str, Any] | None) -> dict[str, Any] | None:
    """Small status block for job and request lists."""
    if not kit:
        return None
    snap = kit.get("approved_snapshot") or {}
    return {
        "status": kit.get("status"), "version": kit.get("version"),
        "approved_version": snap.get("version"), "approved_at": kit.get("approved_at"),
        "approved_by": (kit.get("approved_by") or {}).get("name"),
        "questions": len(kit.get("questions") or []), "competencies": len(kit.get("competencies") or []),
    }


# ── built-in general kit ─────────────────────────────────────────────────────
# Used for interviews scheduled without a job (and for rooms created before kits existed).
# Role-agnostic on purpose; "{role}" is replaced with the role title.

_GENERAL = {
    "competencies": [
        {"id": "role_expertise", "name": "Role expertise", "weight": 0.30, "must_have": True,
         "description": "Knowledge and skills the role needs, shown through specific, correct detail.",
         "anchors": {"1": "Little or no relevant detail, or statements that are wrong for the role.",
                     "2": "Some relevant knowledge, but explanations stay general or contain gaps or errors.",
                     "3": "Accurate, specific detail on the core skills of the role, applied to real work.",
                     "4": "Deep, precise expertise: explains trade-offs, edge cases and why, well beyond the basics."}},
        {"id": "problem_solving", "name": "Problem solving", "weight": 0.25, "must_have": True,
         "description": "How the candidate breaks a problem down, finds causes and chooses a solution.",
         "anchors": {"1": "Describes outcomes without any approach, or the approach doesn't hold up.",
                     "2": "A reasonable approach, but the steps or reasoning are vague or partly missing.",
                     "3": "A clear approach: finds the cause, weighs options and checks the result.",
                     "4": "A rigorous approach: tests assumptions, compares options with evidence and verifies the outcome."}},
        {"id": "ownership", "name": "Ownership and impact", "weight": 0.20, "must_have": False,
         "description": "Taking responsibility for outcomes and making a measurable difference.",
         "anchors": {"1": "Can't point to their own contribution, or credits outcomes only to others.",
                     "2": "Describes their part, but the impact or follow-through is unclear.",
                     "3": "Clearly owned a piece of work end to end and can describe its result.",
                     "4": "Drove an important outcome beyond their remit, with measured impact and lessons applied."}},
        {"id": "communication", "name": "Communication and collaboration", "weight": 0.15, "must_have": False,
         "description": "Explaining ideas with structure and context, and working through differences with others.",
         "anchors": {"1": "Explanations lack structure or key context, even when asked.",
                     "2": "Understandable, but unstructured; collaboration described only in general terms.",
                     "3": "Structured explanations; a concrete example of working through a disagreement or dependency.",
                     "4": "Makes complex ideas simple for the audience; shows how they aligned people with different views."}},
        {"id": "learning", "name": "Learning and adaptability", "weight": 0.10, "must_have": False,
         "description": "Picking up new things and improving from feedback or mistakes.",
         "anchors": {"1": "No example of learning something new or changing an approach.",
                     "2": "An example of learning, without detail on how or what changed.",
                     "3": "A specific example of learning a skill or recovering from a mistake, and what they did differently.",
                     "4": "A deliberate habit of learning: seeks feedback, experiments and applies lessons across situations."}},
    ],
    "questions": [
        {"text": "Tell me about the most difficult problem you've worked on recently in a role like {role}. What made it hard, and how did you solve it?",
         "competency_ids": ["problem_solving", "role_expertise"], "kind": "core",
         "good_answer": ["A specific, real problem", "How they found the cause", "Options considered and why they chose one", "How they checked that it worked"],
         "follow_up_hints": ["How did you confirm that was the cause?", "What else did you consider, and why not that?"]},
        {"text": "Pick the project on your resume that best shows your skills for this role, and walk me through a hard decision you made in it.",
         "competency_ids": ["role_expertise", "ownership"], "kind": "resume",
         "good_answer": ["Clear about their own part versus the team's", "The decision and the trade-off behind it", "The outcome"],
         "follow_up_hints": ["What exactly was your part?", "Looking back, would you decide the same way?"]},
        {"text": "Which skill is most central to doing {role} well, in your experience, and how have you used it in practice?",
         "competency_ids": ["role_expertise"], "kind": "core",
         "good_answer": ["A skill relevant to the role", "A concrete example of using it", "Pitfalls or good practice they learned"],
         "follow_up_hints": ["Can you give me a specific example?"]},
        {"text": "Tell me about a time something you were responsible for went wrong. What did you do?",
         "competency_ids": ["ownership", "problem_solving"], "kind": "core",
         "good_answer": ["Takes responsibility without blaming others", "Concrete actions to fix it", "What changed afterwards"],
         "follow_up_hints": ["What did you change so it wouldn't happen again?"]},
        {"text": "Describe a time you disagreed with a colleague or stakeholder about how to do something. How did you handle it?",
         "competency_ids": ["communication"], "kind": "core",
         "good_answer": ["Describes the other view fairly", "How they communicated and listened", "The outcome and the working relationship afterwards"],
         "follow_up_hints": ["How did the other person see it?"]},
        {"text": "Tell me about something you had to learn quickly for your work. How did you go about it?",
         "competency_ids": ["learning"], "kind": "core",
         "good_answer": ["A specific thing they learned", "Their approach to learning it", "How they applied it"],
         "follow_up_hints": ["What would you do differently next time?"]},
    ],
    "settings": {"max_follow_ups": DEFAULT_MAX_FOLLOW_UPS},
}


def general_content(role_title: str = "") -> dict[str, Any]:
    role = _text(role_title, 80) or "yours"
    content = copy.deepcopy(_GENERAL)
    for q in content["questions"]:
        q["text"] = q["text"].replace("{role}", role)
    return content


def general_copy(role_title: str = "") -> dict[str, Any]:
    """A frozen copy of the built-in general kit (for interviews that aren't tied to a job)."""
    content, _ = normalize(general_content(role_title))
    return {"job_id": None, "version": 0, "hash": content_hash(content), "origin": "general",
            "approved_by": {"name": "TalentOps general kit", "role": "built-in"}, "approved_at": None, **content}


# ── interview plan ───────────────────────────────────────────────────────────

def reprioritize(items: list[dict[str, Any]], coverage_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order the questions still to come so the ones that fill evidence gaps come first.

    Used only when time is too short for every remaining question. Questions covering a
    must-have competency with no evidence come first, then any competency with none, then
    must-haves with thin evidence, then thin ones; ties keep the kit's order.
    """
    level = {r["id"]: r.get("level", "none") for r in coverage_rows}
    must = {r["id"] for r in coverage_rows if r.get("must_have")}

    def rank(item: dict[str, Any]) -> int:
        ids = item.get("competency_ids") or []
        for n, (need_must, lvl) in enumerate(((True, "none"), (False, "none"), (True, "thin"), (False, "thin"))):
            if any(level.get(i, "none") == lvl and (i in must or not need_must) for i in ids):
                return n
        return 4

    return sorted(items, key=rank)


def plan_questions(kit: dict[str, Any], duration_minutes: int) -> list[dict[str, Any]]:
    """Choose and order the kit questions for an interview of this length.

    Every question fits when there's time (about MINUTES_PER_QUESTION each). When there isn't,
    questions covering must-have competencies come first, then questions covering competencies
    not yet covered; the resume question is always kept. The kit's own order is preserved.
    """
    questions = list(kit.get("questions") or [])
    if not questions:
        return []
    budget = max(3, round(max(5, int(duration_minutes or 30)) / MINUTES_PER_QUESTION))
    if budget >= len(questions):
        chosen = list(range(len(questions)))
    else:
        must = {c["id"] for c in kit.get("competencies") or [] if c.get("must_have")}
        chosen: list[int] = [i for i, q in enumerate(questions) if q.get("kind") == "resume"][:1]
        covered = {cid for i in chosen for cid in questions[i]["competency_ids"]}
        for target in (must, {c["id"] for c in kit.get("competencies") or []}):
            for i, q in enumerate(questions):
                if len(chosen) >= budget:
                    break
                if i not in chosen and (set(q["competency_ids"]) & target) - covered:
                    chosen.append(i)
                    covered |= set(q["competency_ids"])
        for i in range(len(questions)):
            if len(chosen) >= budget:
                break
            if i not in chosen:
                chosen.append(i)
        chosen.sort()
    plan = []
    for i in chosen:
        q = questions[i]
        plan.append({"qid": q["id"], "kind": q.get("kind", "core"), "text": q["text"], "asked_text": q["text"],
                     "competency_ids": list(q["competency_ids"]), "good_answer": list(q.get("good_answer") or []),
                     "follow_up_hints": list(q.get("follow_up_hints") or [])})
    return plan
