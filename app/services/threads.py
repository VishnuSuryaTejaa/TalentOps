"""Two-way messages between candidates and the hiring team, problems reported from the interview room,
and feedback about TalentOps itself (README, "Messages and feedback").

Who writes, and where it lands:

* A careers-site visitor, through the contact form: a new thread (``tc-``).
* An applicant, through the private link on their confirmation: their application's thread (``ta-``).
* A candidate in the interview room (the room id is the key): the same application thread, or the room's
  own thread (``tr-``) when the interview has no application. A problem reported there ("I can't hear the
  interviewer") is a *report*: it records the stage and question, and the hiring manager sees it next to
  the answers. Adjustment requests are not reports: only recruiters and admins see them.
* A candidate at the end of the interview: a rating (``fr-``), for the admins only, never for the people
  who decide on the application.
* Staff, through the Feedback button: a feedback thread (``fb-``) for the admins.

Candidates never sign in. A thread's private link is ``/messages/<thread id>.<signature>``: the signature
is an HMAC of the id with the server secret, so links are never stored and cannot be guessed.

Storage: one document per thread (``threads``) and one per message (``thread_messages``, id
``<thread id>--<time>-<hex>``), so two people writing at the same moment never overwrite each other.

Candidate messages are never put in a model prompt and never scored.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any

from app.config import settings
from app.services import doc_store
from app.services import hiring_store

THREADS = "threads"
MESSAGES = "thread_messages"
MAX_TEXT = 4000
MAX_UNANSWERED = 10          # sender messages in a row with no answer from the team
STATUSES = ("open", "waiting", "closed")

_ID = re.compile(r"(?:ta|tr|tc|fb|fr)-[A-Za-z0-9_-]{4,80}")
_TOKEN = re.compile(r"((?:ta|tr|tc|fb|fr)-[A-Za-z0-9_-]{4,80})\.([A-Za-z0-9_-]{24})")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CANDIDATE_TOPICS = {
    "question": "A question about a role or how we hire",
    "application": "My application",
    "interview": "My interview",
    "adjustment": "An adjustment for my application or interview",
    "technical": "Something on the site isn't working",
    "concern": "A concern or complaint",
    "other": "Something else",
}
SYSTEM_TOPICS = {"interview_problem": "A problem during the interview", "device": "Microphone or speaker problem"}
FEEDBACK_TOPICS = {
    "bug": "Something is broken",
    "idea": "An idea or request",
    "ai": "The AI got something wrong",
    "other": "Something else",
}
EXPERIENCE = "experience"
TOPIC_LABELS = {**CANDIDATE_TOPICS, **SYSTEM_TOPICS, **FEEDBACK_TOPICS, EXPERIENCE: "Interview experience"}

# What a candidate can choose in the interview room, by phase: (label, topic of a new thread, a report?)
ROOM_CHOICES: dict[str, dict[str, tuple[str, str, bool]]] = {
    "lobby": {
        "adjustment": ("I need an adjustment", "adjustment", False),
        "timing": ("I can't make this time", "interview", False),
        "device": ("My microphone or speaker isn't working", "device", True),
        "question": ("A question about the interview", "question", False),
        "other": ("Something else", "other", False),
    },
    "live": {
        "cant_hear": ("I can't hear the interviewer", "interview_problem", True),
        "not_heard": ("My answers aren't being picked up", "interview_problem", True),
        "unclear": ("A question didn't make sense", "interview_problem", True),
        "workspace": ("The coding workspace isn't working", "interview_problem", True),
        "other": ("Something else", "interview_problem", True),
    },
    "ended": {
        "problem": ("Something went wrong in the interview", "interview_problem", True),
        "question": ("A question", "question", False),
        "other": ("Something else", "other", False),
    },
}
RATINGS = {1: "Very poor", 2: "Poor", 3: "Okay", 4: "Good", 5: "Very good"}
FEEDBACK_TAGS = {"technical", "report"}          # candidate threads also listed in the admins' Feedback
TOPIC_TAGS = {"technical": "technical", "device": "technical", "adjustment": "adjustment"}   # a new thread's tag


def topic_tags(topic: str) -> list[str]:
    return [TOPIC_TAGS[topic]] if topic in TOPIC_TAGS else []


class Limiter:
    """At most `limit` hits per key in `window` seconds. In memory, so per server instance (like the apply
    form's limit): enough to stop a script hammering one instance, not a guarantee."""

    def __init__(self, limit: int, window: float = 3600) -> None:
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)

    def hit(self, key: str) -> bool:
        now, hits = time.monotonic(), self.hits[key]
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


