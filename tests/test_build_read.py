"""Build item 17: the Read stage (the task's code, read-only and without AI) and the Build stage (a feature
ticket, a short plan, the code and a test), end to end on the local runner, and what they add to the
evidence: the feature's acceptance tests, how strong the candidate's own tests are against bugs seeded
into the reference solution, new lint warnings, and code reading rated from the Read answers."""
from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.agents import evaluator_v2, judges, probe_planner
from app.config import settings
from app.main import app
from app.rooms import integrity
from app.rooms import interview_engine as engine
from app.services import scoring
from app.services import interview_kits as kits
from app.services.database import db
from app.workspace import controller, grading, tasks

ROOM = "room-build-1"
T = "py-fastapi-orders"
FEATURE = "order-cancellation"
PASSWORD = "Test-only-password-123"
PLAN = ("1. Add POST /orders/{id}/cancel in shop/api.py\n2. Refund the whole balance through shop/refunds.py\n"
        "3. Test cancelling, retrying and a refunded order")
# A candidate whose own tests check every rule of the ticket: the same checks as the acceptance tests.
MY_TESTS = (tasks.TASKS_DIR / T / "tests" / "acceptance" / "test_acceptance_cancel.py").read_text().split("\n", 1)[1]
T0 = 1_796_000_000_000


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def local_runner(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "WORKSPACE_DIR", str(tmp_path / "workspaces"))
    monkeypatch.setattr(settings, "VERCEL_SANDBOX_TOKEN", "")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.setattr(controller, "MIN_SUBMIT_INTERVAL_S", 0)
    monkeypatch.setattr(controller, "MIN_TEST_INTERVAL_S", 0)


@pytest.fixture
def interviewer(monkeypatch):
    """Moves on after every answer, and records what each decision was given."""
    calls: list[dict] = []

    async def kit_turn(**kwargs):
        calls.append(kwargs)
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Thanks.", "follow_up": ""}

    async def no_audio(text):
        return {}

    async def same(template, resume, role):
        return template
    monkeypatch.setattr("app.agents.interviewer.kit_turn", kit_turn)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same)
    monkeypatch.setattr(engine, "_speech", no_audio)
    return calls


@pytest.fixture
def no_planner(monkeypatch):
    """The planning model is down: Defend plans its questions in plain code."""
    async def down(messages):
        raise RuntimeError("no planning model in tests")
    monkeypatch.setattr(probe_planner, "_complete", down)


@pytest.fixture
def client():
    auth._invalidate_cache()
    with TestClient(app) as c:
        yield c
    auth._invalidate_cache()


def _login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _room(template: str = "standard_60") -> dict:
    kit = kits.general_copy("Backend Engineer")
    row = {"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1", "room_url": "", "status": "SCHEDULED",
           "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "candidate_name": "Asha Rao",
                        "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 60, "kit": kit,
                        "template": template, "task_id": T}}
    db._in_memory["interview_rooms"] = [row]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API."}]
    return row


def _build_the_feature(client, url, headers):
    """Make the feature's reference changes in the workspace, as a candidate who built it would."""
    for e in tasks.feature(T, FEATURE)["reference"]:
        current = client.get(f"{url}/file", params={"path": e["file"]}, headers=headers).json()["result"]["content"]
        assert current.count(e["find"]) == 1
        client.put(f"{url}/file", headers=headers, json={"path": e["file"], "content": current.replace(e["find"], e["replace"])})


# ── an interview: Talk → Read → Fix → Build → Defend ─────────────────────────

