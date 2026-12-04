"""Evaluator agent: scores a finished interview and stores its scorecard.

It finds the interview's room, session and transcript, runs evaluation v2
(app/agents/evaluator_v2.py: independent judges on different models, quotes verified against
the transcript, every number computed in code) and stores the result in the ``scorecards``
table, one row per interview. If nothing can be scored (no answers, or every judge failed) it
raises instead of storing a made-up score; the interview engine marks the evaluation as failed
and it is retried when the review is opened.
"""
from __future__ import annotations

import logging
from typing import Any

from app.services.database import db

logger = logging.getLogger("talentops.evaluator_agent")

_embedder = None


def _get_embedder():
    global _embedder
    if _embedder is None:
        from app.embeddings.embedder import get_embedder
        _embedder = get_embedder()
    return _embedder


class EvaluatorAgent:
    """Scores completed interview transcripts (evaluation v2)."""

    def __init__(self, run_id: str = "run-eval") -> None:
        self.run_id = run_id

    async def _room(self, interview_id: str) -> dict[str, Any]:
        for column in ("interview_id", "room_id", "candidate_id"):
            try:
                rows = await db.query("interview_rooms", **{column: interview_id})
            except Exception as exc:
                logger.warning("Could not look up interview_rooms by %s for %s: %s", column, interview_id, exc)
                rows = []
            if rows:
                return rows[0]
        return {}

    async def _stored_turns(self, interview_id: str, room_id: str) -> list[dict[str, Any]]:
        """Transcript from the Q&A log, or the interviews table, for interviews without a session."""
        for session_id in dict.fromkeys([interview_id, room_id]):
            try:
                logs = await db.query("interview_qa_logs", session_id=session_id)
            except Exception:
                logs = []
            if logs:
                turns: list[dict[str, Any]] = []
                for log in sorted(logs, key=lambda x: x.get("question_number", 0)):
                    if (log.get("question_text") or "").strip():
                        turns.append({"speaker": "interviewer", "text": log["question_text"].strip()})
                    if (log.get("candidate_answer_transcript") or "").strip():
                        turns.append({"speaker": "candidate", "text": log["candidate_answer_transcript"].strip()})
                return turns
        try:
            chunks = await db.get_transcript_chunks(interview_id)
        except Exception:
            chunks = []
        return [t for t in chunks or [] if isinstance(t, dict) and t.get("text")]

    async def evaluate_transcript(
        self,
        interview_id: str,
        candidate_id: str,
        rubric: dict | None = None,
        transcript_turns: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Evaluate one interview and store its scorecard. Returns the stored payload."""
        from app.agents.evaluator_v2 import evaluate

        rubric = rubric or {}
        room = await self._room(interview_id)
        meta = room.get("metadata") or {}
        session = meta.get("session") if isinstance(meta.get("session"), dict) else {}
        target_interview_id = room.get("interview_id") or interview_id
        candidate_id = room.get("candidate_id") or candidate_id

        turns = [t for t in transcript_turns or [] if isinstance(t, dict) and (t.get("text") or "").strip()]
        if not turns and not session.get("history"):
            turns = await self._stored_turns(target_interview_id, str(room.get("room_id") or interview_id))

        result = await evaluate(
            role_title=rubric.get("role_title") or rubric.get("standard") or meta.get("role_title") or "the role",
            rubric=rubric, session=session, turns=turns,
            kit=meta.get("kit") if isinstance(meta.get("kit"), dict) else None,
        )
        payload: dict[str, Any] = {"candidate_id": candidate_id, "interview_id": target_interview_id, **result}

        # Vector of the candidate's answers, for semantic search only (never for scoring).
        answers = " ".join(r["candidate_answer"] for r in result["full_transcript_evaluations"] if r.get("candidate_answer"))
        if answers:
            try:
                from app.embeddings.store import upsert_embedding
                upsert_embedding(run_id=self.run_id, kind="candidate_interview", ref_id=target_interview_id,
                                 vector=_get_embedder().embed(answers),
                                 metadata={"candidate_id": candidate_id, "char_count": len(answers)})
            except Exception as exc:
                logger.warning("Embedding storage failed for %s: %s", target_interview_id, exc)

        # One scorecard per interview: update it if it exists, insert otherwise.
        scorecard_id = f"sc-{target_interview_id}"
        try:
            existing = await db.query("scorecards", interview_id=target_interview_id)
            if existing:
                stored = await db.update("scorecards", {"interview_id": target_interview_id}, payload)
                scorecard_id = (stored or {}).get("id") or existing[0].get("id") or scorecard_id
            else:
                stored = await db.insert("scorecards", payload)
                scorecard_id = (stored or {}).get("id") or scorecard_id
        except Exception as exc:
            logger.error("Failed to store the scorecard for %s: %s", target_interview_id, exc)
            raise RuntimeError(f"Failed to store scorecard: {exc}") from exc
        payload["scorecard_id"] = scorecard_id

        rec = result["final_recommendation"]
        logger.info("Scorecard for %s (interview %s): %s, overall %s/4, review needed: %s",
                    candidate_id, target_interview_id, rec["hiring_recommendation"], rec["overall_rating"],
                    result["scorecard"]["needs_human_review"])
        return payload