CONTACT_LIMIT = Limiter(5)          # contact form, per connection
REPLY_LIMIT = Limiter(20)           # replies on a private link, per connection
ROOM_LIMIT = Limiter(12)            # messages from one interview room
FEEDBACK_LIMIT = Limiter(20)        # the staff Feedback button, per person


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def clean(text: Any, limit: int) -> str:
    """One line: spaces collapsed, cut to `limit`."""
    return " ".join(str(text or "").split())[:limit]


def clean_text(text: Any) -> str:
    """A message: control characters removed, line breaks kept (at most one blank line in a row)."""
    text = _CONTROL.sub("", str(text or "").replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def topic_label(topic: str) -> str:
    return TOPIC_LABELS.get(topic, "Message")


def safe_part(value: str) -> str:
    """A room or application id as part of a thread id: no characters outside [A-Za-z0-9_-], no '--'."""
    return re.sub(r"-{2,}", "-", re.sub(r"[^A-Za-z0-9_-]", "", str(value or "")))[:80]


# ── private links ────────────────────────────────────────────────────────────

def _sig(thread_id: str) -> str:
    from app import auth
    return auth._b64(hmac.new(auth._secret(), f"thread:{thread_id}".encode(), hashlib.sha256).digest())[:24]


def token_for(thread_id: str) -> str:
    return f"{thread_id}.{_sig(thread_id)}"


def link_for(thread_id: str) -> str:
    return f"/messages/{token_for(thread_id)}"


def absolute_link(thread_id: str) -> str:
    base = (settings.PUBLIC_SITE_URL or settings.ROOM_BASE_URL or "").rstrip("/")
    return base + link_for(thread_id)


def thread_from_token(token: str) -> str | None:
    """The thread id a private link opens, or None when the link was changed or made up."""
    m = _TOKEN.fullmatch(token or "")
    if not m:
        return None
    return m.group(1) if hmac.compare_digest(m.group(2), _sig(m.group(1))) else None


def application_thread_id(app_id: str) -> str:
    return f"ta-{safe_part(app_id)}"


def room_thread_id(room_id: str) -> str:
    return f"tr-{safe_part(room_id)}"


def rating_thread_id(room_id: str) -> str:
    return f"fr-{safe_part(room_id)}"


# ── storage ──────────────────────────────────────────────────────────────────

def get(thread_id: str) -> dict[str, Any] | None:
    return doc_store.get_doc(THREADS, thread_id) if _ID.fullmatch(thread_id or "") else None


def all_threads() -> list[dict[str, Any]]:
    return doc_store.list_docs(THREADS)


def messages(thread_id: str) -> list[dict[str, Any]]:
    found = doc_store.list_docs_with_prefix(MESSAGES, f"{thread_id}--")
    return sorted(found, key=lambda m: (m.get("at") or "", m.get("id") or ""))


def person(name: str = "", email: str = "", kind: str = "visitor", role: str | None = None) -> dict[str, Any]:
    return {"type": kind, "name": clean(name, 120) or "Someone", "email": clean(email, 200).lower(), "role": role}


def _new(thread_id: str, *, kind: str, topic: str, sender: dict[str, Any], about: dict[str, Any] | None = None,
         context: dict[str, Any] | None = None) -> dict[str, Any]:
    now = _now().isoformat()
    return {"id": thread_id, "kind": kind, "topic": topic, "status": "open", "from": sender,
            "about": {k: v for k, v in (about or {}).items() if v}, "context": context or {}, "rating": None,
            "tags": topic_tags(topic), "last": None, "message_count": 0,
            "team_seen_at": None, "sender_seen_at": now, "created_at": now, "updated_at": now, "saved": True}


def save(thread: dict[str, Any]) -> dict[str, Any]:
    thread["saved"] = True
    doc_store.put_doc(THREADS, thread["id"], thread)
    return thread


def application_thread(app: dict[str, Any]) -> dict[str, Any]:
    """The application's thread: the stored one, or a new unsaved one (its link works from the moment of
    applying; it is stored with its first message)."""
    tid = application_thread_id(app["id"])
    found = get(tid)
    if found:
        return found
    job = hiring_store.get("jobs", app["job_id"]) or {}
    thread = _new(tid, kind="candidate", topic="application", sender=person(app.get("name"), app.get("email"), "candidate"),
                  about={"application_id": app["id"], "job_id": app["job_id"], "job_title": job.get("title"),
                         "candidate_id": app.get("candidate_id")})
    thread["saved"] = False
    return thread


def virtual(thread_id: str) -> dict[str, Any] | None:
    """A thread that exists before its first message: an application's."""
    if thread_id.startswith("ta-"):
        app = hiring_store.get("applications", thread_id[3:])
        if app and application_thread_id(app["id"]) == thread_id:
            return application_thread(app)
    return None


def room_thread(room: dict[str, Any], topic: str = "interview", create: bool = False) -> dict[str, Any] | None:
    """The thread a candidate in this room writes to: their application's, or the room's own."""
    app = hiring_store.get("applications", room["application_id"]) if room.get("application_id") else None
    if app:
        thread = application_thread(app)
    else:
        thread = get(room_thread_id(room["room_id"])) or {
            **_new(room_thread_id(room["room_id"]), kind="candidate", topic=topic,
                   sender=person(room.get("candidate_name"), room.get("candidate_email"), "candidate"),
                   about={"room_id": room["room_id"], "job_title": room.get("role_title"),
                          "candidate_id": room.get("candidate_id")}), "saved": False}
    if thread.get("saved"):
        return thread
    if not create:
        return None
    thread["topic"] = topic                    # a new thread is about what its first message is about
    thread["tags"] = topic_tags(topic)
    return save(thread)


def add_message(thread: dict[str, Any], by: str, text: str, *, name: str = "", role: str | None = None,
                internal: bool = False, room_id: str | None = None, report: dict[str, Any] | None = None,
                label: str | None = None, context: dict[str, Any] | None = None,
                status: str | None = None, tags: set[str] | None = None) -> dict[str, Any]:
    """Store one message and bring its thread up to date. A sender's message opens the thread, a reply to
    the sender sets it to waiting, an internal note changes nothing; `status` overrides."""
    if not thread.get("saved"):
        save(thread)
    now = _now()
    msg = {"id": f"{thread['id']}--{now.strftime('%Y%m%dT%H%M%S%f')}-{secrets.token_hex(2)}", "thread_id": thread["id"],
           "by": by, "name": clean(name, 120), "role": role, "text": text, "internal": bool(internal),
           "at": now.isoformat(), "room_id": room_id, "report": report, "label": label,
           "context": context or None, "email": None}
    doc_store.put_doc(MESSAGES, msg["id"], msg)

    fresh = get(thread["id"]) or thread           # the latest copy: another write may have landed meanwhile
    fresh["message_count"] = int(fresh.get("message_count") or 0) + 1
    fresh["updated_at"] = msg["at"]
    if not internal:
        fresh["last"] = {"by": by, "at": msg["at"], "preview": clean(text or label or "", 160), "label": label}
    if by == "sender":
        fresh["status"], fresh["sender_seen_at"] = "open", msg["at"]
    elif by == "team":
        fresh["team_seen_at"] = msg["at"]
        if not internal:
            fresh["status"] = "waiting"
    if status:
        fresh["status"] = status
    added = set(tags or ()) | ({"report"} if report else set())
    if added:
        fresh["tags"] = sorted(set(fresh.get("tags") or []) | added)
    if room_id:
        fresh.setdefault("about", {})["room_id"] = room_id
    save(fresh)
    thread.update(fresh)
    return msg


def set_email_status(msg: dict[str, Any], status: str) -> None:
    msg["email"] = {"status": status}
    doc_store.put_doc(MESSAGES, msg["id"], msg)


def mark_seen(thread_id: str, side: str) -> None:
    thread = get(thread_id)
    if thread:
        thread["team_seen_at" if side == "team" else "sender_seen_at"] = _now().isoformat()
        save(thread)


def set_status(thread: dict[str, Any], status: str, user: dict[str, Any]) -> dict[str, Any]:
    word = {"open": "Reopened", "waiting": "Marked as waiting for a reply", "closed": "Resolved"}[status]
    add_message(thread, "system", f"{word} by {clean(user.get('name'), 60)}", internal=True, status=status)
    return thread


def unanswered(msgs: list[dict[str, Any]]) -> int:
    """Messages from the sender since the team last answered."""
    count = 0
    for m in reversed(msgs):
        if m["by"] == "team" and not m.get("internal"):
            break
        count += m["by"] == "sender"
    return count


# ── context attached to reports ──────────────────────────────────────────────

_CONTEXT_TEXT = {"page": 200, "viewport": 20, "user_agent": 240, "app_version": 40, "answer_mode": 12,
                 "stage": 60, "browser": 60}


def clean_context(raw: Any) -> dict[str, Any]:
    """Only the details the person was shown, cut to size. A private link (an id with its signature) in the page
    address is hidden; a staff page's plain thread id is not secret and is kept."""
    out: dict[str, Any] = {}
    if isinstance(raw, dict):
        for key, limit in _CONTEXT_TEXT.items():
            value = raw.get(key)
            if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip():
                out[key] = str(value).strip()[:limit]
        if "page" in out:
            page = out["page"].split("?")[0].split("#")[0]
            out["page"] = _TOKEN.sub("(private link)", page)
        if isinstance(raw.get("online"), bool):
            out["online"] = raw["online"]
        errors = raw.get("errors")
        if isinstance(errors, list):
            out["errors"] = [{"message": clean(e.get("message"), 240), "where": clean(e.get("where"), 160),
                              "at": clean(e.get("at"), 40)}
                             for e in errors[:5] if isinstance(e, dict) and e.get("message")]
    server = (os.environ.get("VERCEL_GIT_COMMIT_SHA") or "")[:7]
    if server:
        out["server_version"] = server
    return out


# ── who sees what ────────────────────────────────────────────────────────────

def can_manage(user: dict[str, Any], thread: dict[str, Any]) -> bool:
    """Candidate threads: recruiters and admins. Feedback: admins."""
    return user["role"] == "admin" or (thread["kind"] == "candidate" and user["role"] == "recruiter")


def is_author(user: dict[str, Any], thread: dict[str, Any]) -> bool:
    sender = thread.get("from") or {}
    return sender.get("type") == "staff" and bool(sender.get("email")) and sender["email"] == user["email"].lower()


def in_box(thread: dict[str, Any], box: str, user: dict[str, Any]) -> bool:
    if box == "candidate":
        return thread["kind"] == "candidate"
    if box == "feedback":
        return thread["kind"] == "feedback" or bool(FEEDBACK_TAGS & set(thread.get("tags") or []))
    return thread["kind"] == "feedback" and is_author(user, thread)


def replyable(thread: dict[str, Any]) -> bool:
    """Whether the sender can ever read a reply: not a rating from the end of an interview."""
    return thread["topic"] != EXPERIENCE


def reply_room(msgs: list[dict[str, Any]]) -> str | None:
    """A reply to a report from the interview room belongs with that room (the observers and the review
    page show it); any other reply does not."""
    for m in reversed(msgs):
        if m["by"] == "sender":
            return m.get("room_id") if m.get("report") else None
    return None


# ── views ────────────────────────────────────────────────────────────────────

def _first(name: str) -> str:
    return (name or "").split(" ")[0]


def public_message(m: dict[str, Any], kind: str) -> dict[str, Any]:
    team = m["by"] == "team"
    return {"id": m["id"], "by": m["by"], "name": _first(m.get("name")) if team else m.get("name") or "",
            "team": ("Hiring team" if kind == "candidate" else "TalentOps team") if team else None,
            "text": m["text"], "at": m["at"], "label": m.get("label"), "report": bool(m.get("report"))}


def public_view(thread: dict[str, Any], msgs: list[dict[str, Any]]) -> dict[str, Any]:
    """The sender's view: never internal notes, staff emails or technical details."""
    about = thread.get("about") or {}
    view = {"id": thread["id"], "kind": thread["kind"], "topic": thread["topic"], "topic_label": topic_label(thread["topic"]),
            "status": thread["status"], "created_at": thread["created_at"], "name": (thread.get("from") or {}).get("name"),
            "job_title": about.get("job_title"), "application": None,
            "messages": [public_message(m, thread["kind"]) for m in msgs if not m.get("internal")]}
    app = hiring_store.get("applications", about["application_id"]) if about.get("application_id") else None
    if app:
        view["application"] = {"applied_at": app["created_at"], "withdrawn": app["status"] == "withdrawn",
                               "can_withdraw": app["status"] not in ("withdrawn", "hired", "rejected")}
    return view


def staff_view(thread: dict[str, Any], msgs: list[dict[str, Any]]) -> dict[str, Any]:
    from app.services.email_handler import smtp_configured
    view = {k: v for k, v in thread.items() if k != "saved"}
    view["topic_label"] = topic_label(thread["topic"])
    view["messages"] = msgs
    view["replyable"] = replyable(thread)
    view["rating_label"] = RATINGS.get(thread.get("rating") or 0)
    if thread["kind"] == "candidate":
        view["link"] = link_for(thread["id"])
        view["email_ready"] = smtp_configured() and bool((thread.get("from") or {}).get("email"))
        if thread["id"].startswith("tc-") and (thread.get("from") or {}).get("email"):
            jobs = {j["id"]: j for j in hiring_store.all_items("jobs")}
            view["related_applications"] = [
                {"id": a["id"], "job_title": (jobs.get(a["job_id"]) or {}).get("title"), "status": a["status"]}
                for a in hiring_store.find("applications", lambda a: a.get("email") == thread["from"]["email"])]
    return view


def list_item(thread: dict[str, Any], box: str) -> dict[str, Any]:
    last = thread.get("last") or {}
    seen = thread.get("sender_seen_at" if box == "mine" else "team_seen_at") or ""
    other_side = "team" if box == "mine" else "sender"            # whose new message counts as unread here
    sender = thread.get("from") or {}
    return {"id": thread["id"], "kind": thread["kind"], "topic": thread["topic"], "topic_label": topic_label(thread["topic"]),
            "status": thread["status"], "from": {"name": sender.get("name"), "type": sender.get("type"), "role": sender.get("role")},
            "about": thread.get("about") or {}, "last": last or None, "message_count": thread.get("message_count", 0),
            "tags": thread.get("tags") or [], "rating": thread.get("rating"), "created_at": thread["created_at"],
            "unread": last.get("by") == other_side and seen < (last.get("at") or "")}


def ratings_summary(threads: list[dict[str, Any]], days: int = 30) -> dict[str, Any]:
    since = (_now() - dt.timedelta(days=days)).isoformat()
    values = [t["rating"] for t in threads
              if t["topic"] == EXPERIENCE and t.get("rating") and (t.get("updated_at") or "") >= since]
    return {"count": len(values), "average": round(sum(values) / len(values), 1) if values else None, "days": days}


def summary(user: dict[str, Any]) -> dict[str, Any]:
    """The numbers for the navigation and the dot on the Feedback button."""
    found = all_threads()
    out: dict[str, Any] = {"mine_unread": sum(1 for t in found if in_box(t, "mine", user) and list_item(t, "mine")["unread"])}
    if user["role"] in ("recruiter", "admin"):
        out["candidate_open"] = sum(1 for t in found if t["kind"] == "candidate" and t["status"] == "open")
    if user["role"] == "admin":
        out["feedback_open"] = sum(1 for t in found if in_box(t, "feedback", user) and t["status"] == "open")
    return out


def room_reports(thread_id: str, room_id: str) -> list[dict[str, Any]]:
    """What observers and reviewers see of a room: the problems the candidate reported there and the
    team's answers to them. Not adjustment requests or other messages, and never internal notes."""
    out = []
    for m in messages(thread_id):
        if m.get("room_id") != room_id or m.get("internal") or not (m.get("report") or m["by"] == "team"):
            continue
        out.append({"id": m["id"], "by": m["by"], "name": m.get("name"), "role": m.get("role"), "text": m["text"],
                    "at": m["at"], "label": m.get("label"), "report": m.get("report")})
    return out


def application_summary(app_id: str) -> dict[str, Any] | None:
    """For the application page: is there a conversation, and does it need a reply?"""
    thread = get(application_thread_id(app_id))
    if not thread:
        return None
    return {"id": thread["id"], "status": thread["status"], "message_count": thread.get("message_count", 0),
            "last": thread.get("last"), "tags": thread.get("tags") or []}


# ── creating threads ─────────────────────────────────────────────────────────

def create_contact(name: str, email: str, topic: str, job: dict[str, Any] | None,
                   context: dict[str, Any] | None) -> dict[str, Any]:
    about = {"job_id": job["id"], "job_title": job["title"]} if job else {}
    return save(_new(f"tc-{secrets.token_hex(6)}", kind="candidate", topic=topic,
                     sender=person(name, email, "visitor"), about=about, context=context))


def create_feedback(user: dict[str, Any], topic: str, context: dict[str, Any] | None) -> dict[str, Any]:
    return save(_new(f"fb-{secrets.token_hex(6)}", kind="feedback", topic=topic,
                     sender=person(user.get("name"), user["email"], "staff", user["role"]), context=context))


def rate_interview(room: dict[str, Any], rating: int, text: str) -> dict[str, Any]:
    """One rating per interview: sending again replaces the rating and adds the new comment."""
    tid = rating_thread_id(room["room_id"])
    thread = get(tid) or _new(tid, kind="feedback", topic=EXPERIENCE,
                              sender=person(room.get("candidate_name"), "", "candidate"),
                              about={"room_id": room["room_id"], "job_title": room.get("role_title")})
    thread["rating"] = rating
    thread["updated_at"] = _now().isoformat()
    save(thread)
    label = f"{RATINGS[rating]} ({rating} / 5)"
    # A rating alone needs no action, so it is filed as resolved; a comment is left open for someone to read.
    add_message(thread, "sender", text, name=room.get("candidate_name") or "", label=label,
                status="open" if text else "closed")
    return thread


# ── email (only when SMTP is set up; the private page always has everything) ─

async def email_sender(thread: dict[str, Any], subject: str, body: str) -> str:
    to = (thread.get("from") or {}).get("email")
    if not to:
        return "no_address"
    from app.services.email_handler import send_email
    record = await send_email(to, subject, body)
    return record.get("status") or "not_configured"


async def acknowledge(thread: dict[str, Any]) -> str:
    first = _first((thread.get("from") or {}).get("name")) or "there"
    company = settings.COMPANY_NAME
    return await email_sender(
        thread, f"We received your message: {topic_label(thread['topic'])}",
        f"Hi {first},\n\nThank you for your message to the {company} hiring team. We will reply as soon as we can.\n\n"
        f"You can read our reply and write back here:\n{absolute_link(thread['id'])}\n\n"
        f"Best regards,\nThe {company} Hiring Team\n")


async def email_reply(thread: dict[str, Any], text: str) -> str:
    first = _first((thread.get("from") or {}).get("name")) or "there"
    company = settings.COMPANY_NAME
    return await email_sender(
        thread, f"A reply from the {company} hiring team",
        f"Hi {first},\n\n{text}\n\nYou can see the whole conversation and reply here:\n{absolute_link(thread['id'])}\n\n"
        f"Best regards,\nThe {company} Hiring Team\n")