def test_standard_60_reads_the_code_fixes_a_bug_builds_the_feature_and_defends_it(interviewer, no_planner):
    _room()
    r = run(engine.start(ROOM, consented=True))
    while r["status"] == "active" and r["stage"]["type"] == "talk":
        r = run(engine.answer(ROOM, r["turn"], "An answer with a concrete example of my own work."))

    # Read: the code the Fix stage will hold, bugs and all, read-only and without AI.
    assert r["stage"]["type"] == "read" and r["stage"]["ai_policy"] == "off" and "workspace" not in r
    files = r["read"]["files"]
    assert "subtotal > BULK" in files["shop/pricing.py"] and "tests/test_orders.py" in files
    assert not any(p.startswith((tasks.HIDDEN_DIR, tasks.ACCEPTANCE_DIR)) for p in files)
    first, second = tasks.read_questions(T)[:2]
    assert r["question"]["text"].endswith(first["text"])
    assert "looks_for" not in json.dumps(r) and first["looks_for"][0] not in json.dumps(r)     # staff only
    staff = run(engine.monitor(ROOM))["session"]["read"]
    assert staff["active"] and staff["index"] == 0 and [q["id"] for q in staff["questions"]] == [first["id"], second["id"]]
    assert staff["questions"][0]["looks_for"] == first["looks_for"] and staff["questions"][0]["files"] == first["files"]

    r = run(engine.answer(ROOM, r["turn"], "The API checks the order, then pricing applies the bulk discount."))
    assert r["stage"]["type"] == "read" and r["question"]["text"].endswith(second["text"]) and r["read"]["files"] == files
    decided = [c for c in interviewer if c.get("stage") == "read"]
    assert decided[0]["current"]["facts"].startswith(f"FILE {first['files'][0]}\n")   # it judges against the code itself
    r = run(engine.answer(ROOM, r["turn"], "Refunds go through the store, and the summary is cached."))
    staff = run(engine.monitor(ROOM))["session"]["read"]
    assert not staff["active"] and [q["answers"] for q in staff["questions"]] == [1, 1]

    # Fix: ticket 1, then on to the feature.
    assert r["stage"]["type"] == "fix" and r["workspace"]["token"]
    client, headers, url = TestClient(app), {"X-Workspace-Token": r["workspace"]["token"]}, f"/api/rooms/{ROOM}/workspace"
    source = client.get(f"{url}/file", params={"path": "shop/pricing.py"}, headers=headers).json()["result"]["content"]
    client.put(f"{url}/file", headers=headers, json={"path": "shop/pricing.py", "content": source.replace("subtotal > BULK", "subtotal >= BULK")})
    assert client.post(f"{url}/submit", headers=headers).json()["result"]["fixed"]
    assert client.post(f"{url}/plan", headers=headers, json={"text": PLAN}).status_code == 409   # no feature yet
    moved = client.post(f"{url}/done", headers=headers).json()
    assert not moved["stage_ended"] and moved["view"]["stage"]["type"] == "build"
    assert [t["status"] for t in moved["view"]["tickets"]] == ["done", "skipped", "not_reached"]
    feature = moved["view"]["feature"]
    assert (feature["status"], feature["title"], feature["plan"], feature["plans"]) == (
        "active", tasks.feature_ticket(T, FEATURE)["title"], None, 0)
    blob = json.dumps(moved)
    assert not any(name in blob for name in tasks.feature(T, FEATURE)["acceptance_tests"]) and FEATURE not in blob
    assert moved["view"]["assistant"]["kind"] == "feature"

    # Build: a plan before the check, then the code and a test of their own.
    early = client.post(f"{url}/submit", headers=headers)
    assert early.status_code == 409 and "plan" in early.text.lower()
    assert client.post(f"{url}/plan", headers=headers, json={"text": "do it"}).status_code == 422
    planned = client.post(f"{url}/plan", headers=headers, json={"text": PLAN}).json()
    assert (planned["view"]["feature"]["plan"], planned["view"]["feature"]["plans"]) == (PLAN, 1)
    _build_the_feature(client, url, headers)
    client.put(f"{url}/file", headers=headers, json={"path": "tests/test_cancel.py", "content": MY_TESTS})
    mine = [t for t in client.post(f"{url}/tests", headers=headers).json()["result"]["tests"] if t["module"] == "tests.test_cancel"]
    assert len(mine) == 5 and all(t["passed"] for t in mine)
    done = client.post(f"{url}/submit", headers=headers).json()
    assert done["result"]["accepted"] and done["result"]["message"] == "The feature works: every check passes."
    assert done["stage_ended"] and done["view"]["closed"] and done["view"]["feature"]["status"] == "done"
    assert set(done["result"]) == {"accepted", "feature", "checks", "of", "message"}           # never which checks

    # Observers and reviewers: the feature, every version of the plan, and both coding stages in the replay.
    session = db._in_memory["interview_rooms"][0]["metadata"]["session"]
    staff_fix = run(engine.monitor(ROOM))["session"]["fix"]
    assert staff_fix["feature"]["id"] == FEATURE and [p["text"] for p in staff_fix["feature"]["plan_history"]] == [PLAN]
    manager = _login(client, "manager@talentops.local")
    replay = client.get(f"/api/rooms/{ROOM}/replay", headers=manager).json()
    assert replay["stage"]["types"] == ["fix", "build"] and replay["feature"]["title"] == feature["title"]
    assert replay["stage"]["started_at"] == controller.fix_stage(session["stages"])["started_at"]
    plan_event = next(e for e in replay["events"] if e["type"] == "plan")
    assert (plan_event["text"], plan_event["feature"]) == (PLAN, feature["n"])
    checks = [e for e in replay["events"] if e["type"] == "submit" and e.get("feature") is not None]
    assert [(e["accepted"], e["started"], e["regressions"]) for e in checks] == [(True, True, 0)]
    ended = {(e["stage"], e["event"]) for e in replay["stage"]["log"]}
    assert {("fix", "stage_ended"), ("build", "stage_ended")} <= ended
    worked = client.get(f"/api/rooms/{ROOM}/replay", params={"summary": "true"}, headers=manager).json()["behavior"]
    assert (worked["feature"]["accepted"], worked["feature"]["plans"], worked["feature"]["submits"]) == (True, 1, 1)
    assert worked["feature"]["first_plan_ms"] >= worked["feature"]["opened_ms"]
    assert (worked["testing"]["submits"], worked["testing"]["feature_submits"]) == (1, 1)

    # The final grading: the feature, how strong their tests are, and lint.
    g = run(grading.grade(session["fix"], session["stages"]))
    assert (g["feature"]["state"], g["feature"]["submitted"], g["feature"]["plan"]) == ("accepted", True, PLAN)
    assert g["feature"]["tests_passed"] == g["feature"]["tests_total"] == 5 and g["submissions"] == 1
    proven = [m["id"] for m in tasks.feature_proof(T, FEATURE)["mutants"] if m.get("ok")]
    s = g["test_strength"]
    assert s["checked"] and s["valid"] == 5 and s["mutants_caught"] == len(proven) >= 3
    assert [b["ticket"] for b in s["bugs"] if b["kind"] == "bug"] == [1, 2]            # the tickets they reached
    assert all(b["by"] for b in s["bugs"] if b["caught"])
    assert g["lint"]["checked"] and g["lint"]["count"] == 0 and g["lint"]["files"] >= 2
    assert scoring.measure_building(g)["rating"] == 4.0
    assert scoring.measure_testing(g)["rating"] == 4.0                                  # strong tests, no person needed

    # Defend: the questions planned from the record include the feature they built.
    after = client.post(f"/api/rooms/{ROOM}/session/continue").json()
    assert after["stage"]["type"] == "defend"
    probes = run(engine.monitor(ROOM))["session"]["defend"]["probes"]
    built = next(p for p in probes if p["kind"] == "build")
    assert "F1" in [c["id"] if isinstance(c, dict) else c for c in built["cites"]] and "building" in built["competencies"]
    assert run(engine.end(ROOM))["status"] == "ended"


