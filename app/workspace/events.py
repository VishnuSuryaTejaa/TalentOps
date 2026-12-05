"""Event log and replay for the coding workspace (docs/INTERVIEW_V2_PLAN.md, component C10).

What the candidate did, in order, so a reviewer can replay any moment of the coding stage, and so the
integrity checks (build item 14) can look at pastes and focus changes.

  record_batch()   a batch of browser events: editor changes, file opens, pastes, focus changes,
                   confirmed saves (with the saved file's hash and editor version)
  record_server()  an event the server saw: a test run or a submission, with a snapshot of the code
  timeline()       every event of one workspace, in order, on the server's clock
  documents()      the stored batches themselves, or only those written since a time (the observer's
                   live mirror orders them in the browser, frontend/src/components/workspace/live.js)
  rebuild()        the files at any point: the starting files with the editor changes applied
  verify()         proof that the replay is faithful: every saved version is rebuilt from the
                   recorded changes and its hash compared with the hash the server saved

Storage: the document store, one document per batch (a retried batch replaces itself), keyed
"<scope>:<id>:…" where scope is "iv" (an interview room) or "pr" (a staff practice run).
Editor offsets are UTF-16 code units, as in the browser, so rebuilding works on UTF-16 text.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import time
from typing import Any, Callable

from app.services import doc_store

COLLECTION = "session_events"
CLIENT_TYPES = ("edit", "reload", "open", "create", "delete", "saved", "paste", "focus")
FOCUS_STATES = ("hidden", "visible", "blur", "focus")
MAX_BATCH_EVENTS = 500
MAX_BATCH_BYTES = 256_000
MAX_CHANGE_TEXT = 100_000
LISTING_LIMIT = 1000                     # the document store returns at most this many documents per listing
_CLIENT_ID = re.compile(r"^[A-Za-z0-9_-]{6,40}$")


class EventError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status, self.message = status, message


def _key(scope: str, ident: str) -> str:
    if scope not in ("iv", "pr"):
        raise EventError(400, "Unknown workspace scope.")
    return f"{scope}:{ident}"


def content_hash(text: str) -> str:
    """The same hash the workspace returns for a saved file (SHA-256 of the UTF-8 text, 16 hex)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _int(value: Any, low: int = 0, high: int = 2**53) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise EventError(422, "An event has an invalid number.")
    return value


