"""Messages and feedback: candidates and visitors write to the hiring team, report problems from the
interview room and rate it; staff answer, and send feedback about TalentOps to the admins.
The rules are in app/services/threads.py (README, "Messages and feedback").

Public, no sign-in (a private link or the room id is the key):
  POST /api/public/contact                    the careers site's contact form → a private link
  GET  /api/public/threads/{token}            a conversation, as its sender sees it
  POST /api/public/threads/{token}/messages   the sender writes again
  POST /api/public/threads/{token}/withdraw   withdraw the application (an application's thread)
  GET  /api/rooms/{room_id}/messages          the interview room's thread, as the candidate sees it
  POST /api/rooms/{room_id}/messages          {phase, category, text, turn, context} a message or a report
  POST /api/rooms/{room_id}/feedback          {rating, text} the candidate's rating of the interview

Staff:
  GET  /api/messages/summary                  counts for the navigation and the Feedback button
  GET  /api/messages/threads?box=&status=     candidate (recruiters), feedback (admins), mine (anyone)
  GET  /api/messages/threads/{id}             a conversation; marks it seen
  POST /api/messages/threads/{id}/messages    {text, internal} a reply, an internal note, or the author again
  POST /api/messages/threads/{id}/status      {status} open | waiting | closed
  POST /api/feedback                          {topic, text, doing, context} the Feedback button
  GET  /api/rooms/{room_id}/reports           (recruiter, hiring manager) the problems reported in a room
  POST /api/rooms/{room_id}/reports/reply     (recruiter, hiring manager) {text} answer them
"""
from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth import current_user, require_roles
from app.services import hiring_store as store
from app.services import threads

router = APIRouter(tags=["messages"])

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TOO_LONG = f"Your message is too long. Please keep it under {threads.MAX_TEXT:,} characters."


def _ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


def _text(raw: str, *, required: str | None = "Write your message first.") -> str:
    text = threads.clean_text(raw)
    if required and len(text) < 2:
        raise HTTPException(422, required)
    if len(text) > threads.MAX_TEXT:
        raise HTTPException(422, TOO_LONG)
    return text


# ── public: contact form and private links ───────────────────────────────────

class ContactIn(BaseModel):
    name: str = Field("", max_length=500)
    email: str = Field("", max_length=500)
    topic: str = Field("question", max_length=40)
    job_slug: str = Field("", max_length=200)
    text: str = Field("", max_length=20000)
    website: str = ""                       # honeypot: real people never fill this hidden field
    context: dict[str, Any] | None = None


@router.post("/api/public/contact")
async def contact(body: ContactIn, request: Request) -> dict[str, Any]:
    if body.website:                        # a bot: pretend it worked, store nothing
        return {"status": "received"}
    name, email = threads.clean(body.name, 120), threads.clean(body.email, 200).lower()
    if len(name) < 2:
        raise HTTPException(422, "Enter your name.")
    if not _EMAIL_RE.match(email):
        raise HTTPException(422, "Enter a valid email address, so we can reply.")
    text = _text(body.text)
    if not threads.CONTACT_LIMIT.hit(_ip(request)):
        raise HTTPException(429, "You've sent several messages in the last hour. Please wait a while before sending another.")
    topic = body.topic if body.topic in threads.CANDIDATE_TOPICS else "other"
    job = next((j for j in store.find("jobs", lambda j: j.get("slug") == body.job_slug and j.get("status") == "published")), None) \
        if body.job_slug else None
    context = threads.clean_context(body.context) if topic == "technical" else None
    thread = threads.create_contact(name, email, topic, job, context)
    threads.add_message(thread, "sender", text, name=name, label=threads.topic_label(topic))
    email_status = await threads.acknowledge(thread)
    return {"status": "received", "link": threads.link_for(thread["id"]), "email_status": email_status}


def _by_token(token: str) -> dict[str, Any]:
    thread_id = threads.thread_from_token(token)
    thread = (threads.get(thread_id) or threads.virtual(thread_id)) if thread_id else None
    if not thread or thread["kind"] != "candidate":
        raise HTTPException(404, "This link doesn't open a conversation. Check that you copied all of it.")
    return thread


@router.get("/api/public/threads/{token}")
async def public_thread(token: str) -> dict[str, Any]:
    thread = _by_token(token)
    if thread.get("saved"):
        threads.mark_seen(thread["id"], "sender")
    return {"thread": threads.public_view(thread, threads.messages(thread["id"]) if thread.get("saved") else [])}


class ReplyIn(BaseModel):
    text: str = Field("", max_length=20000)


@router.post("/api/public/threads/{token}/messages")
async def public_reply(token: str, body: ReplyIn, request: Request) -> dict[str, Any]:
    thread = _by_token(token)
    text = _text(body.text)
    msgs = threads.messages(thread["id"]) if thread.get("saved") else []
    if threads.unanswered(msgs) >= threads.MAX_UNANSWERED:
        raise HTTPException(429, "You've sent several messages that haven't been answered yet. Please wait for the hiring team to reply.")
    if not threads.REPLY_LIMIT.hit(_ip(request)):
        raise HTTPException(429, "You've sent several messages in the last hour. Please wait a while before sending another.")
    threads.add_message(thread, "sender", text, name=(thread.get("from") or {}).get("name") or "")
    return {"thread": threads.public_view(thread, threads.messages(thread["id"]))}