# ── staff practice: the feature on its own ───────────────────────────────────

def test_staff_can_practise_the_feature_on_its_own(client):
    manager = _login(client, "manager@talentops.local")
    listing = client.get("/api/tasks", headers=manager).json()
    task = next(x for x in listing["tasks"] if x["id"] == T)                        # the bank has several tasks
    assert [f["id"] for f in task["features"] if f["validated"]] == [FEATURE]

    opened = client.post(f"/api/tasks/{T}/practice", headers=manager, json={"stage": "build"}).json()
    pid, view = opened["id"], opened["view"]
    assert view["stage"]["type"] == "build" and view["tickets"] == [] and view["feature"]["status"] == "active"
    assert client.post(f"/api/practice/{pid}/submit", headers=manager).status_code == 409     # a plan first
    assert client.post(f"/api/practice/{pid}/plan", headers=manager, json={"text": PLAN}).json()["view"]["feature"]["plan"] == PLAN
    revised = client.post(f"/api/practice/{pid}/plan", headers=manager, json={"text": PLAN + "\n4. Check the order summary"}).json()
    assert revised["view"]["feature"]["plans"] == 2
    again = client.post(f"/api/tasks/{T}/practice", headers=manager, json={"stage": "build"}).json()
    assert again["id"] == pid and again["view"]["feature"]["plans"] == 2                         # reopening resumes
    tickets = client.post(f"/api/tasks/{T}/practice", headers=manager, json={"stage": "fix"}).json()
    assert tickets["view"]["feature"] is None and [t["status"] for t in tickets["view"]["tickets"]] == ["active", "locked", "locked"]
    assert client.post(f"/api/tasks/{T}/practice", headers=manager, json={"stage": "deploy"}).status_code == 422
    assert client.delete(f"/api/practice/{pid}", headers=manager).json() == {"ok": True}


