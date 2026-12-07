"""Per-interview model metrics: what each model call cost in time and tokens, and what went wrong.

Every chat call goes through `llm_clients.groq_chat`, which reports here once per call. A call made
while an interview step is running (`track`) is kept with that interview: the step's calls are written
as one document when the step ends, so a turn costs one extra write, not one per call. Calls made
outside an interview (drafting a kit, screening) are only logged.

`summary(room_id)` adds an interview's calls up for the review page: how many calls, how long the
candidate waited for them, the tokens, an estimated cost, and the degradations: calls that failed,
and calls answered by a fallback model or through the fallback provider.
"""
from __future__ import annotations

import contextvars
import datetime as dt
import functools
import logging
import uuid
from typing import Any, Awaitable, Callable

from app.services import doc_store

logger = logging.getLogger("talentops.llm_metrics")

COLLECTION = "llm_calls"
MAX_ERROR_CHARS = 160

# US dollars per million tokens (input, output): the providers' list prices, used for an estimate only.
# The free tier costs nothing; the estimate says what the same interview would cost on a paid plan.
PRICES: dict[str, tuple[float, float]] = {
    "openai/gpt-oss-120b": (0.15, 0.60),
    "openai/gpt-oss-20b": (0.075, 0.30),
}
DEFAULT_PRICE = (0.30, 0.60)       # a model missing from the table: counted at this rate and marked as a guess

_scope: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("llm_metrics_scope", default=None)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def record(call: dict[str, Any]) -> None:
    """One finished model call. Never raises: metrics must not break an interview."""
    try:
        scope = _scope.get()
        call = {**call, "at": _now()}
        if call.get("error"):
            call["error"] = str(call["error"])[:MAX_ERROR_CHARS]
        if scope is not None:
            scope["calls"].append(call)
        logger.info("llm call model=%s provider=%s ok=%s ms=%s in=%s out=%s fallback=%s room=%s step=%s",
                    call.get("model"), call.get("provider"), call.get("ok"), call.get("ms"),
                    call.get("tokens_in"), call.get("tokens_out"), call.get("fallback") or "-",
                    (scope or {}).get("room_id") or "-", (scope or {}).get("step") or "-")
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not record a model call: %s", exc)


def _flush(scope: dict[str, Any]) -> None:
    if not scope["calls"]:
        return
    try:
        doc_id = f"{scope['room_id']}:{_now()}:{uuid.uuid4().hex[:6]}"
        doc_store.put_doc(COLLECTION, doc_id, {"room_id": scope["room_id"], "step": scope["step"],
                                               "at": _now(), "calls": scope["calls"]})
    except Exception as exc:
        logger.warning("Could not save model metrics for room %s: %s", scope.get("room_id"), exc)


def track(step: str) -> Callable[[Callable[..., Awaitable[Any]]], Callable[..., Awaitable[Any]]]:
    """Decorator for an interview step whose first argument is the room id: the model calls it makes
    are kept with that interview. A step that runs inside another tracked step joins the outer one."""
    def wrap(fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(fn)
        async def inner(room_id: str, *args: Any, **kwargs: Any) -> Any:
            if _scope.get() is not None:
                return await fn(room_id, *args, **kwargs)
            scope = {"room_id": str(room_id), "step": step, "calls": []}
            token = _scope.set(scope)
            try:
                return await fn(room_id, *args, **kwargs)
            finally:
                _scope.reset(token)
                _flush(scope)
        return inner
    return wrap


def _cost(model: str, tokens_in: int, tokens_out: int) -> tuple[float, bool]:
    price = PRICES.get(model)
    rate_in, rate_out = price or DEFAULT_PRICE
    return (tokens_in * rate_in + tokens_out * rate_out) / 1_000_000, price is None


def _percentile(values: list[int], q: float) -> int:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def summarize(calls: list[dict[str, Any]]) -> dict[str, Any]:
    """Totals for a list of calls ({model, provider, ok, ms, tokens_in, tokens_out, fallback, step})."""
    done = [c for c in calls if c.get("ok")]
    failed = [c for c in calls if not c.get("ok")]
    times = [int(c.get("ms") or 0) for c in done]
    tokens_in = sum(int(c.get("tokens_in") or 0) for c in done)
    tokens_out = sum(int(c.get("tokens_out") or 0) for c in done)
    cost, guessed = 0.0, False
    by_step: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    for c in calls:
        step = by_step.setdefault(c.get("step") or "other", {"calls": 0, "failed": 0, "ms": 0, "tokens": 0})
        step["calls"] += 1
        if not c.get("ok"):
            step["failed"] += 1
            continue
        used = int(c.get("tokens_in") or 0) + int(c.get("tokens_out") or 0)
        step["ms"] += int(c.get("ms") or 0)
        step["tokens"] += used
        model = by_model.setdefault(c.get("model") or "unknown", {"calls": 0, "tokens": 0})
        model["calls"] += 1
        model["tokens"] += used
        part, guess = _cost(c.get("model") or "", int(c.get("tokens_in") or 0), int(c.get("tokens_out") or 0))
        cost += part
        guessed = guessed or guess

    degradations: list[dict[str, Any]] = []
    if failed:
        degradations.append({"kind": "failed", "count": len(failed),
                             "text": f"{len(failed)} model call{'s' if len(failed) != 1 else ''} failed on every "
                                     "key and route. Where that happened the interview used its prepared wording, "
                                     "or the step was retried.",
                             "example": failed[-1].get("error") or ""})
    other_model = [c for c in done if c.get("fallback") == "model"]
    if other_model:
        names = sorted({c.get("model") or "" for c in other_model})
        degradations.append({"kind": "fallback_model", "count": len(other_model),
                             "text": f"{len(other_model)} call{'s were' if len(other_model) != 1 else ' was'} answered "
                                     f"by the fallback model ({', '.join(names)}) because the usual model was "
                                     "unavailable."})
    other_route = [c for c in done if c.get("fallback") == "provider"]
    if other_route:
        degradations.append({"kind": "fallback_provider", "count": len(other_route),
                             "text": f"{len(other_route)} call{'s' if len(other_route) != 1 else ''} went through the "
                                     "fallback provider (AI Gateway) because Groq was unavailable."})
    waited = [c for c in done if int(c.get("attempts") or 1) > 1]
    return {
        "calls": len(calls), "failed": len(failed), "retried": len(waited),
        "latency_ms": ({"median": _percentile(times, 0.5), "p95": _percentile(times, 0.95), "max": max(times),
                        "total": sum(times)} if times else None),
        "tokens": {"in": tokens_in, "out": tokens_out, "total": tokens_in + tokens_out},
        "cost_usd": round(cost, 4), "cost_is_rough": guessed,
        "by_step": by_step, "by_model": by_model, "degradations": degradations,
    }


def calls_for(room_id: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for doc in sorted(doc_store.list_docs_with_prefix(COLLECTION, f"{room_id}:"), key=lambda d: d.get("at") or ""):
        calls.extend({**c, "step": doc.get("step")} for c in doc.get("calls") or [])
    return calls


def summary(room_id: str) -> dict[str, Any]:
    return summarize(calls_for(str(room_id)))
