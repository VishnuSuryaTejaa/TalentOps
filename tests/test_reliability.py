"""Item 22, reliability: the model client's fallback chain, and the per-interview metrics built from it."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from app.config import settings
from app.services import llm_clients, llm_metrics

LONG_LIMIT = '{"error":{"message":"Rate limit reached. Please try again in 40s."}}'
USER = [{"role": "user", "content": "hi"}]


@pytest.fixture
def net(monkeypatch):
    """Fake HTTP: `install` takes the replies in order ((status, text)); `seen` lists each request made."""
    monkeypatch.setattr(settings, "GROQ_API_KEY", "gsk_test_only")
    monkeypatch.setattr(settings, "LLM_FALLBACK_MODEL", "openai/gpt-oss-20b")
    monkeypatch.setattr(settings, "AI_GATEWAY_API_KEY", "")
    seen: list[dict] = []

    def install(responses):
        async def post(self, url, json=None, headers=None):
            seen.append({"url": url, "model": json["model"], "auth": headers["Authorization"]})
            status, text = responses.pop(0)
            request = httpx.Request("POST", url)
            if status != 200:
                return httpx.Response(status, request=request, text=text)
            return httpx.Response(200, request=request, json={
                "choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}})
        monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return install, seen


def chat(**kwargs):
    return asyncio.run(llm_clients.groq_chat(USER, **kwargs))


def test_fallback_model_answers_when_the_main_model_is_rate_limited(net):
    install, seen = net
    install([(429, LONG_LIMIT), (200, "from the small model")])
    assert chat() == "from the small model"
    assert [s["model"] for s in seen] == [llm_clients.GROQ_MODEL, "openai/gpt-oss-20b"]


def test_a_call_that_names_its_model_never_changes_model(net):
    """The judges ask for their models by name: a different model would not be the same judge."""
    install, seen = net
    install([(429, LONG_LIMIT)])
    with pytest.raises(httpx.HTTPStatusError):
        chat(model="qwen/qwen3.8-27b")
    assert len(seen) == 1


def test_a_bad_request_is_not_sent_down_another_route(net, monkeypatch):
    install, seen = net
    monkeypatch.setattr(settings, "AI_GATEWAY_API_KEY", "gw_test_only")
    install([(400, "bad request")])
    with pytest.raises(httpx.HTTPStatusError):
        chat()
    assert len(seen) == 1


def test_gateway_is_the_last_route_and_keeps_the_model(net, monkeypatch):
    install, seen = net
    monkeypatch.setattr(settings, "AI_GATEWAY_API_KEY", "gw_test_only")
    install([(503, "down"), (503, "down"), (200, "through the gateway")])
    assert chat() == "through the gateway"
    assert seen[-1] == {"url": llm_clients.GATEWAY_URL, "model": llm_clients.GROQ_MODEL, "auth": "Bearer gw_test_only"}
    install([(503, "down"), (200, "named model, gateway")])        # a named model skips the fallback model only
    assert chat(model="qwen/qwen3.8-27b") == "named model, gateway"
    assert seen[-1]["model"] == "qwen/qwen3.8-27b" and seen[-1]["url"] == llm_clients.GATEWAY_URL


def test_when_every_route_fails_the_first_error_is_raised(net, monkeypatch):
    """Callers read the rate-limit wait from the error, so it must be Groq's, not the last route's."""
    install, _ = net
    monkeypatch.setattr(settings, "AI_GATEWAY_API_KEY", "gw_test_only")
    install([(429, LONG_LIMIT), (500, "small model down"), (502, "gateway down")])
    with pytest.raises(httpx.HTTPStatusError) as caught:
        chat()
    assert caught.value.response.status_code == 429


def test_calls_inside_an_interview_step_are_kept_with_the_interview(net):
    install, _ = net

    @llm_metrics.track("evaluation")
    async def inner(room_id):
        await llm_clients.groq_chat(USER)

    @llm_metrics.track("answer")
    async def step(room_id):
        await llm_clients.groq_chat(USER)
        await inner(room_id)                                   # a step inside a step joins the outer one
        await asyncio.create_task(llm_clients.groq_chat(USER))  # so does a task: rate-limited, small model answers
        try:
            await llm_clients.groq_chat(USER, model="qwen/qwen3.8-27b")
        except httpx.HTTPStatusError:
            pass

    install([(200, "a"), (200, "b"), (429, LONG_LIMIT), (200, "c"), (500, "down")])
    asyncio.run(step("room-1"))
    install([(200, "outside any interview")])
    chat()

    calls = llm_metrics.calls_for("room-1")
    assert len(calls) == 4 and {c["step"] for c in calls} == {"answer"}
    assert llm_metrics.calls_for("room-2") == []
    total = llm_metrics.summary("room-1")
    assert (total["calls"], total["failed"]) == (4, 1)
    assert total["tokens"] == {"in": 300, "out": 60, "total": 360}
    assert total["latency_ms"]["max"] >= total["latency_ms"]["median"] >= 0
    assert [d["kind"] for d in total["degradations"]] == ["failed", "fallback_model"]
    assert total["degradations"][1]["count"] == 1 and "gpt-oss-20b" in total["degradations"][1]["text"]


def test_summary_of_a_clean_interview_and_its_cost():
    calls = [{"ok": True, "model": "openai/gpt-oss-120b", "ms": 800, "tokens_in": 1_000_000, "tokens_out": 0, "step": "answer"},
             {"ok": True, "model": "openai/gpt-oss-20b", "ms": 200, "tokens_in": 0, "tokens_out": 1_000_000, "step": "evaluation"}]
    total = llm_metrics.summarize(calls)
    assert total["degradations"] == [] and total["failed"] == 0
    assert total["cost_usd"] == 0.45 and total["cost_is_rough"] is False        # 0.15 in + 0.30 out
    assert total["by_step"]["evaluation"] == {"calls": 1, "failed": 0, "ms": 200, "tokens": 1_000_000}
    assert llm_metrics.summarize([{"ok": True, "model": "some/new-model", "tokens_in": 10, "tokens_out": 10}])["cost_is_rough"] is True
    assert llm_metrics.summarize([])["latency_ms"] is None


def test_metrics_never_break_the_step(net, monkeypatch):
    install, _ = net

    def broken(*args, **kwargs):
        raise RuntimeError("document store down")
    monkeypatch.setattr(llm_metrics.doc_store, "put_doc", broken)

    @llm_metrics.track("answer")
    async def step(room_id):
        return await llm_clients.groq_chat(USER)

    install([(200, "still answered")])
    assert asyncio.run(step("room-1")) == "still answered"


def test_the_review_endpoint_adds_up_a_real_interview_step(net, monkeypatch):
    """An interview's start is a tracked step: its model call lands with the room, staff can read the
    totals, and a format that could not run here is reported as a degradation."""
    import datetime as dt

    from fastapi.testclient import TestClient

    from app.main import app
    from app.rooms import interview_engine as engine
    from app.services import interview_kits as kits
    from app.services.database import db

    install, _ = net
    db._in_memory["interview_rooms"] = [{
        "room_id": "room-r1", "candidate_id": "cand-1", "interview_id": "iv-1", "room_url": "", "status": "SCHEDULED",
        "metadata": {"role_title": "Backend Engineer", "job_description": "Build APIs.", "candidate_name": "Asha Rao",
                     "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 15,
                     "kit": kits.general_copy("Backend Engineer")}}]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "raw_text": "Built a payments API."}]

    async def no_audio(text):
        return {}

    async def personalize(template, resume, role):
        return await llm_clients.groq_chat(USER)
    monkeypatch.setattr(engine, "_speech", no_audio)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", personalize)

    install([(429, LONG_LIMIT), (200, "Tell me about the payments API you built.")] * 3)
    assert asyncio.run(engine.start("room-r1", consented=True))["status"] == "active"

    client = TestClient(app)
    assert client.get("/api/rooms/room-r1/reliability").status_code in (401, 403)
    token = client.post("/api/auth/login", json={"email": "manager@talentops.local",
                                                 "password": "Test-only-password-123"}).json()["token"]
    out = client.get("/api/rooms/room-r1/reliability", headers={"Authorization": f"Bearer {token}"}).json()
    assert out["calls"] >= 1 and out["failed"] == 0 and "start" in out["by_step"]
    assert [d["kind"] for d in out["degradations"]] == ["fallback_model"]
