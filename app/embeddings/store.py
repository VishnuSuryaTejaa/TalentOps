"""Vector persistence for embedding pipeline."""
from __future__ import annotations

import logging
from typing import Any

from app.embeddings.embedder import cosine
from app.supabase_client import _get_client

logger = logging.getLogger("talentops.embeddings.store")


_in_memory_embeddings: dict[str, list[dict]] = {}


def upsert_embedding(run_id: str, kind: str, ref_id: str, vector: list[float], metadata: dict) -> None:
    client = _get_client()
    row = {"run_id": run_id, "kind": kind, "ref_id": ref_id, "embedding": vector, "metadata": metadata}
    if client is not None:
        try:
            client.table("embeddings").upsert(row, on_conflict="run_id,kind,ref_id").execute()
            return
        except Exception:
            try:
                client.table("embeddings").insert(row).execute()
                return
            except Exception as insert_exc:
                logger.warning("Remote 'embeddings' table insert failed (%s). Falling back to in-memory vector store.", type(insert_exc).__name__)

    # In-memory vector store fallback
    store = _in_memory_embeddings.setdefault(run_id, [])
    for idx, item in enumerate(store):
        if item.get("kind") == kind and item.get("ref_id") == ref_id:
            store[idx] = row
            return
    store.append(row)


def match(run_id: str, query_vector: list[float], kind: str, top_k: int) -> list[dict]:
    client = _get_client()
    if client is not None:
        try:
            resp = client.rpc(
                "match_embeddings",
                {"p_run_id": run_id, "p_kind": kind, "p_query": query_vector, "p_top_k": top_k},
            ).execute()
            if resp.data:
                return resp.data
        except Exception as exc:
            logger.warning("Supabase match_embeddings RPC failed (%s). Falling back to in-memory vector matching.", exc)

    # In-memory cosine similarity matching
    candidates = [
        item for item in _in_memory_embeddings.get(run_id, [])
        if item.get("kind") == kind
    ]
    scored = []
    for c in candidates:
        sim = cosine(query_vector, c.get("embedding", []))
        scored.append({
            "ref_id": c.get("ref_id"),
            "score": round(sim, 3),
            "metadata": c.get("metadata", {}),
        })
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:top_k]
