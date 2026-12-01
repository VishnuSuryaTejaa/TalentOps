"""Notes that recruiters and hiring managers send to the AI interviewer during a live interview.

Staff who open an interview link join as observers: they see the live transcript and can
leave a note such as "go deeper on their caching work" or "ask about leading a team".
A note is pending until the interviewer writes its next question; that question follows
the note and the note is marked as applied to it. The candidate never sees the notes.

Each note is its own document (collection ``interview_notes``, id ``<room_id>--<note_id>``)
instead of a field in the room's metadata, so a note added while the interviewer is busy
generating a question can never be overwritten by the room's own state updates.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from typing import Any

from app.services import doc_store

COLLECTION = "interview_notes"
MAX_NOTE_CHARS = 500
MAX_PENDING = 10


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _prefix(room_id: str) -> str:
    return f"{room_id}--"


async def for_room(room_id: str) -> list[dict[str, Any]]:
    notes = await asyncio.to_thread(doc_store.list_docs_with_prefix, COLLECTION, _prefix(room_id))
    return sorted(notes, key=lambda n: n.get("created_at") or "")


async def pending(room_id: str) -> list[dict[str, Any]]:
    return [n for n in await for_room(room_id) if n.get("status") == "pending"]


async def add(room_id: str, text: str, user: dict[str, Any]) -> dict[str, Any]:
    text = " ".join((text or "").split())[:MAX_NOTE_CHARS]
    if not text:
        raise ValueError("The note is empty.")
    if len(await pending(room_id)) >= MAX_PENDING:
        raise ValueError("There are already several notes waiting. Let the interviewer use them first.")
    note_id = uuid.uuid4().hex[:10]
    note = {
        "id": note_id, "room_id": room_id, "text": text, "status": "pending",
        "author_name": user.get("name") or user.get("email"), "author_email": user.get("email"),
        "author_role": user.get("role"), "created_at": _now(), "applied_turn": None, "applied_at": None,
    }
    await asyncio.to_thread(doc_store.put_doc, COLLECTION, _prefix(room_id) + note_id, note)
    return note


async def withdraw(room_id: str, note_id: str) -> bool:
    doc_id = _prefix(room_id) + note_id
    note = await asyncio.to_thread(doc_store.get_doc, COLLECTION, doc_id)
    if not note or note.get("status") != "pending":
        return False
    await asyncio.to_thread(doc_store.delete_doc, COLLECTION, doc_id)
    return True


async def mark_applied(notes: list[dict[str, Any]], turn: int) -> None:
    """Record that the question for `turn` followed these notes."""
    for note in notes:
        doc_id = _prefix(note["room_id"]) + note["id"]
        current = await asyncio.to_thread(doc_store.get_doc, COLLECTION, doc_id)
        if not current or current.get("status") != "pending":
            continue  # withdrawn meanwhile
        current.update(status="applied", applied_turn=turn, applied_at=_now())
        await asyncio.to_thread(doc_store.put_doc, COLLECTION, doc_id, current)
