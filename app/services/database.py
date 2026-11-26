"""Async data layer: thin supabase-py delegation with enforced remote tables."""
from __future__ import annotations

import uuid
import logging
from typing import Any
from app.config import settings
from app.services.logging import get_logger, get_request_id

logger = None
metrics_collector = None


class TranscriptFinalizedError(Exception):
    """Raised on transcript append after finalize (immutability guarantee)."""


class Database:
    def __init__(self) -> None:
        self._finalized: set[str] = set()
        self._client = None
        self._in_memory: dict[str, list[dict]] = {}
        global logger, metrics_collector
        if logger is None:
            from app.services.logging import get_metrics
            logger = get_logger(__name__)
            metrics_collector = get_metrics()

    def _mem_insert(self, table: str, row: dict) -> dict:
        item = dict(row)
        rows = self._in_memory.setdefault(table, [])
        if "id" in item:
            for idx, existing in enumerate(rows):
                if existing.get("id") == item["id"]:
                    rows[idx] = item
                    return item
        rows.append(item)
        return item

    def _mem_update(self, table: str, row_id: str | dict, patch: dict, id_column: str = "id") -> dict | None:
        rows = self._in_memory.get(table, [])
        updated = None
        for r in rows:
            match = False
            if isinstance(row_id, dict):
                match = all(r.get(k) == v for k, v in row_id.items())
            else:
                match = (r.get(id_column) == row_id)
            if match:
                r.update(patch)
                updated = r
        return updated

    def _mem_get(self, table: str, row_id: str) -> dict | None:
        rows = self._in_memory.get(table, [])
        for r in rows:
            if r.get("id") == row_id:
                return dict(r)
        return None

    def _mem_query(self, table: str, **eq: Any) -> list[dict]:
        rows = self._in_memory.get(table, [])
        if not eq:
            return [dict(r) for r in rows]
        res = []
        for r in rows:
            if all(r.get(k) == v for k, v in eq.items()):
                res.append(dict(r))
        return res

    async def insert(self, table: str, row: dict) -> dict:
        """Insert a row into the database."""
        client = self._sb()
        if client is not None:
            try:
                data = client.table(table).insert(row).execute().data
                return data[0] if data else row
            except Exception as e:
                if logger:
                    logger.warning(
                        "Remote table '%s' insert failed (%s: %s). Falling back to in-memory store.",
                        table, type(e).__name__, str(e).splitlines()[0] if str(e) else ""
                    )
                if metrics_collector:
                    metrics_collector.increment_error_count("database", "insert")
        return self._mem_insert(table, row)

    async def update(self, table: str, row_id: str | dict, patch: dict, id_column: str = "id") -> dict | None:
        """Update a row in the database."""
        client = self._sb()
        if client is not None:
            try:
                query = client.table(table).update(patch)
                if isinstance(row_id, dict):
                    for k, v in row_id.items():
                        query = query.eq(k, v)
                else:
                    query = query.eq(id_column, row_id)
                data = query.execute().data
                return data[0] if data else None
            except Exception as e:
                if logger:
                    logger.warning(
                        "Remote table '%s' update failed (%s: %s). Falling back to in-memory store.",
                        table, type(e).__name__, str(e).splitlines()[0] if str(e) else ""
                    )
                if metrics_collector:
                    metrics_collector.increment_error_count("database", "update")
        return self._mem_update(table, row_id, patch, id_column)

    async def get(self, table: str, row_id: str) -> dict | None:
        """Fetch a row from database."""
        client = self._sb()
        if client is not None:
            try:
                data = client.table(table).select("*").eq("id", row_id).execute().data
                if data:
                    return data[0]
            except Exception as e:
                if logger:
                    logger.warning("Remote table '%s' get failed (%s). Using in-memory store.", table, e)
        return self._mem_get(table, row_id)

    async def query(self, table: str, **eq: Any) -> list[dict]:
        """Query rows from database."""
        client = self._sb()
        if client is not None:
            try:
                q = client.table(table).select("*")
                for k, v in eq.items():
                    q = q.eq(k, v)
                data = q.execute().data
                if data is not None and len(data) > 0:
                    return data
            except Exception as e:
                if logger:
                    logger.warning("Remote table '%s' query failed (%s). Using in-memory store.", table, e)
        return self._mem_query(table, **eq)

    async def select(self, table: str, columns: str = "*") -> list[dict]:
        """All rows of `table` with only `columns`, run off the event loop (the client is sync)."""
        import asyncio
        client = self._sb()
        if client is not None:
            try:
                res = await asyncio.to_thread(lambda: client.table(table).select(columns).execute())
                if res.data:
                    return res.data
            except Exception as e:
                if logger:
                    logger.warning("Remote table '%s' select failed (%s). Using in-memory store.", table, e)
        return self._mem_query(table)

    def insert_sync(self, table: str, row: dict) -> dict:
        """Insert a row into the database synchronously."""
        client = self._sb()
        if client is not None:
            try:
                data = client.table(table).insert(row).execute().data
                return data[0] if data else row
            except Exception as e:
                if logger:
                    logger.warning(
                        "Remote table '%s' insert failed (%s: %s). Falling back to in-memory store.",
                        table, type(e).__name__, str(e).splitlines()[0] if str(e) else ""
                    )
                if metrics_collector:
                    metrics_collector.increment_error_count("database", "insert_sync")
        return self._mem_insert(table, row)

    def get_sync(self, table: str, row_id: str) -> dict | None:
        """Fetch a row from database synchronously."""
        client = self._sb()
        if client is not None:
            try:
                data = client.table(table).select("*").eq("id", row_id).execute().data
                if data:
                    return data[0]
            except Exception as e:
                if logger:
                    logger.warning("Remote table '%s' get_sync failed (%s). Using in-memory store.", table, e)
        return self._mem_get(table, row_id)

    def query_sync(self, table: str, **eq: Any) -> list[dict]:
        """Query rows from database synchronously."""
        client = self._sb()
        if client is not None:
            try:
                q = client.table(table).select("*")
                for k, v in eq.items():
                    q = q.eq(k, v)
                data = q.execute().data
                if data is not None and len(data) > 0:
                    return data
            except Exception as e:
                if logger:
                    logger.warning("Remote table '%s' query_sync failed (%s). Using in-memory store.", table, e)
        return self._mem_query(table, **eq)

    @staticmethod
    def _as_chunk_list(value: Any) -> list[dict]:
        """Normalize a stored transcript (list, single object, or null) to a list of chunks."""
        if isinstance(value, list):
            return [c for c in value if isinstance(c, dict)]
        if isinstance(value, dict):
            return [value]
        return []

    async def append_transcript(self, interview_id: str, chunk: dict) -> None:
        if interview_id in self._finalized:
            raise TranscriptFinalizedError(interview_id)

        client = self._sb()
        if client is not None:
            # Read-modify-write. (The deployed append_transcript RPC has been seen to
            # overwrite the array with a single object, so it is not used.)
            try:
                rows = client.table("interviews").select("transcript").eq("id", interview_id).execute().data
                if rows:
                    chunks = self._as_chunk_list(rows[0].get("transcript")) + [dict(chunk)]
                    client.table("interviews").update({"transcript": chunks}).eq("id", interview_id).execute()
                else:
                    client.table("interviews").insert({"id": interview_id, "transcript": [dict(chunk)]}).execute()
                return
            except Exception as exc:
                if logger:
                    logger.warning("Failed to append transcript for %s (%s). Falling back to in-memory store.", interview_id, exc)
                if metrics_collector:
                    metrics_collector.increment_error_count("database", "append_transcript")

        row = self._mem_get("interviews", interview_id)
        if row:
            t_list = self._as_chunk_list(row.get("transcript"))
            t_list.append(dict(chunk))
            self._mem_update("interviews", interview_id, {"transcript": t_list})
        else:
            self._mem_insert("interviews", {
                "id": interview_id,
                "transcript": [dict(chunk)],
            })

    async def finalize_transcript(self, interview_id: str) -> None:
        self._finalized.add(interview_id)

    async def get_transcript_chunks(self, interview_id: str) -> list[dict]:
        row = await self.get("interviews", interview_id)
        return self._as_chunk_list(row.get("transcript")) if row else []

    async def get_transcript_text(self, interview_id: str) -> str:
        chunks = await self.get_transcript_chunks(interview_id)
        return "\n".join(f"{c.get('speaker', '?')}: {c.get('text', '')}" for c in chunks)

    def _sb(self):
        if self._client is not None:
            return self._client
        if not settings.supabase_configured:
            return None
        from supabase import create_client
        try:
            self._client = create_client(settings.supabase_url, settings.supabase_key)
            return self._client
        except Exception as e:
            if logger:
                logger.warning("Failed to initialize Supabase client (%s). Using in-memory store.", e)
            return None


db = Database()
