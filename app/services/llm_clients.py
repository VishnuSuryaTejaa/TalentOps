"""Groq chat clients, with a fallback chain and per-call metrics.

A call tries every configured Groq key (and waits out a short rate limit once). If that fails for a
reason another route can fix, it goes on to the fallbacks, in order:
1. the fallback model on Groq (LLM_FALLBACK_MODEL), only for calls that did not ask for a model by
   name: Groq's limits are per model, so a second model usually still answers;
2. the same model through Vercel AI Gateway, when AI_GATEWAY_API_KEY is set.
Every call, successful or not, is reported to `llm_metrics` with its time, tokens and route.
"""
import asyncio
import contextvars
import httpx
import itertools
import time
from typing import Any
import logging

from app.config import settings

logger = logging.getLogger("talentops.llm_clients")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"
GATEWAY_URL = "https://ai-gateway.vercel.sh/v1/chat/completions"
NO_FALLBACK_STATUS = {400, 404, 413, 422}   # the request itself is wrong: another route fails the same way

_groq_request_counter = itertools.count()


def _configured_groq_keys() -> list[tuple[int, str]]:
    configured: list[tuple[int, str]] = []
    for key_number, key in enumerate(
        (
            getattr(settings, "GROQ_API_KEY", ""),
            getattr(settings, "GROQ_API_KEY2", ""),
            getattr(settings, "GROQ_API_KEY3", ""),
            getattr(settings, "GROQ_API_KEY4", ""),
        ),
        start=1,
    ):
        key = key.strip()
        if not key or key.startswith("your-") or key.startswith("<"):
            continue
        if not key.startswith("gsk_"):
            logger.warning("Groq API key %d is malformed and will be skipped.", key_number)
            continue
        configured.append((key_number, key))
    return configured


async def groq_chat(messages: list[dict], json_mode: bool = False, max_tokens: int | None = None,
                    temperature: float | None = None, reasoning_effort: str | None = None,
                    model: str | None = None, extra: dict | None = None) -> str:
    groq_keys = _configured_groq_keys()
    if not groq_keys:
        raise ValueError("No Groq API keys configured in environment.")

    _messages = list(messages)
    if json_mode:
        if _messages and _messages[0].get("role") == "system":
            _messages[0] = {"role": "system", "content": _messages[0].get("content", "") + "\n\nReturn valid JSON."}
        else:
            _messages.insert(0, {"role": "system", "content": "Return valid JSON."})

    body: dict = {"model": model or GROQ_MODEL, "messages": _messages}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if max_tokens:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if reasoning_effort:
        body["reasoning_effort"] = reasoning_effort  # "low" | "medium" | "high" (gpt-oss)
    if extra:
        body.update(extra)                            # model-specific options, e.g. reasoning_format

    start_index = next(_groq_request_counter) % len(groq_keys)
    ordered_keys = groq_keys[start_index:] + groq_keys[:start_index]
    started = time.monotonic()
    stats: dict[str, Any] = {"attempts": 0}

    def report(ok: bool, used_model: str, provider: str = "groq", fallback: str | None = None,
               error: Exception | None = None) -> None:
        from app.services import llm_metrics
        usage = stats.get("usage") or {}
        llm_metrics.record({"model": used_model, "asked_model": body["model"], "provider": provider, "ok": ok,
                            "ms": int((time.monotonic() - started) * 1000), "attempts": stats["attempts"],
                            "tokens_in": int(usage.get("prompt_tokens") or 0),
                            "tokens_out": int(usage.get("completion_tokens") or 0),
                            "fallback": fallback, "error": str(error) if error else None})

    # Free-tier rate limits are per minute and often clear within a second or two: when every key
    # is rate-limited with a short wait, wait once and retry instead of failing the turn.
    ok, content, last_error, retry_in = await _attempt_all(ordered_keys, body, stats)
    if ok:
        report(True, body["model"])
        return content
    if retry_in is not None and retry_in <= RATE_LIMIT_PATIENCE.get():
        logger.info("Groq rate limit: retrying in %.1fs.", retry_in)
        await asyncio.sleep(retry_in + 0.25)
        ok, content, last_error, _ = await _attempt_all(ordered_keys[:1], body, stats)
        if ok:
            report(True, body["model"])
            return content

    first_error = last_error
    if _worth_another_route(last_error):
        fallback_model = (getattr(settings, "LLM_FALLBACK_MODEL", "") or "").strip()
        if model is None and fallback_model and fallback_model != body["model"]:
            logger.warning("Groq %s unavailable (%s): trying the fallback model %s.", body["model"], last_error, fallback_model)
            ok, content, last_error, _ = await _attempt_all(ordered_keys, {**body, "model": fallback_model}, stats)
            if ok:
                report(True, fallback_model, fallback="model")
                return content
        gateway_key = (getattr(settings, "AI_GATEWAY_API_KEY", "") or "").strip()
        if gateway_key:
            gateway_model = (getattr(settings, "AI_GATEWAY_MODEL", "") or "").strip() or body["model"]
            logger.warning("Groq unavailable (%s): trying AI Gateway with %s.", last_error, gateway_model)
            ok, content, last_error, _ = await _attempt_all([(0, gateway_key)], {**body, "model": gateway_model}, stats,
                                                            url=GATEWAY_URL, name="AI Gateway")
            if ok:
                report(True, gateway_model, provider="ai_gateway", fallback="provider")
                return content
    error = first_error or last_error or RuntimeError("Groq chat failed with all configured keys.")
    report(False, body["model"], error=error)
    raise error