# ── the measures ─────────────────────────────────────────────────────────────

def _graded(state="accepted", plan=PLAN, lint=0, ran=True, submitted=True, passed=5, **extra):
    return {"status": "graded", "ran": ran, "started": ran, "work_stages": ["fix", "build"],
            "feature": {"state": state, "plan": plan, "plans": 1 if plan else 0, "submitted": submitted, "submissions": 1,
                        "title": "Order cancellation", "ticket_title": "Customers can cancel an order",
                        "tests_passed": passed if ran else None, "tests_total": 5},
            "lint": {"checked": True, "files": 2, "count": lint,
                     "new": [{"path": "shop/api.py", "kind": "UnusedImport", "message": "'os' imported but unused"}] * lint},
            **extra}


def test_building_is_measured_from_the_feature_its_plan_and_lint():
    assert scoring.measure_building(_graded())["rating"] == 4.0
    assert scoring.measure_building(_graded(plan=None))["rating"] == 3.0                     # no plan
    facts = scoring.measure_building(_graded(lint=1))
    assert facts["rating"] == 3.0 and "shop/api.py: 'os' imported but unused" in " ".join(facts["facts"])
    assert scoring.measure_building(_graded(state="partly", submitted=False, passed=2))["rating"] == 2.0
    assert scoring.measure_building(_graded(state="not_built", submitted=False, passed=0))["rating"] == 1.0
    assert scoring.measure_building(_graded(ran=False))["rating"] == 3.0       # accepted when submitted; final code didn't start
    assert scoring.measure_building({"status": "graded", "ran": True})["rating"] == 1.0
    alone = _graded(work_stages=["build"], regression_count=1, regressions=["test_refund_summary"])
    assert scoring.measure_building(alone)["rating"] == 3.0                    # without a Fix stage, breaking a test costs here


def test_testing_reaches_4_when_their_tests_catch_most_seeded_bugs():
    g = {"status": "graded", "ran": True, "test_runs": 2,
         "own_tests": {"files": ["tests/test_cancel.py"], "total": 5, "passed": 5, "reproducing": [], "checked": True}}
    strong = {"checked": True, "valid": 5, "invalid": 0, "seeded": 5, "caught": 4, "score": 0.8, "mutants_caught": 3,
              "bugs_caught": 1, "bugs": []}
    assert scoring.measure_testing({**g, "test_strength": strong})["rating"] == 4.0
    weak = {**strong, "caught": 1, "score": 0.2, "mutants_caught": 1, "bugs_caught": 0}
    assert scoring.measure_testing({**g, "test_strength": weak})["rating"] == 3.0            # it checks the feature
    few = {**strong, "seeded": scoring.MIN_SEEDED - 1, "caught": scoring.MIN_SEEDED - 1, "score": 1.0}
    assert scoring.measure_testing({**g, "test_strength": few})["rating"] == 3.0             # too few to call strong
    none = {**weak, "caught": 0, "score": 0.0, "mutants_caught": 0}
    assert scoring.measure_testing({**g, "test_strength": none})["rating"] == 2.0


