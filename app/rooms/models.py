"""Pydantic models for the self-hosted Interview Room system."""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class RoomStatus(str, Enum):
    SCHEDULED           = "SCHEDULED"
    WAITING             = "WAITING"
    ACTIVE              = "ACTIVE"
    COMPLETED           = "COMPLETED"
    EVALUATION_COMPLETE = "EVALUATION_COMPLETE"
    EVALUATION_FAILED   = "EVALUATION_FAILED"
    USER_ENDED          = "USER_ENDED"   # candidate clicked End Room


class InterviewRoom(BaseModel):
    """Runtime state of a single interview room."""
    room_id:      str
    candidate_id: str
    interview_id: str
    room_url:     str
    status:       RoomStatus = RoomStatus.SCHEDULED
    created_at:   datetime   = Field(default_factory=lambda: datetime.now(timezone.utc))
    started_at:   datetime | None = None
    ended_at:     datetime | None = None
    metadata:     dict[str, Any]  = Field(default_factory=dict)
