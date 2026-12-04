"""Interview kits: validation, fingerprints, the draft → approve cycle and interview plans."""
from __future__ import annotations

import pytest

from app.services import interview_kits as kits

RECRUITER = {"email": "r@example.com", "name": "Riley", "role": "recruiter"}
MANAGER = {"email": "m@example.com", "name": "Morgan", "role": "hiring_manager"}
ANCHORS = {"1": "No evidence at all.", "2": "Partial, with gaps.", "3": "Meets the bar.", "4": "Clearly exceeds it."}


def _kit(n_questions: int = 4) -> dict:
    questions = [{"text": f"Tell me about a backend system you built, number {i}.", "competencies": ["API design"]}
                 for i in range(1, n_questions)]
    questions.append({"text": "Pick the project on your resume that best shows teamwork.", "competencies": ["teamwork"],
                      "kind": "resume"})
    return {
        "competencies": [
            {"name": "API design", "weight": 3, "must_have": True, "anchors": ANCHORS},
            {"name": "Teamwork", "weight": 1, "anchors": ANCHORS},
        ],
        "questions": questions,
    }


def test_normalize_cleans_weights_ids_and_lists():
    data = _kit()
    data["questions"][0]["good_answer"] = "- Names a real system\n2. Explains trade-offs\n• Mentions 2+ examples"
    content, warnings = kits.normalize(data)
    weights = {c["id"]: c["weight"] for c in content["competencies"]}
    assert weights == {"api_design": 0.75, "teamwork": 0.25}
    assert [q["id"] for q in content["questions"]] == ["q1", "q2", "q3", "q4"]
    assert content["questions"][0]["competency_ids"] == ["api_design"]
    assert content["questions"][0]["good_answer"] == ["Names a real system", "Explains trade-offs", "Mentions 2+ examples"]
    assert content["settings"] == {"max_follow_ups": 2}
    assert warnings == []


def test_competency_added_in_the_editor_gets_a_real_id_and_keeps_its_questions():
    data = _kit()
    data["competencies"].append({"id": "tmp_k3x9", "name": "Incident response", "anchors": ANCHORS})
    data["questions"][0]["competency_ids"] = ["tmp_k3x9"]
    content, _ = kits.normalize(data)
    assert content["competencies"][-1]["id"] == "incident_response"
    assert content["questions"][0]["competency_ids"] == ["incident_response"]


def test_missing_anchor_is_rejected():
    data = _kit()
    data["competencies"][0]["anchors"] = {**ANCHORS, "3": ""}
    with pytest.raises(kits.KitError, match="rating level"):
        kits.normalize(data)


def test_question_without_known_competency_is_rejected():
    data = _kit()
    data["questions"][0]["competencies"] = ["Underwater basket weaving"]
    with pytest.raises(kits.KitError, match="isn't linked"):
        kits.normalize(data)


def test_only_one_resume_question():
    data = _kit()
    data["questions"][0]["kind"] = "resume"
    with pytest.raises(kits.KitError, match="resume-based"):
        kits.normalize(data)


def test_uncovered_competency_is_a_warning():
    data = _kit()
    data["questions"] = [q for q in data["questions"] if q.get("kind") != "resume"]
    _, warnings = kits.normalize(data)
    assert any("Teamwork" in w for w in warnings)


def test_fingerprint_is_stable_and_content_sensitive():
    content, _ = kits.normalize(_kit())
    reordered = {"settings": content["settings"], "questions": content["questions"], "competencies": content["competencies"]}
    assert kits.content_hash(content) == kits.content_hash(reordered)
    changed = kits.normalize({**_kit(), "settings": {"max_follow_ups": 1}})[0]
    assert kits.content_hash(changed) != kits.content_hash(content)


def test_draft_approve_and_new_version_keeps_old_approval_for_interviews():
    kit, _ = kits.save_draft("job-1", _kit(), RECRUITER, origin="ai")
    assert (kit["version"], kit["status"]) == (1, "draft")
    assert kits.approved_copy("job-1") is None

    approved = kits.approve("job-1", MANAGER, expected_hash=kit["content_hash"])
    assert approved["status"] == "approved" and approved["approved_by"]["name"] == "Morgan"
    v1 = kits.approved_copy("job-1")
    assert v1["version"] == 1 and v1["hash"] == approved["approved_hash"]

    edited = _kit()
    edited["settings"] = {"max_follow_ups": 1}
    kit, _ = kits.save_draft("job-1", edited, RECRUITER)
    assert (kit["version"], kit["status"], kit["edited"]) == (2, "draft", True)
    assert kits.approved_copy("job-1")["hash"] == v1["hash"]          # interviews still use v1

    with pytest.raises(kits.KitError, match="changed"):
        kits.approve("job-1", MANAGER, expected_hash="stale")
    v2 = kits.approve("job-1", MANAGER, expected_hash=kit["content_hash"])
    assert kits.approved_copy("job-1")["version"] == 2
    assert [a["version"] for a in v2["approvals"]] == [1, 2]


def test_editing_back_to_the_approved_content_restores_approval():
    kit, _ = kits.save_draft("job-2", _kit(), RECRUITER, origin="general")
    kits.approve("job-2", MANAGER)
    kits.save_draft("job-2", {**_kit(), "settings": {"max_follow_ups": 0}}, RECRUITER)
    back, _ = kits.save_draft("job-2", _kit(), RECRUITER)
    assert (back["status"], back["version"]) == ("approved", 1)


def test_who_can_approve():
    with_manager = {"hiring_manager": {"email": "m@example.com", "name": "Morgan"}}
    assert kits.can_approve(MANAGER, with_manager)
    assert not kits.can_approve(RECRUITER, with_manager)
    assert kits.can_approve(RECRUITER, {"hiring_manager": None})
    assert kits.can_approve({"role": "admin"}, with_manager)


def test_plan_fits_the_time_and_keeps_must_haves_and_resume_question():
    data = _kit(8)
    data["competencies"].append({"name": "Testing", "must_have": True, "anchors": ANCHORS})
    data["questions"][5]["competencies"] = ["Testing"]
    content, _ = kits.normalize(data)
    plan = kits.plan_questions(content, duration_minutes=15)          # room for 3 questions
    qids = [p["qid"] for p in plan]
    assert len(plan) == 3
    assert "q8" in qids                                               # the resume question
    assert "q6" in qids                                               # the only "Testing" (must-have) question
    assert qids == sorted(qids, key=lambda q: int(q[1:]))             # kit order preserved
    assert len(kits.plan_questions(content, duration_minutes=60)) == 8


def test_general_kit_is_valid_and_mentions_the_role():
    copy = kits.general_copy("Data Analyst")
    assert copy["origin"] == "general" and len(copy["hash"]) == 64
    assert any("Data Analyst" in q["text"] for q in copy["questions"])
    assert sum(1 for q in copy["questions"] if q["kind"] == "resume") == 1