def _worth_another_route(error: Exception | None) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code not in NO_FALLBACK_STATUS
    return True


MAX_RATE_LIMIT_WAIT_SEC = 3.0
# How long a rate-limited call may wait for Groq's limit to reset. Live interview turns keep the
# default (a few seconds); batch jobs such as the golden-set run set it higher for their calls.
RATE_LIMIT_PATIENCE: contextvars.ContextVar[float] = contextvars.ContextVar(
    "groq_rate_limit_patience", default=MAX_RATE_LIMIT_WAIT_SEC)


def _retry_after(error: Exception | None) -> float | None:
    """Seconds Groq asks us to wait after a 429, from the header or the message."""
    if not isinstance(error, httpx.HTTPStatusError) or error.response.status_code != 429:
        return None
    header = error.response.headers.get("retry-after")
    try:
        if header:
            return float(header)
    except ValueError:
        pass
    import re
    found = re.search(r"try again in ([\d.]+)\s*(ms|s)", error.response.text or "")
    if not found:
        return None
    value = float(found.group(1))
    return value / 1000 if found.group(2) == "ms" else value


async def _attempt_all(ordered_keys: list[tuple[int, str]], body: dict, stats: dict | None = None, *,
                       url: str = GROQ_URL, name: str = "Groq") -> tuple[bool, Any, Exception | None, float | None]:
    """Try each key once: (succeeded, reply text, last error, shortest rate-limit wait in seconds)."""
    last_error: Exception | None = None
    shortest: float | None = None
    for attempt, (key_number, key) in enumerate(ordered_keys, start=1):
        headers = {"Authorization": f"Bearer {key}"}
        logger.info("Trying %s API key %d (%d/%d).", name, key_number, attempt, len(ordered_keys))
        if stats is not None:
            stats["attempts"] = stats.get("attempts", 0) + 1

        try:
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.post(url, json=body, headers=headers)
                r.raise_for_status()
                logger.info("%s API key %d succeeded.", name, key_number)
                data = r.json()
                if stats is not None:
                    stats["usage"] = data.get("usage") or {}
                return True, data["choices"][0]["message"]["content"], None, None

        except httpx.HTTPStatusError as e:
            last_error = e
            logger.warning(
                "Groq API key %d failed with HTTP %d: %s; trying the next configured key.",
                key_number,
                e.response.status_code,
                e.response.text
            )
            wait = _retry_after(e)
            if wait is not None:
                shortest = wait if shortest is None else min(shortest, wait)

        except Exception as e:
            last_error = e
            logger.warning("Groq API key %d connection error: %s; trying the next key.", key_number, e)

    return False, None, last_error, shortest


