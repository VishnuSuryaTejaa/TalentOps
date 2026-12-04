"""Groq chat clients."""
import asyncio
import contextvars
import httpx
import itertools
from typing import Any
import logging

from app.config import settings

logger = logging.getLogger("talentops.llm_clients")

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL = "openai/gpt-oss-120b"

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
    # Free-tier rate limits are per minute and often clear within a second or two: when every key
    # is rate-limited with a short wait, wait once and retry instead of failing the turn.
    ok, content, last_error, retry_in = await _attempt_all(ordered_keys, body)
    if ok:
        return content
    if retry_in is not None and retry_in <= RATE_LIMIT_PATIENCE.get():
        logger.info("Groq rate limit: retrying in %.1fs.", retry_in)
        await asyncio.sleep(retry_in + 0.25)
        ok, content, last_error, _ = await _attempt_all(ordered_keys[:1], body)
        if ok:
            return content
    raise last_error or RuntimeError("Groq chat failed with all configured keys.")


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


async def _attempt_all(ordered_keys: list[tuple[int, str]], body: dict) -> tuple[bool, Any, Exception | None, float | None]:
    """Try each key once: (succeeded, reply text, last error, shortest rate-limit wait in seconds)."""
    last_error: Exception | None = None
    shortest: float | None = None
    for attempt, (key_number, key) in enumerate(ordered_keys, start=1):
        headers = {"Authorization": f"Bearer {key}"}
        logger.info("Trying Groq API key %d (%d/%d).", key_number, attempt, len(ordered_keys))

        try:
            async with httpx.AsyncClient(timeout=60) as client:
                r = await client.post(GROQ_URL, json=body, headers=headers)
                r.raise_for_status()
                logger.info("Groq API key %d succeeded.", key_number)
                return True, r.json()["choices"][0]["message"]["content"], None, None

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


