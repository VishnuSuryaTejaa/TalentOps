"""Small JSON document store for app data that isn't in the main relational tables.

Used for staff accounts (app/auth.py) and hiring data (app/services/hiring_store.py):
hiring requests, job posts, applications and job-board connections.

Backends
────────
* Supabase table ``app_documents`` (namespace, collection, id, data JSONB) — used whenever
  Supabase is configured and the table exists. Works on serverless hosts such as Vercel,
  where the filesystem is read-only and every request may hit a different instance.
  The table has row-level security with no policies, so only the server's service-role
  key can read it (see supabase/migrations/20261125000000_app_documents.sql).
* A local JSON file (``data/documents.json``) — only for local development without the
  table. Refused on Vercel, where it would silently lose data.

``namespace`` keeps local development data ("dev") apart from production ("prod") when both
point at the same Supabase project.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from app.config import settings

logger = logging.getLogger("talentops.doc_store")

TABLE = "app_documents"
_lock = threading.RLock()


class DocStoreUnavailable(RuntimeError):
    """The configured storage can't be used (e.g. table missing on a serverless host)."""


def _now() -> str:
    import datetime as dt
    return dt.datetime.now(dt.timezone.utc).isoformat()


# ── backends ─────────────────────────────────────────────────────────────────

class _SupabaseBackend:
    name = "supabase"

    def __init__(self, client: Any, namespace: str) -> None:
        self.client = client
        self.ns = namespace

    def _table(self):
        return self.client.table(TABLE)

    def list(self, collection: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        start, page = 0, 1000
        while True:
            res = (self._table().select("id,data").eq("namespace", self.ns).eq("collection", collection)
                   .order("created_at").range(start, start + page - 1).execute())
            batch = res.data or []
            rows.extend(batch)
            if len(batch) < page:
                break
            start += page
        return [r["data"] for r in rows]

    def list_prefix(self, collection: str, prefix: str) -> list[dict[str, Any]]:
        safe = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        res = (self._table().select("id,data").eq("namespace", self.ns).eq("collection", collection)
               .like("id", f"{safe}%").order("created_at").limit(1000).execute())
        return [r["data"] for r in (res.data or [])]

    def get(self, collection: str, doc_id: str) -> dict[str, Any] | None:
        res = (self._table().select("data").eq("namespace", self.ns).eq("collection", collection)
               .eq("id", doc_id).limit(1).execute())
        return (res.data or [{}])[0].get("data") if res.data else None

    def put(self, collection: str, doc_id: str, data: dict[str, Any]) -> None:
        self._table().upsert({
            "namespace": self.ns, "collection": collection, "id": doc_id,
            "data": data, "updated_at": _now(),
        }, on_conflict="namespace,collection,id").execute()

    def delete(self, collection: str, doc_id: str) -> None:
        self._table().delete().eq("namespace", self.ns).eq("collection", collection).eq("id", doc_id).execute()


class _FileBackend:
    name = "file"

    def __init__(self, path: Path, namespace: str) -> None:
        self.path = path
        self.ns = namespace

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text())
        except Exception as exc:
            logger.error("Could not read %s: %s", self.path, exc)
            return {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, default=str))
        os.replace(tmp, self.path)          # atomic: never leaves a half-written file

    def _bucket(self, data: dict[str, Any], collection: str) -> dict[str, Any]:
        return data.setdefault(self.ns, {}).setdefault(collection, {})

    def list(self, collection: str) -> list[dict[str, Any]]:
        with _lock:
            return list(self._bucket(self._load(), collection).values())

    def list_prefix(self, collection: str, prefix: str) -> list[dict[str, Any]]:
        with _lock:
            return [v for k, v in self._bucket(self._load(), collection).items() if k.startswith(prefix)]

    def get(self, collection: str, doc_id: str) -> dict[str, Any] | None:
        with _lock:
            return self._bucket(self._load(), collection).get(doc_id)

    def put(self, collection: str, doc_id: str, data: dict[str, Any]) -> None:
        with _lock:
            all_data = self._load()
            self._bucket(all_data, collection)[doc_id] = data
            self._save(all_data)

    def delete(self, collection: str, doc_id: str) -> None:
        with _lock:
            all_data = self._load()
            self._bucket(all_data, collection).pop(doc_id, None)
            self._save(all_data)


_backend: Any = None
_backend_checked_at = 0.0


def _table_exists(client: Any) -> bool:
    try:
        client.table(TABLE).select("id").limit(1).execute()
        return True
    except Exception as exc:  # PGRST205 / 42P01: table not found; 401/403: wrong key
        logger.warning("app_documents table not usable: %s", str(exc)[:200])
        return False


def backend() -> Any:
    """Pick (and cache) the storage backend."""
    global _backend, _backend_checked_at
    if _backend is not None and (_backend.name == "supabase" or time.time() - _backend_checked_at < 60):
        return _backend
    with _lock:
        if _backend is not None and (_backend.name == "supabase" or time.time() - _backend_checked_at < 60):
            return _backend
        _backend_checked_at = time.time()
        ns = settings.data_namespace
        if settings.supabase_configured:
            from app.services.database import db
            client = db._sb()
            if client is not None and _table_exists(client):
                _backend = _SupabaseBackend(client, ns)
                logger.info("Document store: Supabase table %s (namespace %r)", TABLE, ns)
                return _backend
        if settings.on_vercel:
            raise DocStoreUnavailable(
                "Database table app_documents is missing or not readable. Run "
                "supabase/migrations/20261125000000_app_documents.sql and set SUPABASE_SERVICE_ROLE_KEY.")
        path = Path(getattr(settings, "DOCUMENTS_FILE", "") or "data/documents.json")
        if _backend is None or _backend.name != "file":
            logger.warning("Document store: local file %s (namespace %r) — Supabase table not available", path, ns)
        _backend = _FileBackend(path, ns)
        return _backend


def backend_name() -> str:
    try:
        return backend().name
    except DocStoreUnavailable:
        return "unavailable"


# ── public API ───────────────────────────────────────────────────────────────

def list_docs(collection: str) -> list[dict[str, Any]]:
    return copy.deepcopy(backend().list(collection))


def list_docs_with_prefix(collection: str, prefix: str) -> list[dict[str, Any]]:
    """Documents whose id starts with `prefix` (e.g. every note for one interview room)."""
    return copy.deepcopy(backend().list_prefix(collection, prefix))


def get_doc(collection: str, doc_id: str) -> dict[str, Any] | None:
    doc = backend().get(collection, doc_id)
    return copy.deepcopy(doc) if doc is not None else None


def put_doc(collection: str, doc_id: str, data: dict[str, Any]) -> dict[str, Any]:
    backend().put(collection, doc_id, data)
    return copy.deepcopy(data)


def delete_doc(collection: str, doc_id: str) -> None:
    backend().delete(collection, doc_id)