def test_code_reading_blends_the_read_and_defend_answers():
    read = {"rating": 3.0, "confidence": "high", "spread": 0, "votes": [{"rating": 3}], "evidence": [], "rationale": "Traced it."}
    defend = {"rating": 2.0, "confidence": "medium", "spread": 1, "votes": [{"rating": 2}], "evidence": [], "rationale": "Vague."}
    both = scoring.judged_only(defend, read)
    assert (both["basis"], both["confidence"], both["parts"]) == ("read+defend", "medium", {"read": 3.0, "defend": 2.0})
    assert both["rating"] == scoring.READ_SHARE * 3.0 + (1 - scoring.READ_SHARE) * 2.0 and both["defend_rationale"] == "Vague."
    assert (scoring.judged_only(None, read)["basis"], scoring.judged_only(None, read)["rating"]) == ("read", 3.0)
    unrated = scoring.judged_only({"rating": None, "confidence": "none"}, read)
    assert unrated["basis"] == "read" and "no verifiable evidence" in unrated["defend_rationale"]
    assert scoring.judged_only(defend, None)["basis"] == "defend"


def test_the_read_answers_are_rated_by_their_own_judges_against_the_code(monkeypatch):
    calls = []

    def rated(competencies, rating, turn):
        return {c["id"]: {"rating": rating, "rationale": f"rated {rating}",
                          "evidence": [{"id": f"T{turn}:0-10", "turn": turn, "quote": "q"}, {"id": f"T{turn}:11-20", "turn": turn, "quote": "r"}]}
                for c in competencies}

    async def run_judge(model, *, role_title, competencies, answers):
        calls.append(("kit", [a["turn"] for a in answers]))
        return {"judge": model, "model": model, "status": "ok", "ratings": rated(competencies, 3, answers[0]["turn"]), "dropped": 0}

    async def run_read_judge(model, *, role_title, competencies, answers, record):
        calls.append(("read", [c["id"] for c in competencies], [a["turn"] for a in answers], record))
        return {"judge": model, "model": model, "status": "ok", "ratings": rated(competencies, 4, answers[0]["turn"]), "dropped": 0}

    async def write_summary(model, **kwargs):
        return {"summary": "Summary.", "strengths": [], "concerns": []}
    monkeypatch.setattr(judges, "run_judge", run_judge)
    monkeypatch.setattr(judges, "run_read_judge", run_read_judge)
    monkeypatch.setattr(judges, "write_summary", write_summary)
    monkeypatch.setattr(settings, "JUDGE_MODELS", "m1,m2,m3")

    kit = kits.general_copy("Backend Engineer")
    plan = kits.plan_questions(kit, 20)
    first = tasks.read_questions(T)[0]
    g = {"status": "graded", "ran": True, "started": True, "test_runs": 1, "regression_count": 0, "regressions": [],
         "work_stages": ["fix"], "task_id": T, "version": grading.VERSION,
         "tickets": [{"n": 1, "difficulty": 1, "state": "fixed", "submitted": True, "tests_passed": 2, "tests_total": 2}],
         "own_tests": {"files": [], "total": 0, "passed": 0, "reproducing": [], "checked": None}}
    session = {"plan": plan, "assessments": [],
               "history": [{"question": plan[0]["text"], "answer": "I fixed a slow refund endpoint with an index.",
                            "qid": plan[0]["qid"], "kit_q": 1, "kind": "question"},
                           {"question": first["text"], "answer": "The API checks the order, then pricing applies the discount.",
                            "stage": "read", "read_q": first["id"], "kind": "read"}],
               "read": {"task_id": T, "questions": [first["id"]], "index": 0, "bugs": ["bulk-discount-threshold"]},
               "fix": {"task_id": T, "closed": True, "grading": g, "tickets": []}}
    out = run(evaluator_v2.evaluate(role_title="Backend Engineer", session=session, turns=None, kit=kit,
                                    rubric={"competencies": [{"competency_id": c["id"], "name": c["name"], "weight": c["weight"],
                                                              "must_have": c["must_have"], "anchors": c["anchors"]}
                                                             for c in kit["competencies"]]}))
    assert [c[1] for c in calls if c[0] == "kit"] == [[1]] * 3                      # the kit judges see Talk only
    read_call = next(c for c in calls if c[0] == "read")
    assert read_call[1] == ["code_reading"] and read_call[2] == [2]
    assert f"QUESTION {first['id']}" in read_call[3] and first["looks_for"][0] in read_call[3]
    assert f"FILE {first['files'][0]}" in read_call[3] and "subtotal > BULK" in read_call[3]   # the code they read, bugs and all
    rows = {d["competency_id"]: d for d in out["detailed_competencies"]}
    reading = rows["task.code_reading"]
    assert (reading["rating"], reading["basis"], reading["source"]) == (4.0, "read", "coding")
    v2 = out["scorecard"]["v2"]
    assert [(q["id"], q["turns"]) for q in v2["read"]["questions"]] == [(first["id"], [2])]
    assert [j["status"] for j in v2["read"]["judges"]] == ["ok"] * 3 and "read_share" not in v2["rules"]


