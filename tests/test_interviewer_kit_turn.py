"""kit_turn() turns raw model output into a safe decision."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.agents import interviewer

CURRENT = {"asked_text": "Tell me about an API you built.", "good_answer": ["Names a real API"], "follow_up_hints": []}


@pytest.fixture
def model(monkeypatch):
    def reply(payload: dict):
        async def fake_chat(messages, **kwargs):
            fake_chat.messages = messages
            return json.dumps(payload)
        monkeypatch.setattr("app.services.llm_clients.groq_chat", fake_chat)
        return fake_chat
    return reply


def _turn(**overrides):
    args = dict(role_title="Backend Engineer", current=CURRENT, answer="I built some APIs.", thread=[],
                follow_ups_used=0, max_follow_ups=2, allow_follow_up=True, next_text="Next question?")
    args.update(overrides)
    return asyncio.run(interviewer.kit_turn(**args))


def test_lead_in_from_the_acknowledgement_field_is_kept(model):
    model({"action": "follow_up", "reason": "vague", "acknowledgement": "You mentioned some APIs,",
           "follow_up": "Can you walk me through one of them in detail?"})
    d = _turn()
    assert d["action"] == "follow_up"
    assert d["follow_up"] == "You mentioned some APIs. Can you walk me through one of them in detail?"


def test_follow_up_with_its_own_lead_in_is_not_doubled(model):
    model({"action": "follow_up", "reason": "vague", "acknowledgement": "Thanks.",
           "follow_up": "So it was mostly internal tools. Which one was hardest to build?"})
    assert _turn()["follow_up"] == "So it was mostly internal tools. Which one was hardest to build?"


def test_follow_up_is_refused_when_not_allowed(model):
    model({"action": "follow_up", "reason": "vague", "acknowledgement": "Okay.", "follow_up": "Tell me more about that one?"})
    d = _turn(allow_follow_up=False)
    assert d["action"] == "next" and d["follow_up"] == ""


def test_unknown_reason_and_questioning_acknowledgement_are_cleaned(model):
    model({"action": "next", "reason": "because", "acknowledgement": "Right, and why was that?", "follow_up": ""})
    d = _turn()
    assert d == {"action": "next", "reason": "sufficient", "acknowledgement": "", "follow_up": ""}


def test_team_notes_are_passed_to_the_model_and_marked(model):
    chat = model({"action": "follow_up", "reason": "vague", "acknowledgement": "",
                  "follow_up": "Interesting choice. How did you test the caching layer?"})
    d = _turn(guidance=["Ask how they tested the caching"])
    assert d["reason"] == "team_note"
    assert "Ask how they tested the caching" in chat.messages[1]["content"]
    assert "<candidate_answer>" in chat.messages[1]["content"]


def test_gap_from_the_assessor_is_explained_to_the_model(model):
    chat = model({"action": "follow_up", "reason": "vague", "acknowledgement": "",
                  "follow_up": "Sounds like a big team effort. What was your own part in it?"})
    d = _turn(gap="team_only")
    assert d["reason"] == "team_only"
    assert "what the team did but not what the candidate personally did" in chat.messages[1]["content"]


def test_judging_acknowledgements_are_dropped(model):
    model({"action": "next", "reason": "sufficient", "acknowledgement": "Sounds like you nailed that one", "follow_up": ""})
    assert _turn()["acknowledgement"] == ""
