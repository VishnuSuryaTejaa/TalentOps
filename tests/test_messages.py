"""Two-way messages, reports from the interview room, ratings and staff feedback (app/services/threads.py,
app/api/routes/messages.py)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import threads
from app.services import hiring_store as store
from app.services.database import db

PASSWORD = "Test-only-password-123"
ROOM = "room-m1"


@pytest.fixture(autouse=True)
def fresh_limits():
    for limiter in (threads.CONTACT_LIMIT, threads.REPLY_LIMIT, threads.ROOM_LIMIT, threads.FEEDBACK_LIMIT):
        limiter.hits.clear()
    yield


@pytest.fixture
def client():
    return TestClient(app)


def _login(client, who):
    r = client.post("/api/auth/login", json={"email": f"{who}@talentops.local", "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _token(link: str) -> str:
    assert link.startswith("/messages/")
    return link.removeprefix("/messages/")


def _job_and_application(status="reviewing"):
    store.insert("jobs", {"id": "job-1", "slug": "backend-engineer", "title": "Backend engineer", "status": "published"})
    return store.insert("applications", {
        "id": "app-0a1b2c3d4e5f", "job_id": "job-1", "candidate_id": "cand-1", "name": "Asha Rao",
        "email": "asha@example.com", "status": status, "history": [], "communications": [],
        "created_at": "2026-12-01T10:00:00+00:00"})


def _room(application_id=None, turn=3):
    meta = {"candidate_name": "Asha Rao", "candidate_email": "asha@example.com", "role_title": "Backend engineer",
            "session": {"turn": turn, "stages": {"index": 0, "stages": [
                {"id": "s0", "type": "talk", "label": "Talk", "candidate_label": "Conversation"}]}}}
    if application_id:
        meta["application_id"] = application_id
    db._in_memory["interview_rooms"] = [{"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-1",
                                         "status": "IN_PROGRESS", "metadata": meta}]


# ── private links ────────────────────────────────────────────────────────────

def test_a_private_link_opens_only_its_own_thread():
    token = threads.token_for("tc-0123456789ab")
    assert threads.thread_from_token(token) == "tc-0123456789ab"
    thread_id, sig = token.split(".")
    assert threads.thread_from_token(f"tc-0123456789ac.{sig}") is None             # someone else's id
    assert threads.thread_from_token(f"{thread_id}.{sig[:-1]}x" if sig[-1] != "x" else f"{thread_id}.{sig[:-1]}y") is None
    for bad in ("", "tc-0123456789ab", "zz-0123456789ab." + sig, "../../etc/passwd", token + ".x"):
        assert threads.thread_from_token(bad) is None


# ── contact form ─────────────────────────────────────────────────────────────

def test_contact_form_checks_its_input_and_ignores_bots(client):
    send = lambda **kw: client.post("/api/public/contact", json={  # noqa: E731
        "name": "Sam Lee", "email": "sam@example.com", "topic": "question", "text": "Is the role remote?", **kw})
    assert send(website="https://spam.example").json() == {"status": "received"}
    assert threads.all_threads() == []                                              # the bot stored nothing
    assert send(name="S").status_code == 422
    assert send(email="not-an-email").status_code == 422
    assert send(text=" ").status_code == 422
    assert "too long" in send(text="x" * (threads.MAX_TEXT + 1)).json()["detail"]
    ok = send(topic="made-up").json()
    assert ok["status"] == "received" and ok["email_status"] == "not_configured"
    thread = threads.get(threads.thread_from_token(_token(ok["link"])))
    assert (thread["kind"], thread["topic"], thread["status"], thread["from"]["type"]) == ("candidate", "other", "open", "visitor")
    for _ in range(4):
        assert send().status_code == 200
    assert send().status_code == 429                                                # five an hour per connection


def test_the_sender_never_sees_internal_notes_or_staff_emails(client):
    link = client.post("/api/public/contact", json={"name": "Sam Lee", "email": "sam@example.com",
                                                    "topic": "interview", "text": "Can I move my interview?"}).json()["link"]
    token, recruiter = _token(link), _login(client, "recruiter")
    inbox = client.get("/api/messages/threads?box=candidate", headers=recruiter).json()
    assert inbox["counts"] == {"open": 1, "waiting": 0, "closed": 0, "all": 1}
    item = inbox["threads"][0]
    assert item["unread"] and item["topic_label"] == "My interview"
    url = f"/api/messages/threads/{item['id']}"
    opened = client.get(url, headers=recruiter).json()
    assert opened["side"] == "team" and opened["thread"]["link"] == link and opened["thread"]["email_ready"] is False
    client.post(url + "/messages", headers=recruiter, json={"text": "She mentioned a clash with exams.", "internal": True})
    replied = client.post(url + "/messages", headers=recruiter, json={"text": "Of course. Does Friday at 10:00 suit you?"}).json()
    assert replied["thread"]["status"] == "waiting"
    assert replied["thread"]["messages"][-1]["email"] == {"status": "not_configured"}

    page = client.get(f"/api/public/threads/{token}")
    view = page.json()["thread"]
    assert [m["by"] for m in view["messages"]] == ["sender", "team"]
    assert view["messages"][1]["name"] == "Riley" and view["messages"][1]["team"] == "Hiring team"
    assert "exams" not in page.text and "@talentops.local" not in page.text and "context" not in page.text
    again = client.post(f"/api/public/threads/{token}/messages", json={"text": "Friday works, thank you."}).json()
    assert again["thread"]["status"] == "open"                                     # a sender's message reopens it


def test_a_sender_cannot_flood_a_thread_nobody_has_answered(client):
    link = client.post("/api/public/contact", json={"name": "Sam Lee", "email": "sam@example.com",
                                                    "text": "Hello"}).json()["link"]
    url = f"/api/public/threads/{_token(link)}/messages"
    for i in range(threads.MAX_UNANSWERED - 1):
        assert client.post(url, json={"text": f"Message {i}"}).status_code == 200
    assert client.post(url, json={"text": "One more"}).status_code == 429
    assert client.get("/api/public/threads/tc-0123456789ab.AAAAAAAAAAAAAAAAAAAAAAAA").status_code == 404


# ── who sees what ────────────────────────────────────────────────────────────

def test_boxes_and_threads_are_only_open_to_their_people(client):
    link = client.post("/api/public/contact", json={"name": "Sam Lee", "email": "sam@example.com",
                                                    "topic": "adjustment", "text": "I use a screen reader."}).json()["link"]
    thread_id = threads.thread_from_token(_token(link))
    recruiter, manager, admin = _login(client, "recruiter"), _login(client, "manager"), _login(client, "admin")
    assert client.get("/api/messages/threads?box=candidate").status_code == 401
    assert client.get("/api/messages/threads?box=candidate", headers=manager).status_code == 403
    assert client.get("/api/messages/threads?box=feedback", headers=recruiter).status_code == 403
    assert client.get(f"/api/messages/threads/{thread_id}", headers=manager).status_code == 404
    assert client.get(f"/api/messages/threads/{thread_id}", headers=admin).json()["side"] == "team"
    assert client.get("/api/messages/summary", headers=manager).json() == {"mine_unread": 0}
    assert client.get("/api/messages/summary", headers=recruiter).json() == {"mine_unread": 0, "candidate_open": 1}

    client.post("/api/feedback", headers=manager, json={"topic": "idea", "text": "Let me filter reviews by job."})
    mine = client.get("/api/messages/threads?box=mine&status=all", headers=manager).json()["threads"]
    assert len(mine) == 1 and mine[0]["topic_label"] == "An idea or request"
    assert client.get(f"/api/messages/threads/{mine[0]['id']}", headers=recruiter).status_code == 404
    assert client.get("/api/messages/summary", headers=admin).json() == {"mine_unread": 0, "candidate_open": 1, "feedback_open": 1}


def test_staff_feedback_reaches_the_admins_and_the_reply_comes_back(client):
    recruiter, admin = _login(client, "recruiter"), _login(client, "admin")
    assert client.post("/api/feedback", headers=recruiter, json={"topic": "praise", "text": "x"}).status_code == 422
    assert client.post("/api/feedback", headers=recruiter, json={"topic": "bug", "text": ""}).status_code == 422
    sent = client.post("/api/feedback", headers=recruiter, json={
        "topic": "bug", "doing": "Scheduling an interview", "text": "The save button did nothing.",
        "context": {"page": "/recruiter/interviews?x=1", "viewport": "1440×900", "user_agent": "Firefox", "secret": "no",
                    "errors": [{"message": f"TypeError {i}", "where": "app.js:1"} for i in range(8)]}}).json()
    feedback = client.get("/api/messages/threads?box=feedback", headers=admin).json()
    assert feedback["counts"]["open"] == 1 and feedback["ratings"]["count"] == 0
    url = f"/api/messages/threads/{sent['thread_id']}"
    staff = client.get(url, headers=admin).json()["thread"]
    assert staff["context"]["page"] == "/recruiter/interviews" and "secret" not in staff["context"]
    assert len(staff["context"]["errors"]) == 5
    assert staff["messages"][0]["text"].startswith("What I was doing:\nScheduling an interview")
    client.post(url + "/messages", headers=admin, json={"text": "Repro: only in Safari.", "internal": True})
    client.post(url + "/messages", headers=admin, json={"text": "Thanks. Fixed in today's release."})
    assert client.get("/api/messages/summary", headers=recruiter).json()["mine_unread"] == 1
    own = client.get(url, headers=recruiter).json()
    assert own["side"] == "sender" and "Safari" not in json.dumps(own)
    assert client.get("/api/messages/summary", headers=recruiter).json()["mine_unread"] == 0
    assert client.post(url + "/messages", headers=recruiter, json={"text": "x", "internal": True}).status_code == 403
    assert client.post(url + "/status", headers=recruiter, json={"status": "closed"}).status_code == 403
    closed = client.post(url + "/status", headers=admin, json={"status": "closed"}).json()["thread"]
    assert closed["status"] == "closed" and closed["messages"][-1]["text"] == "Resolved by Avery Admin"


# ── applications ─────────────────────────────────────────────────────────────

def test_applying_gives_a_private_page_to_ask_and_to_withdraw(client, monkeypatch):
    from app.api.routes import jobs
    from app.services import resume_ingest

    async def ingest(raw, file_name, overrides=None):
        return {"candidate_id": "cand-1", "skills": ["python"]}

    async def no_screening(app_id):
        return None
    monkeypatch.setattr(resume_ingest, "ingest_resume", ingest)
    monkeypatch.setattr(jobs, "_screen", no_screening)
    store.insert("jobs", {"id": "job-1", "slug": "backend-engineer", "title": "Backend engineer", "status": "published"})
    applied = client.post("/api/public/jobs/backend-engineer/apply", json={
        "name": "Asha Rao", "email": "asha@example.com", "consent": True,
        "resume": {"file_name": "cv.txt", "content": "Python developer"}}).json()
    assert applied["email_status"] == "not_configured"
    token = _token(applied["messages_path"])
    app_id = store.all_items("applications")[0]["id"]

    page = client.get(f"/api/public/threads/{token}").json()["thread"]     # works before the first message
    assert page["messages"] == [] and page["application"]["can_withdraw"] and page["job_title"] == "Backend engineer"
    assert threads.all_threads() == []
    client.post(f"/api/public/threads/{token}/messages", json={"text": "Is there a take-home task?"})
    recruiter, manager = _login(client, "recruiter"), _login(client, "manager")
    assert client.get(f"/api/applications/{app_id}", headers=recruiter).json()["application"]["thread"]["status"] == "open"
    assert "thread" not in client.get(f"/api/applications/{app_id}", headers=manager).json()["application"]

    done = client.post(f"/api/public/threads/{token}/withdraw").json()["thread"]
    assert done["application"]["withdrawn"] and not done["application"]["can_withdraw"]
    assert done["messages"][-1]["text"] == "You withdrew your application."
    assert store.get("applications", app_id)["status"] == "withdrawn"
    assert store.get("applications", app_id)["history"][-1]["by"] == "candidate"
    assert client.post(f"/api/public/threads/{token}/withdraw").status_code == 409
    staff = client.get(f"/api/messages/threads/{threads.application_thread_id(app_id)}", headers=recruiter).json()["thread"]
    assert staff["status"] == "open" and staff["messages"][-1]["internal"]


# ── the interview room ───────────────────────────────────────────────────────

def test_a_report_from_the_room_reaches_the_team_and_their_answer_comes_back(client):
    app = _job_and_application()
    _room(app["id"])
    url = f"/api/rooms/{ROOM}/messages"
    assert client.get(url).json() == {"thread": None, "link": None}
    assert client.post(url, json={"phase": "live", "category": "dance"}).status_code == 422
    assert client.post(url, json={"phase": "live", "category": "other"}).status_code == 422          # needs words
    sent = client.post(url, json={"phase": "live", "category": "cant_hear", "turn": 2,
                                  "context": {"page": f"/interview/{ROOM}", "answer_mode": "voice"}}).json()
    assert sent["message"]["label"] == "I can't hear the interviewer" and sent["message"]["report"]
    client.post(url, json={"phase": "lobby", "category": "adjustment", "text": "I have dyslexia; may I have extra time?"})

    thread_id = threads.application_thread_id(app["id"])
    assert threads.thread_from_token(_token(sent["link"])) == thread_id
    stored = threads.get(thread_id)
    assert stored["topic"] == "interview_problem" and set(stored["tags"]) == {"report", "adjustment"}
    report = next(m for m in threads.messages(thread_id) if m.get("report"))["report"]
    assert (report["stage"], report["stage_label"], report["turn"]) == ("talk", "Conversation", 3)  # the server's turn

    manager, recruiter, admin = _login(client, "manager"), _login(client, "recruiter"), _login(client, "admin")
    assert client.get(f"/api/rooms/{ROOM}/reports").status_code == 401
    seen = client.get(f"/api/rooms/{ROOM}/reports", headers=manager).json()
    assert [i["label"] for i in seen["items"]] == ["I can't hear the interviewer"]
    assert "dyslexia" not in json.dumps(seen)                                     # adjustments stay with recruiters
    answered = client.post(f"/api/rooms/{ROOM}/reports/reply", headers=manager,
                           json={"text": "We can see it. Please type your answers for now."}).json()
    assert [i["by"] for i in answered["items"]] == ["sender", "team"]
    room_view = client.get(url).json()["thread"]
    assert room_view["messages"][-1]["text"].startswith("We can see it") and room_view["messages"][-1]["name"] == "Morgan"
    assert any(t["id"] == thread_id for t in client.get("/api/messages/threads?box=feedback&status=all", headers=admin).json()["threads"])

    # A reply from the inbox goes with the room only when it answers a report.
    inbox_url = f"/api/messages/threads/{thread_id}/messages"
    client.post(inbox_url, headers=recruiter, json={"text": "Yes, we'll add 25% extra time."})
    assert len(client.get(f"/api/rooms/{ROOM}/reports", headers=manager).json()["items"]) == 2
    client.post(url, json={"phase": "live", "category": "not_heard"})
    client.post(inbox_url, headers=recruiter, json={"text": "Your typed answers are coming through."})
    assert len(client.get(f"/api/rooms/{ROOM}/reports", headers=manager).json()["items"]) == 4


def test_observers_cannot_answer_a_room_with_no_reports(client):
    _room()                                                                        # no application: the room's own thread
    manager = _login(client, "manager")
    assert client.post(f"/api/rooms/{ROOM}/reports/reply", headers=manager, json={"text": "Hello"}).status_code == 409
    client.post(f"/api/rooms/{ROOM}/messages", json={"phase": "lobby", "category": "timing", "text": "Can we do Monday?"})
    assert client.post(f"/api/rooms/{ROOM}/reports/reply", headers=manager, json={"text": "Hello"}).status_code == 409
    assert threads.get(threads.room_thread_id(ROOM))["topic"] == "interview"
    assert client.get("/api/rooms/nope/messages").status_code == 404


def test_a_microphone_report_from_the_lobby_is_titled_for_what_it_is(client):
    _room()
    client.post(f"/api/rooms/{ROOM}/messages", json={"phase": "lobby", "category": "device"})
    stored = threads.get(threads.room_thread_id(ROOM))
    assert stored["topic"] == "device" and set(stored["tags"]) == {"report", "technical"}
    admin = _login(client, "admin")
    listed = client.get("/api/messages/threads?box=feedback&status=all", headers=admin).json()["threads"]
    assert [t["topic_label"] for t in listed if t["id"] == stored["id"]] == ["Microphone or speaker problem"]


def test_a_rating_is_for_the_admins_only_and_one_per_interview(client):
    _room()
    url = f"/api/rooms/{ROOM}/feedback"
    assert client.post(url, json={"rating": 6}).status_code == 422
    assert client.post(url, json={"rating": 4}).json() == {"rating": 4, "label": "Good"}
    thread = threads.get(threads.rating_thread_id(ROOM))
    assert (thread["status"], thread["rating"]) == ("closed", 4)                  # nothing to act on
    client.post(url, json={"rating": 2, "text": "The questions were read too fast."})
    thread = threads.get(threads.rating_thread_id(ROOM))
    assert (thread["status"], thread["rating"]) == ("open", 2)

    admin, recruiter = _login(client, "admin"), _login(client, "recruiter")
    box = client.get("/api/messages/threads?box=feedback&status=all", headers=admin).json()
    assert box["ratings"] == {"count": 1, "average": 2.0, "days": 30}
    assert client.get(f"/api/messages/threads/{thread['id']}", headers=recruiter).status_code == 404
    url = f"/api/messages/threads/{thread['id']}/messages"
    assert client.post(url, headers=admin, json={"text": "Sorry about that."}).status_code == 409
    assert client.post(url, headers=admin, json={"text": "Speech rate was 1.2 that day.", "internal": True}).status_code == 200


def test_context_keeps_only_what_the_person_was_shown():
    out = threads.clean_context({"page": "/messages/ta-app-1.abcdefabcdefabcdefabcdef?x=1", "viewport": "390×844",
                                 "online": True, "cookie": "nope", "errors": "not a list", "app_version": 123})
    assert out == {"page": "/messages/(private link)", "viewport": "390×844", "online": True, "app_version": "123"}
    assert threads.clean_context({"page": "/recruiter/messages/tc-8d87ae04aa69"})["page"] == "/recruiter/messages/tc-8d87ae04aa69"
    assert threads.clean_context("nonsense") == {}
