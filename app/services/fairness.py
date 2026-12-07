"""The Fairness page's numbers: who passes each hiring stage, by group (adverse impact).

Turns job applications, their interviews and what applicants chose to say about themselves into the
plain "people" that app/services/adverse_impact.py counts (the four-fifths rule and its checks).

One person is one job application; withdrawn applications are left out (someone who withdraws is no
longer a candidate). What each stage counts:
  screening  passed: the application was ever shortlisted or moved further; not passed: rejected
             without that; still new or in review: not counted yet
  interview  the application's latest interview that was evaluated or decided. Passed: the AI
             recommended Hire or Strong Hire
  decision   the hiring manager's decision on that interview. Passed: Advance or Hire; not passed:
             Reject; On hold: not counted
  overall    passed: offer or hired; not passed: rejected; anything else: not counted yet

Self-identification (gender, age band) is voluntary and kept apart from the application: collection
``applicant_self_id``, one document per application id. Rules, all enforced here:
  * it is read only by this module, and only to count groups: it is not in the application
    document, the screening or interview prompts, any email, any log or any other response;
  * groups under settings.K_ANONYMITY people are never shown on their own (adverse_impact._fold_small);
  * it is shown for all jobs together only. For one job, small groups could be worked out by
    comparing that job's table with the all-jobs table, so one job shows only the groupings the
    hiring team already sees per interview (how the candidate answered, adjustments).
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from app.config import settings
from app.services import adverse_impact, doc_store

SELF_ID = "applicant_self_id"
POOLED_ONLY = "pooled_only"                 # a grouping that is not shown for one job
SCREENED_IN = ("shortlisted", "interviewing", "offer", "hired")
AI_PASS = ("hire", "strong hire")

# The application form's questions. "Prefer not to say" is the form's default and is stored as nothing.
SELF_ID_QUESTIONS: list[dict[str, Any]] = [
    {"id": "gender", "label": "Gender", "options": [
        {"value": "woman", "label": "Woman"}, {"value": "man", "label": "Man"},
        {"value": "non_binary", "label": "Non-binary"}, {"value": "self_described", "label": "I describe myself another way"}]},
    {"id": "age_band", "label": "Age", "options": [
        {"value": "under_25", "label": "Under 25"}, {"value": "25_34", "label": "25 to 34"},
        {"value": "35_44", "label": "35 to 44"}, {"value": "45_plus", "label": "45 or over"}]},
]
_ALLOWED = {q["id"]: tuple(o["value"] for o in q["options"]) for q in SELF_ID_QUESTIONS}
_PRIVATE = tuple(d["id"] for d in adverse_impact.DIMENSIONS if d["source"] == "self_id")


# ── self-identification ──────────────────────────────────────────────────────

def clean_self_id(raw: Any) -> dict[str, str]:
    """Only the known questions with a known answer; everything else (and "prefer not to say") is dropped."""
    if not isinstance(raw, dict):
        return {}
    return {field: raw[field] for field, allowed in _ALLOWED.items()
            if isinstance(raw.get(field), str) and raw[field] in allowed}


def save_self_id(application_id: str, raw: Any) -> bool:
    """Store an applicant's answers apart from their application. Nothing is stored when they gave none."""
    answers = clean_self_id(raw)
    if not answers:
        return False
    doc_store.put_doc(SELF_ID, application_id, {"application_id": application_id, **answers,
                                                 "at": dt.datetime.now(dt.timezone.utc).isoformat()})
    return True


def delete_self_id(application_id: str) -> None:
    """For whatever deletes an application: its self-identification goes with it."""
    doc_store.delete_doc(SELF_ID, application_id)


def self_ids() -> dict[str, dict[str, Any]]:
    return {d["application_id"]: d for d in doc_store.list_docs(SELF_ID) if d.get("application_id")}


# ── one application → its stage outcomes ─────────────────────────────────────

def screening_outcome(app: dict[str, Any]) -> bool | None:
    reached = {h.get("status") for h in app.get("history") or []} | {app.get("status")}
    if reached & set(SCREENED_IN):
        return True
    return False if "rejected" in reached else None


def overall_outcome(app: dict[str, Any]) -> bool | None:
    status = app.get("status")
    return True if status in ("offer", "hired") else False if status == "rejected" else None


