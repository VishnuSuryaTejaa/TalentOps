"""Groq client: a short free-tier rate limit is waited out once instead of failing the turn."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.config import settings
from app.services import llm_clients

LIMITED = '{"error":{"message":"Rate limit reached ... Please try again in 1.095s. Need more tokens?"}}'


@pytest.fixture
def groq(monkeypatch):
    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_only")
    monkeypatch.setattr(settings, "LLM_FALLBACK_MODEL", "")
    monkeypatch.setattr(settings, "AI_GATEWAY_API_KEY", "")
    slept: list[float] = []

    async def fake_sleep(seconds):
        slept.append(seconds)
    monkeypatch.setattr(llm_clients.asyncio, "sleep", fake_sleep)

    def install(responses):
        async def post(self, url, json=None, headers=None):
            status, text = responses.pop(0)
            request = httpx.Request("POST", url)
            payload = {"choices": [{"message": {"content": text}}]} if status == 200 else None
            return httpx.Response(status, request=request, json=payload) if payload else httpx.Response(status, request=request, text=text)
        monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return install, slept


def test_short_rate_limit_is_retried_once(groq):
    install, slept = groq
    install([(429, LIMITED), (200, "hello")])
    assert asyncio.run(llm_clients.groq_chat([{"role": "user", "content": "hi"}])) == "hello"
    assert len(slept) == 1 and 1.0 < slept[0] < 1.6


def test_long_rate_limit_fails_fast(groq):
    install, slept = groq
    install([(429, LIMITED.replace("1.095s", "40s"))])
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(llm_clients.groq_chat([{"role": "user", "content": "hi"}]))
    assert slept == []


def test_other_errors_are_not_retried(groq):
    install, slept = groq
    install([(500, "server error")])
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(llm_clients.groq_chat([{"role": "user", "content": "hi"}]))
    assert slept == []