@router.post("/api/public/threads/{token}/withdraw")
async def public_withdraw(token: str) -> dict[str, Any]:
    from app.api.routes.jobs import withdraw_application
    thread = _by_token(token)
    app_id = (thread.get("about") or {}).get("application_id")
    if not thread["id"].startswith("ta-") or not app_id:
        raise HTTPException(409, "This conversation isn't about an application.")
    upcoming = withdraw_application(app_id)
    note = "The candidate withdrew their application."
    if upcoming:
        note += " Their interview is still scheduled: cancel it from Interviews."
    threads.add_message(thread, "system", "You withdrew your application.", status="open")
    threads.add_message(thread, "system", note, internal=True, status="open")
    return {"thread": threads.public_view(thread, threads.messages(thread["id"]))}


# ── public: the interview room (the room id is the key) ──────────────────────

async def _room(room_id: str) -> dict[str, Any]:
    from app.services.interview_scheduler import room_contact
    try:
        return await room_contact(room_id)
    except LookupError:
        raise HTTPException(404, "Interview room not found")


@router.get("/api/rooms/{room_id}/messages")
async def room_messages(room_id: str) -> dict[str, Any]:
    thread = threads.room_thread(await _room(room_id))
    if not thread:
        return {"thread": None, "link": None}
    return {"thread": threads.public_view(thread, threads.messages(thread["id"])), "link": threads.link_for(thread["id"])}


class RoomMessageIn(BaseModel):
    phase: Literal["lobby", "live", "ended"]
    category: str = Field(..., max_length=40)
    text: str = Field("", max_length=20000)
    turn: int | None = Field(None, ge=0, le=500)          # the question the candidate's page is on
    context: dict[str, Any] | None = None


@router.post("/api/rooms/{room_id}/messages")
async def room_message(room_id: str, body: RoomMessageIn) -> dict[str, Any]:
    room = await _room(room_id)
    choice = threads.ROOM_CHOICES[body.phase].get(body.category)
    if not choice:
        raise HTTPException(422, "Choose what you need help with.")
    label, topic, is_report = choice
    text = _text(body.text, required=None if is_report and body.category != "other" else
                 "Tell us a little more, so the hiring team can help.")
    if not threads.ROOM_LIMIT.hit(room_id):
        raise HTTPException(429, "You've sent several messages from this interview. The hiring team will see them; please wait for a reply.")
    thread = threads.room_thread(room, topic, create=True)
    report = None
    if is_report:
        stage = room["stage"] or {}
        report = {"category": body.category, "phase": body.phase, "stage": stage.get("type"),
                  "stage_label": stage.get("label"), "turn": room["turn"] or body.turn or None,
                  "room_status": room["status"]}
    message = threads.add_message(thread, "sender", text, name=room["candidate_name"], room_id=room_id, report=report,
                                  label=label, context=threads.clean_context(body.context) if is_report else None,
                                  tags={topic} & {"technical", "adjustment"})
    return {"message": threads.public_message(message, "candidate"), "link": threads.link_for(thread["id"]),
            "thread": threads.public_view(thread, threads.messages(thread["id"]))}


