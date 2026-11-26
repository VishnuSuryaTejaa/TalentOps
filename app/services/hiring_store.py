"""Hiring data store: hiring requests, job posts, applications and job-board connections.

Each record is one JSON document in the document store (app/services/doc_store.py):
the Supabase ``app_documents`` table in production, a local file in development. Candidates
themselves stay in the Supabase ``candidates`` table, so the screening/interview pipeline
is unchanged.

Collections: ``requisitions``, ``jobs``, ``applications`` and ``integrations`` (one document
per job board, keyed by provider name).
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import secrets
from typing import Any, Callable

from app.services import doc_store

logger = logging.getLogger("talentops.hiring_store")
COLLECTIONS = ("requisitions", "jobs", "applications", "integrations")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(6)}"


def slugify(text: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (text or "job").lower()).strip("-")[:48] or "job"
    return f"{base}-{secrets.token_hex(3)}"


# ── list collections (requisitions / jobs / applications) ───────────────────

def all_items(collection: str) -> list[dict[str, Any]]:
    items = doc_store.list_docs(collection)
    items.sort(key=lambda i: i.get("created_at") or "")
    return items


def find(collection: str, predicate: Callable[[dict[str, Any]], bool]) -> list[dict[str, Any]]:
    return [item for item in all_items(collection) if predicate(item)]


def get(collection: str, item_id: str) -> dict[str, Any] | None:
    return doc_store.get_doc(collection, item_id)


def insert(collection: str, item: dict[str, Any]) -> dict[str, Any]:
    item.setdefault("created_at", now_iso())
    return doc_store.put_doc(collection, item["id"], item)


def update(collection: str, item_id: str, patch: dict[str, Any] | Callable[[dict[str, Any]], None]) -> dict[str, Any] | None:
    """Merge `patch` into the item (or call it to mutate the item in place)."""
    item = doc_store.get_doc(collection, item_id)
    if item is None:
        return None
    if callable(patch):
        patch(item)
    else:
        item.update(patch)
    item["updated_at"] = now_iso()
    return doc_store.put_doc(collection, item_id, item)


def delete(collection: str, item_id: str) -> None:
    doc_store.delete_doc(collection, item_id)


# ── job-board connections (one document per provider) ───────────────────────

def get_integrations() -> dict[str, Any]:
    return {doc["provider"]: doc["value"] for doc in doc_store.list_docs("integrations") if "provider" in doc}


def set_integration(provider: str, value: dict[str, Any] | None) -> None:
    if value is None:
        doc_store.delete_doc("integrations", provider)
    else:
        doc_store.put_doc("integrations", provider, {"provider": provider, "value": value})