def interview_outcome(interview: dict[str, Any]) -> bool | None:
    recommendation = interview.get("ai_recommendation")
    return str(recommendation).strip().lower() in AI_PASS if recommendation else None


def decision_outcome(interview: dict[str, Any]) -> bool | None:
    choice = (interview.get("decision") or {}).get("decision")
    return True if choice in ("advance", "hire") else False if choice == "reject" else None


def interview_groups(interview: dict[str, Any]) -> dict[str, str]:
    groups = {"adjustments": "used" if interview.get("accommodations") else "none"}
    if interview.get("answer_mode") in ("voice", "typed"):
        groups["answer_mode"] = "typed" if interview["answer_mode"] == "typed" else "spoke"
    return groups


def latest_interview(interviews: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The application's latest interview with an AI recommendation or a decision (someone with several
    rounds is counted once, by the last)."""
    counted = [i for i in interviews if interview_outcome(i) is not None or decision_outcome(i) is not None]
    return max(counted, key=lambda i: str(i.get("ended_at") or i.get("slot_iso") or i.get("created_at") or ""),
               default=None)


def people(applications: list[dict[str, Any]], interviews: list[dict[str, Any]],
           self_id: dict[str, dict[str, Any]], job_id: str | None = None) -> list[dict[str, Any]]:
    """applications: hiring_store's; interviews: interview_scheduler.list_scheduled_interviews()'s;
    self_id: self_ids(). Returns what adverse_impact.analyse() takes."""
    by_application: dict[str, list[dict[str, Any]]] = {}
    for interview in interviews:
        if interview.get("application_id"):
            by_application.setdefault(interview["application_id"], []).append(interview)
    out = []
    for app in applications:
        if app.get("status") == "withdrawn" or (job_id and app.get("job_id") != job_id):
            continue
        said = self_id.get(app["id"]) or {}
        groups: dict[str, Any] = {field: said.get(field) for field in _PRIVATE}
        stages: dict[str, bool | None] = {"screening": screening_outcome(app), "interview": None, "decision": None,
                                          "overall": overall_outcome(app)}
        interview = latest_interview(by_application.get(app["id"], []))
        if interview:
            groups.update(interview_groups(interview))
            stages.update(interview=interview_outcome(interview), decision=decision_outcome(interview))
        out.append({"groups": groups, "stages": stages})
    return out


# ── the page ─────────────────────────────────────────────────────────────────

def report(applications: list[dict[str, Any]], interviews: list[dict[str, Any]], self_id: dict[str, dict[str, Any]],
           jobs: list[dict[str, Any]], job_id: str | None = None) -> dict[str, Any]:
    counted = [a for a in applications if a.get("status") != "withdrawn"]
    result = adverse_impact.analyse(people(applications, interviews, self_id, job_id), settings.K_ANONYMITY)
    if job_id:                      # one job: self-identified groups stay pooled (see the module docstring)
        result["dimensions"] = [{**d, "stages": [], "status": POOLED_ONLY} if d["id"] in _PRIVATE else d
                                for d in result["dimensions"]]
        result["findings"] = [f for f in result["findings"] if f["dimension"] not in _PRIVATE]
    per_job: dict[str, int] = {}
    for a in counted:
        per_job[a.get("job_id")] = per_job.get(a.get("job_id"), 0) + 1
    return {"sample": False, "job_id": job_id or "",
            "jobs": sorted(({"id": j["id"], "title": j.get("title") or "Untitled job", "applications": per_job[j["id"]]}
                            for j in jobs if per_job.get(j["id"])), key=lambda j: j["title"].lower()),
            "self_id": {"applications": len(counted), "answered": sum(1 for a in counted if a["id"] in self_id)},
            **result}


def sample_report() -> dict[str, Any]:
    """The same page on made-up applicants (adverse_impact.sample_people), so it can be read before
    there is enough real data. Never mixed with real numbers."""
    sample = adverse_impact.sample_people()
    return {"sample": True, "job_id": "", "jobs": [],
            "self_id": {"applications": len(sample),
                        "answered": sum(1 for p in sample if any(p["groups"].get(field) for field in _PRIVATE))},
            **adverse_impact.analyse(sample, settings.K_ANONYMITY)}