class RatingIn(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    text: str = Field("", max_length=20000)


@router.post("/api/rooms/{room_id}/feedback")
async def room_rating(room_id: str, body: RatingIn) -> dict[str, Any]:
    room = await _room(room_id)
    text = _text(body.text, required=None)
    if not threads.ROOM_LIMIT.hit(f"rating:{room_id}"):
        raise HTTPException(429, "Thank you, we already have your rating.")
    threads.rate_interview(room, body.rating, text)
    return {"rating": body.rating, "label": threads.RATINGS[body.rating]}


# ── staff ────────────────────────────────────────────────────────────────────

@router.get("/api/messages/summary")
async def messages_summary(user: dict = Depends(current_user)) -> dict[str, Any]:
    return threads.summary(user)


BOX_ROLES = {"candidate": ("recruiter", "admin"), "feedback": ("admin",)}


@router.get("/api/messages/threads")
async def list_threads(box: Literal["candidate", "feedback", "mine"] = "candidate",
                       status: Literal["open", "waiting", "closed", "all"] = "open",
                       user: dict = Depends(current_user)) -> dict[str, Any]:
    if box in BOX_ROLES and user["role"] not in BOX_ROLES[box]:
        raise HTTPException(403, "You don't have access to this.")
    found = [t for t in threads.all_threads() if threads.in_box(t, box, user)]
    counts = {s: sum(1 for t in found if t["status"] == s) for s in threads.STATUSES}
    counts["all"] = len(found)
    shown = found if status == "all" else [t for t in found if t["status"] == status]
    shown.sort(key=lambda t: (t.get("last") or {}).get("at") or t["created_at"], reverse=True)
    out: dict[str, Any] = {"threads": [threads.list_item(t, box) for t in shown], "counts": counts}
    if box == "feedback":
        out["ratings"] = threads.ratings_summary(found)
    return out


def _visible(thread_id: str, user: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The thread and the viewer's side of it ("team" or "sender"). Anyone else gets a 404, not a 403:
    whether a thread exists is not theirs to know."""
    thread = threads.get(thread_id)
    if thread and threads.can_manage(user, thread):
        return thread, "team"
    if thread and threads.is_author(user, thread):
        return thread, "sender"
    raise HTTPException(404, "Conversation not found.")


def _view(thread: dict[str, Any], side: str) -> dict[str, Any]:
    msgs = threads.messages(thread["id"])
    view = threads.staff_view(thread, msgs) if side == "team" else threads.public_view(thread, msgs)
    return {"thread": view, "side": side}


@router.get("/api/messages/threads/{thread_id}")
async def open_thread(thread_id: str, user: dict = Depends(current_user)) -> dict[str, Any]:
    thread, side = _visible(thread_id, user)
    threads.mark_seen(thread_id, side)
    return _view(threads.get(thread_id) or thread, side)


class StaffMessageIn(BaseModel):
    text: str = Field("", max_length=20000)
    internal: bool = False


@router.post("/api/messages/threads/{thread_id}/messages")
async def post_message(thread_id: str, body: StaffMessageIn, user: dict = Depends(current_user)) -> dict[str, Any]:
    thread, side = _visible(thread_id, user)
    if side == "sender" and body.internal:
        raise HTTPException(403, "Only the team can add internal notes.")
    text = _text(body.text)
    if side == "sender":
        threads.add_message(thread, "sender", text, name=user["name"], role=user["role"])
        return _view(thread, side)
    if body.internal:
        threads.add_message(thread, "team", text, name=user["name"], role=user["role"], internal=True)
        return _view(thread, side)
    if not threads.replyable(thread):
        raise HTTPException(409, "The candidate can't see replies to a rating. Add an internal note instead.")
    room_id = threads.reply_room(threads.messages(thread_id))
    message = threads.add_message(thread, "team", text, name=user["name"], role=user["role"], room_id=room_id)
    if thread["kind"] == "candidate":
        threads.set_email_status(message, await threads.email_reply(thread, text))
    return _view(thread, side)


class StatusIn(BaseModel):
    status: Literal["open", "waiting", "closed"]


@router.post("/api/messages/threads/{thread_id}/status")
async def set_status(thread_id: str, body: StatusIn, user: dict = Depends(current_user)) -> dict[str, Any]:
    thread, side = _visible(thread_id, user)
    if side != "team":
        raise HTTPException(403, "Only the team can change the status.")
    if thread["status"] != body.status:
        threads.set_status(thread, body.status, user)
    return _view(thread, side)


class FeedbackIn(BaseModel):
    topic: str = Field(..., max_length=40)
    text: str = Field("", max_length=20000)
    doing: str = Field("", max_length=20000)          # "What were you doing?" (something is broken)
    context: dict[str, Any] | None = None


@router.post("/api/feedback")
async def staff_feedback(body: FeedbackIn, user: dict = Depends(current_user)) -> dict[str, Any]:
    if body.topic not in threads.FEEDBACK_TOPICS:
        raise HTTPException(422, "Choose what kind of feedback this is.")
    text = _text(body.text, required="Tell us what happened." if body.topic == "bug" else "Write your feedback first.")
    doing = _text(body.doing, required=None)
    if len(doing) + len(text) > threads.MAX_TEXT:
        raise HTTPException(422, TOO_LONG)
    if not threads.FEEDBACK_LIMIT.hit(user["email"]):
        raise HTTPException(429, "You've sent a lot of feedback in the last hour. Please wait a while before sending more.")
    thread = threads.create_feedback(user, body.topic, threads.clean_context(body.context) if body.context else None)
    full = f"What I was doing:\n{doing}\n\nWhat went wrong:\n{text}" if doing else text
    threads.add_message(thread, "sender", full, name=user["name"], role=user["role"],
                        label=threads.FEEDBACK_TOPICS[body.topic])
    return {"thread_id": thread["id"]}


@router.get("/api/rooms/{room_id}/reports", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
async def room_reports(room_id: str) -> dict[str, Any]:
    thread = threads.room_thread(await _room(room_id))
    if not thread:
        return {"thread_id": None, "items": []}
    return {"thread_id": thread["id"], "items": threads.room_reports(thread["id"], room_id)}


@router.post("/api/rooms/{room_id}/reports/reply")
async def reply_to_report(room_id: str, body: ReplyIn,
                          user: dict = Depends(require_roles("recruiter", "hiring_manager"))) -> dict[str, Any]:
    thread = threads.room_thread(await _room(room_id))
    items = threads.room_reports(thread["id"], room_id) if thread else []
    if not any(i["by"] == "sender" for i in items):
        raise HTTPException(409, "The candidate hasn't reported anything in this interview.")
    text = _text(body.text)
    threads.add_message(thread, "team", text, name=user["name"], role=user["role"], room_id=room_id)
    return {"thread_id": thread["id"], "items": threads.room_reports(thread["id"], room_id)}
