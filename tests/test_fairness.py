"""The Fairness page: what each stage counts, where self-identification is kept, and who may see what."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import app
from app.services import adverse_impact, doc_store, fairness
from app.services import hiring_store as store

PASSWORD = "Test-only-password-123"


def application(app_id: str, status: str = "new", history: tuple[str, ...] = (), job_id: str = "job-1") -> dict:
    return {"id": app_id, "job_id": job_id, "status": status, "history": [{"status": s} for s in ("new", *history)]}


def interview(app_id: str, recommendation: str | None = None, decision: str | None = None, mode: str | None = "voice",
              accommodations: dict | None = None, ended_at: str = "2026-01-10T10:00:00+00:00") -> dict:
    return {"application_id": app_id, "ai_recommendation": recommendation, "answer_mode": mode,
            "accommodations": accommodations, "decision": {"decision": decision} if decision else None, "ended_at": ended_at}


# ── self-identification ──────────────────────────────────────────────────────

def test_the_form_asks_exactly_what_the_page_counts():
    asked = {q["id"]: [o["value"] for o in q["options"]] for q in fairness.SELF_ID_QUESTIONS}
    counted = {d["id"]: [key for key, _ in d["values"]] for d in adverse_impact.DIMENSIONS if d["source"] == "self_id"}
    assert asked == counted


def test_only_known_answers_are_kept():
    assert fairness.clean_self_id({"gender": "woman", "age_band": "25_34"}) == {"gender": "woman", "age_band": "25_34"}
    assert fairness.clean_self_id({"gender": "", "age_band": "prefer_not_to_say"}) == {}
    assert fairness.clean_self_id({"gender": "robot", "age_band": ["25_34"], "religion": "x"}) == {}
    assert fairness.clean_self_id("woman") == {} and fairness.clean_self_id(None) == {}
    assert fairness.save_self_id("app-1", {"gender": ""}) is False and doc_store.list_docs(fairness.SELF_ID) == []
    assert fairness.save_self_id("app-1", {"gender": "man"}) is True
    assert {k: v for k, v in fairness.self_ids()["app-1"].items() if k != "at"} == {"application_id": "app-1", "gender": "man"}
    fairness.delete_self_id("app-1")
    assert fairness.self_ids() == {}


# ── what each stage counts ───────────────────────────────────────────────────

def test_screening_and_overall_outcomes():
    assert fairness.screening_outcome(application("a", "new")) is None
    assert fairness.screening_outcome(application("a", "reviewing", ("reviewing",))) is None
    assert fairness.screening_outcome(application("a", "rejected", ("reviewing", "rejected"))) is False
    assert fairness.screening_outcome(application("a", "shortlisted", ("shortlisted",))) is True
    assert fairness.screening_outcome(application("a", "rejected", ("shortlisted", "interviewing", "rejected"))) is True
    assert fairness.screening_outcome(application("a", "interviewing")) is True            # scheduled straight away
    assert [fairness.overall_outcome(application("a", s)) for s in ("offer", "hired", "rejected", "interviewing")] == [
        True, True, False, None]


def test_interview_and_decision_outcomes():
    assert [fairness.interview_outcome(interview("a", r)) for r in ("Strong Hire", "Hire", "hold", "Reject", None)] == [
        True, True, False, False, None]
    assert [fairness.decision_outcome(interview("a", decision=d)) for d in ("advance", "hire", "reject", "hold", None)] == [
        True, True, False, None, None]
    assert fairness.interview_groups(interview("a", mode="typed", accommodations={"extra_time": 1.5})) == {
        "adjustments": "used", "answer_mode": "typed"}
    assert fairness.interview_groups(interview("a", mode=None)) == {"adjustments": "none"}   # an older interview: mode not recorded


def test_people_counts_each_application_once_by_its_latest_interview():
    apps = [application("a1", "hired", ("shortlisted", "interviewing", "hired")),
            application("a2", "rejected", ("rejected",)),
            application("a3", "withdrawn", ("shortlisted", "withdrawn")),
            application("a4", "interviewing", ("interviewing",), job_id="job-2")]
    interviews = [interview("a1", "Hold", "advance", ended_at="2026-01-05T10:00:00+00:00"),
                  interview("a1", "Hire", "hire", mode="typed", ended_at="2026-01-12T10:00:00+00:00"),
                  interview("a1", None, None, ended_at="2026-01-20T10:00:00+00:00"),        # scheduled, not held yet
                  interview("a3", "Hire", "hire"),
                  interview("a4", "Reject", "hold"),
                  {"application_id": None, "ai_recommendation": "Hire"}]                     # no application: not counted
    said = {"a1": {"gender": "woman", "age_band": "25_34"}, "a3": {"gender": "man"}}
    out = fairness.people(apps, interviews, said)
    assert len(out) == 3                                                                     # the withdrawn one is left out
    assert out[0] == {"groups": {"gender": "woman", "age_band": "25_34", "adjustments": "none", "answer_mode": "typed"},
                      "stages": {"screening": True, "interview": True, "decision": True, "overall": True}}
    assert out[1] == {"groups": {"gender": None, "age_band": None},
                      "stages": {"screening": False, "interview": None, "decision": None, "overall": False}}
    assert out[2]["stages"] == {"screening": True, "interview": False, "decision": None, "overall": None}
    assert len(fairness.people(apps, interviews, said, job_id="job-2")) == 1


def crowd() -> tuple[list[dict], list[dict], dict[str, dict]]:
    """Two jobs, 40 applications: women pass screening far less often than men."""
    apps, interviews, said = [], [], {}
    for n in range(40):
        woman, job = n % 2 == 0, "job-1" if n < 30 else "job-2"
        passed = (n % 10 < 2) if woman else (n % 10 < 9)
        apps.append(application(f"a{n}", "interviewing" if passed else "rejected",
                                ("shortlisted", "interviewing") if passed else ("rejected",), job_id=job))
        said[f"a{n}"] = {"gender": "woman" if woman else "man"}
        if passed:
            interviews.append(interview(f"a{n}", "Hire" if n % 3 else "Hold", mode="typed" if n % 4 == 1 else "voice"))
    return apps, interviews, said


JOBS = [{"id": "job-1", "title": "Backend engineer"}, {"id": "job-2", "title": "Analyst"}, {"id": "job-3", "title": "No applicants"}]


def test_report_for_all_jobs_shows_self_identified_groups():
    out = fairness.report(*crowd(), JOBS)
    assert (out["sample"], out["job_id"], out["people"], out["k"]) == (False, "", 40, 5)
    assert out["jobs"] == [{"id": "job-2", "title": "Analyst", "applications": 10},
                           {"id": "job-1", "title": "Backend engineer", "applications": 30}]
    assert out["self_id"] == {"applications": 40, "answered": 40}
    gender = next(d for d in out["dimensions"] if d["id"] == "gender")
    rows = {r["key"]: (r["entered"], r["passed"], r["verdict"]) for r in gender["stages"][0]["rows"]}
    assert rows == {"woman": (20, 4, "flag"), "man": (20, 16, "reference")}
    assert out["findings"][0]["dimension"] == "gender" and out["findings"][0]["verdict"] == "flag"


def test_report_for_one_job_keeps_self_identified_groups_pooled():
    out = fairness.report(*crowd(), JOBS, job_id="job-1")
    assert out["people"] == 30 and out["job_id"] == "job-1"
    by_id = {d["id"]: d for d in out["dimensions"]}
    for private in ("gender", "age_band"):
        assert by_id[private]["stages"] == [] and by_id[private]["status"] == fairness.POOLED_ONLY
    assert by_id["answer_mode"]["stages"] and by_id["adjustments"]["stages"]
    assert all(f["dimension"] in ("answer_mode", "adjustments") for f in out["findings"])
    assert out["self_id"] == {"applications": 40, "answered": 40}                           # always for all jobs together
    text = json.dumps(out)
    assert "Women" not in text and "woman" not in text                                      # no self-identified group for one job


def test_sample_report_is_marked_and_shows_each_reading():
    out = fairness.sample_report()
    assert out["sample"] is True and out["people"] == adverse_impact.SAMPLE_SIZE and out["jobs"] == []
    assert out["self_id"]["applications"] == 240 and 200 < out["self_id"]["answered"] <= 240
    assert [f["verdict"] for f in out["findings"]] == ["flag", "review", "review", "review"]


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_the_page_is_for_hiring_managers_and_admins(client):
    manager, recruiter = _login(client, "manager@talentops.local"), _login(client, "recruiter@talentops.local")
    assert client.get("/api/fairness/adverse-impact").status_code == 401
    assert client.get("/api/fairness/adverse-impact", headers=recruiter).status_code == 403
    assert client.get("/api/fairness/adverse-impact", headers=_login(client, "admin@talentops.local")).status_code == 200
    empty = client.get("/api/fairness/adverse-impact", headers=manager).json()
    assert (empty["sample"], empty["people"], empty["findings"], empty["jobs"]) == (False, 0, [], [])
    assert empty["self_id"] == {"applications": 0, "answered": 0}
    assert all(t["rows"] == [] for d in empty["dimensions"] for t in d["stages"])
    assert client.get("/api/fairness/adverse-impact?job_id=nope", headers=manager).status_code == 404
    sample = client.get("/api/fairness/adverse-impact?sample=true", headers=manager).json()
    assert sample["sample"] is True and sample["findings"][0]["verdict"] == "flag"
    assert client.get("/api/fairness/adverse-impact?k=1", headers=manager).json()["k"] == 5   # the caller cannot lower k
    assert client.get("/api/fairness/heatmap?role_id=x", headers=manager).status_code == 404  # the old lens is gone


def test_an_application_keeps_self_identification_apart(client, monkeypatch):
    from app.api.routes import jobs
    from app.services import resume_ingest

    async def ingest(raw, file_name, overrides=None):
        return {"candidate_id": "cand-1", "skills": ["python"]}

    async def no_screening(app_id):
        return None
    monkeypatch.setattr(resume_ingest, "ingest_resume", ingest)
    monkeypatch.setattr(jobs, "_screen", no_screening)
    store.insert("jobs", {"id": "job-1", "slug": "backend-engineer", "title": "Backend engineer", "status": "published"})

    public = client.get("/api/public/jobs/backend-engineer").json()
    assert [q["id"] for q in public["self_id_questions"]] == ["gender", "age_band"]

    def apply(email, **extra):
        return client.post("/api/public/jobs/backend-engineer/apply", json={
            "name": "Test Applicant", "email": email, "consent": True,
            "resume": {"file_name": "cv.txt", "content": "Python developer\nBuilt payment APIs"}, **extra})
    assert apply("one@example.com", self_id={"gender": "woman", "age_band": "25_34", "religion": "x"}).status_code == 200
    assert apply("two@example.com").status_code == 200                                       # the questions are optional
    assert apply("three@example.com", self_id={"gender": "", "age_band": "nonsense"}).status_code == 200

    apps = {a["email"]: a for a in store.all_items("applications")}
    assert len(apps) == 3
    stored = fairness.self_ids()
    assert list(stored) == [apps["one@example.com"]["id"]]                                   # nothing stored for no answer
    assert {k: v for k, v in stored[apps["one@example.com"]["id"]].items() if k not in ("at", "application_id")} == {
        "gender": "woman", "age_band": "25_34"}
    # Nowhere the hiring team reads an application from carries the answers.
    recruiter, manager = _login(client, "recruiter@talentops.local"), _login(client, "manager@talentops.local")
    one = apps["one@example.com"]["id"]
    for text in (json.dumps(store.all_items("applications")),
                 client.get("/api/applications", headers=recruiter).text,
                 client.get(f"/api/applications/{one}", headers=recruiter).text,
                 client.get("/api/applications", headers=manager).text):
        assert "woman" not in text and "25_34" not in text and "self_id" not in text
    view = client.get("/api/fairness/adverse-impact", headers=manager).json()
    assert view["self_id"] == {"applications": 3, "answered": 1}
    assert "woman" not in json.dumps(view) and all(t["rows"] == [] for d in view["dimensions"] for t in d["stages"])