def test_lint_counts_only_the_warnings_their_changes_added():
    start = {"shop/a.py": "import os\n\n\ndef f():\n    return 1\n", "README.md": "x"}
    final = {"shop/a.py": "import os\nimport sys\n\n\ndef f():\n    return missing\n", "shop/b.py": "X = 1\n", "README.md": "y"}
    out = grading.lint(final, start)
    assert (out["checked"], out["files"], out["count"]) == (True, 2, 2)                  # the old unused import doesn't count
    assert sorted(w["message"] for w in out["new"]) == ["'sys' imported but unused", "undefined name 'missing'"]
    assert grading.lint(start, start) == {"checked": True, "files": 0, "count": 0, "new": []}
    broken = grading.lint({"shop/a.py": "def f(:\n"}, start)
    assert broken["count"] == 1 and broken["new"][0]["kind"] == "SyntaxError"


def test_the_feature_reads_as_a_fact_for_the_planner():
    assert probe_planner._feature_state("done", [{"accepted": True}]) == "accepted: every check passed"
    assert probe_planner._feature_state("timed_out", [{"accepted": False, "checks": 3, "of": 5}] * 2) == (
        "submitted 2 times; the last check said 3 of 5 checks passed, and the stage's time ran out")
    assert probe_planner._feature_state("skipped", []) == "never submitted, and the coding stage ended while it was open"


def test_time_away_while_building_is_flagged_in_the_build_stage():
    def iso(ms):
        return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat()
    spans = [("talk", 0, 600), ("fix", 600, 1500), ("build", 1500, 2300), ("defend", 2300, 2600)]
    flow = {"stages": [{"id": typ, "type": typ, "label": typ.capitalize(), "started_at": iso(T0 + a * 1000),
                        "ended_at": iso(T0 + b * 1000)} for typ, a, b in spans]}
    room = [{"type": "focus", "state": "hidden", "at_ms": T0 + 1_600_000}, {"type": "focus", "state": "visible", "at_ms": T0 + 1_645_000}]
    flags = {f["id"]: f for f in integrity.build(flow=flow, transcript=[], room_events=room, end_ms=T0 + 2_600_000)["flags"]}
    assert set(flags) == {"away-build"} and flags["away-build"]["stage"] == "build"
    assert flags["away-build"]["severity"] == "medium" and "turn" not in flags["away-build"]["items"][0]   # a coding stage
