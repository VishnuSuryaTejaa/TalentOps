"""Interview room records: create, update and look up rooms in the database.

Rooms are plain rows in ``interview_rooms``; nothing is kept in server memory, so any
server instance can serve any room (the live conversation itself is handled by
app/rooms/interview_engine.py, one request per turn).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from app.rooms.models import InterviewRoom, RoomStatus
from app.services.database import db
from app.supabase_client import log_event

logger = logging.getLogger("talentops.room_manager")


class RoomManager:
    """Thin, stateless helper around the interview_rooms table."""

    async def create_room(
        self,
        candidate_id: str,
        interview_id: str,
        run_id: str = "run-manual",
        metadata: dict[str, Any] | None = None,
    ) -> InterviewRoom:
        """Create a room with an unguessable id and persist it."""
        from app.config import get_settings
        settings = get_settings()

        room_id = str(uuid.uuid4())
        room_url = f"{settings.ROOM_BASE_URL.rstrip('/')}/interview/{room_id}"
        room = InterviewRoom(
            room_id=room_id, candidate_id=candidate_id, interview_id=interview_id,
            room_url=room_url, status=RoomStatus.SCHEDULED, metadata=metadata or {},
        )
        try:
            await db.insert("interview_rooms", {
                "room_id": room_id, "candidate_id": candidate_id, "interview_id": interview_id,
                "room_url": room_url, "status": RoomStatus.SCHEDULED.value, "metadata": metadata or {},
            })
        except Exception as exc:
            logger.warning("Failed to persist room %s: %s", room_id, exc)
        log_event(run_id=run_id, source="room_manager", event_type="room_created",
                  payload={"room_id": room_id, "interview_id": interview_id, "room_url": room_url})
        logger.info("Room created: %s → %s", room_id, room_url)
        return room

    async def load_room(self, room_id: str) -> InterviewRoom | None:
        try:
            rows = await db.query("interview_rooms", room_id=room_id)
        except Exception as exc:
            logger.warning("Failed to load room %s: %s", room_id, exc)
            return None
        if not rows:
            return None
        r = rows[0]
        try:
            status = RoomStatus(r.get("status") or RoomStatus.SCHEDULED.value)
        except ValueError:
            status = RoomStatus.COMPLETED
        return InterviewRoom(room_id=str(r["room_id"]), candidate_id=r["candidate_id"],
                             interview_id=r["interview_id"], room_url=r.get("room_url", ""),
                             status=status, metadata=r.get("metadata") or {})

    async def update_status(self, room_id: str, status: RoomStatus) -> None:
        # The DB enum only has SCHEDULED/WAITING/ACTIVE/COMPLETED
        db_status = status.value if status in (
            RoomStatus.SCHEDULED, RoomStatus.WAITING, RoomStatus.ACTIVE, RoomStatus.COMPLETED
        ) else "COMPLETED"
        patch: dict[str, Any] = {"status": db_status}
        now = datetime.now(timezone.utc).isoformat()
        if db_status == "ACTIVE":
            patch["started_at"] = now
        elif db_status == "COMPLETED":
            patch["ended_at"] = now
        try:
            await db.update("interview_rooms", {"room_id": room_id}, patch)
        except Exception as exc:
            logger.warning("Failed to persist room status for %s: %s", room_id, exc)

    async def update_metadata(self, room_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Merge `patch` into the room's metadata without clobbering other keys."""
        rows = await db.query("interview_rooms", room_id=room_id)
        merged = {**((rows[0].get("metadata") if rows else None) or {}), **patch}
        try:
            await db.update("interview_rooms", {"room_id": room_id}, {"metadata": merged})
        except Exception as exc:
            logger.warning("Failed to persist metadata for room %s: %s", room_id, exc)
        return merged

    async def close_room(self, room_id: str, ended_by: str = "recruiter") -> dict[str, Any]:
        """Staff end an interview: finish it (if it's still running) and score it."""
        from app.rooms import interview_engine
        result = await interview_engine.end(room_id, reason=f"ended_by_{ended_by}", ended_by=ended_by)
        evaluation = await interview_engine.evaluate_room(room_id)
        return {**result, "evaluation": evaluation.get("status")}


DEFAULT_COMPETENCIES = [
    {"competency_id": "technical_depth", "keywords": ["architecture", "design", "implementation", "performance"]},
    {"competency_id": "problem_solving", "keywords": ["debug", "trade-off", "approach", "optimize"]},
    {"competency_id": "experience_relevance", "keywords": ["project", "built", "led", "production"]},
    {"competency_id": "communication", "keywords": ["explain", "team", "stakeholder", "collaborate"]},
]


async def load_room_rubric(room: InterviewRoom) -> dict[str, Any]:
    """Build the evaluation/interview rubric for a room.

    Priority: rubric stored on the room → the pipeline run's `rubrics` row →
    the role title / JD that HR entered when scheduling.
    """
    meta = room.metadata or {}
    kit = meta.get("kit")
    if isinstance(kit, dict) and kit.get("competencies"):
        role_title = meta.get("role_title") or "this role"
        return {
            "standard": role_title,
            "role_title": role_title,
            "jd": meta.get("job_description") or role_title,
            "role_id": meta.get("role_id", "r-default"),
            "competencies": [
                {"competency_id": c["id"], "name": c.get("name") or c["id"], "description": c.get("description", ""),
                 "weight": c.get("weight"), "must_have": bool(c.get("must_have")), "anchors": c.get("anchors") or {},
                 "keywords": []}
                for c in kit["competencies"]
            ],
            "kit": {"version": kit.get("version"), "hash": kit.get("hash"), "origin": kit.get("origin")},
        }
    if isinstance(meta.get("rubric"), dict) and meta["rubric"].get("competencies"):
        return meta["rubric"]

    role_title = meta.get("role_title") or ""
    jd = meta.get("job_description") or ""
    competencies: list[dict[str, Any]] = []
    run_id = meta.get("run_id")
    if run_id:
        try:
            rows = await db.query("rubrics", run_id=run_id)
            if rows:
                role_title = role_title or rows[0].get("role_title") or ""
                jd = jd or rows[0].get("standard") or ""
                competencies = rows[0].get("competencies") or []
        except Exception as exc:
            logger.warning("Could not load rubric for run %s: %s", run_id, exc)

    role_title = role_title or f"Role ({meta.get('role_id', 'general')})"
    return {
        "standard": role_title,
        "role_title": role_title,
        "jd": jd or role_title,
        "role_id": meta.get("role_id", "r-default"),
        "competencies": competencies or DEFAULT_COMPETENCIES,
    }


# Singleton instance shared across the application
room_manager = RoomManager()