def _path(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 240 or value.startswith("/") or ".." in value.split("/"):
        raise EventError(422, "An event has an invalid file path.")
    return value


def _clean(event: Any) -> dict[str, Any]:
    """Keep only the known fields of a known event type."""
    if not isinstance(event, dict) or event.get("type") not in CLIENT_TYPES:
        raise EventError(422, "Unknown event type.")
    kind = event["type"]
    out: dict[str, Any] = {"type": kind, "t": _int(event.get("t"))}
    if kind != "focus":
        out["path"] = _path(event.get("path"))
    if kind in ("edit", "reload", "saved") and event.get("v") is not None:
        out["v"] = _int(event.get("v"), 1)
    if kind == "edit":
        changes = event.get("changes")
        if not isinstance(changes, list) or not 1 <= len(changes) <= 200:
            raise EventError(422, "An edit has no changes.")
        out["changes"] = []
        for c in changes:
            text = c.get("x") if isinstance(c, dict) else None
            if not isinstance(text, str) or len(text) > MAX_CHANGE_TEXT:
                raise EventError(422, "An edit has invalid text.")
            out["changes"].append({"o": _int(c.get("o")), "l": _int(c.get("l")), "x": text})
        if "assistant" in (event.get("by"), event.get("src")):   # a suggested change the candidate applied
            out["by"] = "assistant"                    # (assistant.py); not "src", which the timeline sets
        if event.get("u"):                             # an undo or redo: text that was in the file before
            out["u"] = 1
    elif kind == "reload":
        if not isinstance(event.get("content"), str) or len(event["content"]) > 200_000:
            raise EventError(422, "A reload has invalid content.")
        out["content"] = event["content"]
    elif kind == "saved":
        if not isinstance(event.get("hash"), str) or not re.fullmatch(r"[0-9a-f]{16}", event["hash"]):
            raise EventError(422, "A save has an invalid hash.")
        out["hash"] = event["hash"]
    elif kind == "paste":
        out.update(chars=_int(event.get("chars", 0)), lines=_int(event.get("lines", 0)))
    elif kind == "focus":
        if event.get("state") not in FOCUS_STATES:
            raise EventError(422, "A focus event has an invalid state.")
        out["state"] = event["state"]
    return out


def record_batch(scope: str, ident: str, client_id: str, seq: int, sent_at_ms: int, events: list[Any],
                 now_ms: float | None = None, *, collection: str = COLLECTION,
                 clean: Callable[[Any], dict[str, Any]] | None = None) -> dict[str, Any]:
    """Store one batch from the browser. A batch sent again (a retry) replaces itself. Another stream of
    browser events (the integrity monitor's, app/rooms/integrity.py) keeps its own collection and its
    own `clean`."""
    key = _key(scope, ident)
    if not isinstance(client_id, str) or not _CLIENT_ID.match(client_id):
        raise EventError(422, "Invalid client id.")
    seq, sent_at_ms = _int(seq, 1, 1_000_000), _int(sent_at_ms)
    if not isinstance(events, list) or not events:
        raise EventError(422, "The batch has no events.")
    if len(events) > MAX_BATCH_EVENTS or len(json.dumps(events)) > MAX_BATCH_BYTES:
        raise EventError(413, "That batch is too large.")
    kept = [(clean or _clean)(e) for e in events]
    now_ms = time.time() * 1000 if now_ms is None else now_ms
    doc_id = f"{key}:c:{client_id}:{seq:06d}"
    doc = {"id": doc_id, "key": key, "client_id": client_id, "seq": seq, "offset_ms": int(now_ms - sent_at_ms),
           "received_at": dt.datetime.now(dt.timezone.utc).isoformat(), "events": kept}
    doc_store.put_doc(collection, doc_id, doc)
    return {"stored": len(kept)}


def record_server(scope: str, ident: str, event: dict[str, Any], now_ms: float | None = None) -> None:
    key = _key(scope, ident)
    at_ms = int(time.time() * 1000 if now_ms is None else now_ms)
    doc_id = f"{key}:s:{at_ms:015d}:{event.get('type', 'event')}"
    doc_store.put_doc(COLLECTION, doc_id, {"id": doc_id, "key": key, "server": True, "events": [{**event, "at_ms": at_ms}]})


def delete_all(scope: str, ident: str, *, collection: str = COLLECTION) -> None:
    for doc in doc_store.list_docs_with_prefix(collection, _key(scope, ident) + ":"):
        if doc.get("id"):
            doc_store.delete_doc(collection, doc["id"])


def documents(scope: str, ident: str, since: dt.datetime | None = None) -> list[dict[str, Any]]:
    """The stored batches of one workspace, browser and server, or those written at or after `since`."""
    return doc_store.list_docs_with_prefix(COLLECTION, _key(scope, ident) + ":", since)


def timeline(scope: str, ident: str, *, collection: str = COLLECTION) -> dict[str, Any]:
    """Every event in order, each with at_ms on the server's clock. One clock offset per browser
    stream (its smallest batch offset: the least network delay), so a stream's own order is kept."""
    docs = doc_store.list_docs_with_prefix(collection, _key(scope, ident) + ":")
    offsets: dict[str, int] = {}
    for d in docs:
        if not d.get("server"):
            offsets[d["client_id"]] = min(offsets.get(d["client_id"], d["offset_ms"]), d["offset_ms"])
    out = []
    for d in docs:
        if d.get("server"):
            out += [{**e, "src": "server"} for e in d["events"]]
        else:
            off = offsets[d["client_id"]]
            out += [{**e, "at_ms": e["t"] + off, "src": "client", "stream": d["client_id"], "seq": (d["seq"], i)}
                    for i, e in enumerate(d["events"])]
    out.sort(key=lambda e: e["at_ms"])
    # A browser stream's events must stay in the order it recorded them, even where clock estimates
    # would swap two of them: within each stream's positions, put its events back in sequence.
    slots: dict[str, list[int]] = {}
    for i, e in enumerate(out):
        if e["src"] == "client":
            slots.setdefault(e["stream"], []).append(i)
    for positions in slots.values():
        for i, e in zip(positions, sorted((out[i] for i in positions), key=lambda e: e["seq"])):
            out[i] = e
    for e in out:
        e.pop("seq", None)
    return {"events": out, "truncated": len(docs) >= LISTING_LIMIT}


def _apply(text: str, changes: list[dict[str, Any]]) -> str:
    """Apply one editor change event, with offsets in UTF-16 code units (as in the browser)."""
    buf = text.encode("utf-16-le")
    for c in sorted(changes, key=lambda c: c["o"], reverse=True):
        start, end = c["o"] * 2, (c["o"] + c["l"]) * 2
        if end > len(buf):
            raise ValueError("change outside the file")
        buf = buf[:start] + c["x"].encode("utf-16-le") + buf[end:]
    return buf.decode("utf-16-le")


def rebuild(start: dict[str, str], events: list[dict[str, Any]], until_ms: float | None = None) -> dict[str, str]:
    """The project's text files at a point in time (the end, if until_ms is None)."""
    files = dict(start)
    for e in events:
        if until_ms is not None and e["at_ms"] > until_ms:
            break
        kind, path = e["type"], e.get("path")
        try:
            if kind == "edit":
                files[path] = _apply(files.get(path, ""), e["changes"])
            elif kind == "reload":
                files[path] = e["content"]
            elif kind == "create":
                files.setdefault(path, "")
            elif kind == "delete":
                files.pop(path, None)
        except ValueError:
            continue
    return files


def verify(start: dict[str, str], events: list[dict[str, Any]]) -> dict[str, Any]:
    """Rebuild every saved version from the recorded changes and compare its hash with the one the
    server saved. Each editor change and save carries the editor's version of that file, so edits
    typed while a save was in flight don't count against it."""
    files = dict(start)
    history: dict[str, dict[int, str]] = {}          # path -> version -> text, since the last check
    version: dict[str, int] = {}
    checked, mismatches = 0, []
    for e in events:
        if e["src"] != "client":
            continue
        kind, path = e["type"], e.get("path")
        if kind in ("edit", "reload"):
            try:
                files[path] = e["content"] if kind == "reload" else _apply(files.get(path, ""), e["changes"])
            except ValueError:
                mismatches.append({"at_ms": e["at_ms"], "path": path, "reason": "an edit doesn't fit the file"})
                continue
            if e.get("v"):
                version[path] = e["v"]
                history.setdefault(path, {})[e["v"]] = files[path]
        elif kind == "create":
            files.setdefault(path, "")
        elif kind == "delete":
            files.pop(path, None)
        elif kind == "saved":
            checked += 1
            v = e.get("v")
            text = history.get(path, {}).get(v) if v and v != version.get(path) else files.get(path, "")
            if text is None or content_hash(text) != e["hash"]:
                mismatches.append({"at_ms": e["at_ms"], "path": path, "reason": "rebuilt file differs from the saved one"})
            history[path] = {k: t for k, t in history.get(path, {}).items() if v is None or k >= v}
    return {"saves_checked": checked, "matched": checked - sum(1 for m in mismatches if m["reason"].startswith("rebuilt")),
            "mismatches": mismatches[:20], "faithful": checked > 0 and not mismatches}


def replay(scope: str, ident: str, fix: dict[str, Any], flow: dict[str, Any]) -> dict[str, Any]:
    """Everything the replay viewer needs for one workspace."""
    from app.workspace import controller, tasks
    start = tasks.workspace_files(fix["task_id"], [t["bug"] for t in fix["tickets"]], require_validated=False)
    line = timeline(scope, ident)
    # The coding stages the workspace lived through (Fix, then Build), as one stretch of time.
    work = [s for s in flow.get("stages") or [] if s["type"] in controller.WORK_TYPES and s.get("started_at")
            and s.get("end_reason") != "not_available"] or [controller.fix_stage(flow) or {}]
    ids = {s.get("id") for s in work}
    stage_log = [entry for entry in flow.get("log") or [] if entry.get("stage") in ids]
    from app.workspace import assistant
    view = controller.staff_view(fix, flow)
    return {"task": view["task"], "tickets": view["tickets"], "feature": view.get("feature"), "start": start,
            "assistant": {**view["assistant"], "exchanges": assistant.exchanges((scope, ident))},
            "events": line["events"], "truncated": line["truncated"],
            "stage": {"started_at": work[0].get("started_at"), "ended_at": work[-1].get("ended_at"),
                      "end_reason": work[-1].get("end_reason"), "log": stage_log,
                      "types": [s.get("type") for s in work if s.get("type")]},
            "final": {k: (fix.get("final") or {}).get(k) for k in ("changed", "added", "deleted")},
            "verified": verify(start, line["events"])}
