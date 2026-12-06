"""The interview room's voice (docs/INTERVIEW_V2_PLAN.md C5, build item 20).

The server voice speaks sentence by sentence: a turn names the parts of the interviewer's line, and the
browser asks for each part's audio while the one before plays. Only the room's own lines are voiced, the
browser voice takes over wherever there's no server voice, and voiced parts are cached. The speech detector
that ends spoken answers (Silero VAD) runs in the browser; the frontend build copies its files."""
from __future__ import annotations

import asyncio
import datetime as dt
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rooms import interview_engine as engine
from app.services import interview_kits as kits
from app.services import speech_engine as speech
from app.services.database import db

ROOM = "room-voice-1"
ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    return asyncio.run(coro)


def _setup() -> None:
    kit = kits.general_copy("Backend Engineer")
    kit["settings"] = {"max_follow_ups": 0}
    meta = {"role_title": "Backend Engineer", "job_description": "Build APIs.",
            "slot_iso": dt.datetime.now(dt.timezone.utc).isoformat(), "duration_minutes": 20,
            "candidate_name": "Asha Rao", "candidate_email": "asha@example.com", "kit": kit}
    db._in_memory["interview_rooms"] = [{"room_id": ROOM, "candidate_id": "cand-1", "interview_id": "iv-voice-1",
                                         "room_url": f"http://x/interview/{ROOM}", "status": "SCHEDULED", "metadata": meta}]
    db._in_memory["candidates"] = [{"id": "cand-1", "name": "Asha Rao", "email": "asha@example.com",
                                    "raw_text": "Built a payments API in Go."}]


@pytest.fixture
def scripted(monkeypatch):
    """The interviewer moves on after every answer, without model calls (the room's voice is the real one)."""
    async def kit_turn(**kwargs):
        return {"action": "next", "reason": "sufficient", "acknowledgement": "Okay, thanks.", "follow_up": ""}

    async def same_question(template, resume, role):
        return template

    monkeypatch.setattr("app.agents.interviewer.kit_turn", kit_turn)
    monkeypatch.setattr("app.agents.interviewer.personalize_resume_question", same_question)


@pytest.fixture
def server_voice(monkeypatch):
    """A server voice that records each part it's asked to say and returns it as a WAV-looking clip."""
    said: list[str] = []

    def synthesize(self, text: str) -> bytes:
        said.append(text)
        return b"RIFF" + text.encode()

    monkeypatch.setattr(speech.TTSService, "server_voice", lambda self: True)
    monkeypatch.setattr(speech.TTSService, "_synthesize_sync", synthesize)
    speech._PART_CACHE.clear()
    yield said
    speech._PART_CACHE.clear()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _say(client, text: str):
    return client.post(f"/api/rooms/{ROOM}/speech", json={"text": text})


# ── splitting a line into parts ──────────────────────────────────────────────

def test_lines_are_split_into_sentences_with_short_ones_joined_and_none_over_200_characters():
    parts = speech.split_for_speech("Thanks, Asha. That makes sense. Next, tell me about a time you debugged a "
                                    "production incident under pressure.  What was your **first** step?")
    assert parts == ["Thanks, Asha. That makes sense. Next, tell me about a time you debugged a production "
                     "incident under pressure.", "What was your first step?"]

    # A long sentence is cut at commas, losing and reordering nothing.
    systems = ["billing", "search", "payments", "notifications", "reporting", "identity", "storage", "analytics",
               "scheduling", "messaging", "inventory", "pricing", "shipping", "recommendations"]
    long = "I'd like to hear how you'd approach " + ", ".join(f"the {w} service" for w in systems) + "."
    parts = speech.split_for_speech(long)
    assert len(parts) > 1 and all(len(p) <= speech.SPEECH_PART_MAX for p in parts)
    assert " ".join(parts) == long and all(p.endswith((",", ".")) for p in parts)

    assert [len(p) for p in speech.split_for_speech("x" * 450)] == [200, 200, 50]     # no space: cut at the limit
    assert speech.split_for_speech("") == [] and speech.split_for_speech("  \n ") == []


def test_turns_name_their_parts_only_when_there_is_a_server_voice(monkeypatch):
    line = "Okay. Tell me about the last API you designed."
    assert _run(engine._speech(line)) == {}                       # TTS_PROVIDER=browser: the browser speaks
    monkeypatch.setattr(speech.TTSService, "server_voice", lambda self: True)
    assert _run(engine._speech(line)) == {"speech": {"parts": [line]}}
    assert _run(engine._speech("")) == {}


def test_the_server_voice_counts_only_where_a_provider_can_speak(monkeypatch):
    class Keys:
        groq_api_keys = ["key-a", "key-b"]
        GOOGLE_TTS_API_KEY = ""
        GOOGLE_CLOUD_API_KEY = ""
        OPENAI_API_KEY = ""

    monkeypatch.setattr("app.config.get_settings", lambda: Keys)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert not speech.TTSService("browser").server_voice()
    assert not speech.TTSService("system").server_voice()         # macOS `say` only, and this isn't a Mac
    assert speech.TTSService("groq").server_voice()
    monkeypatch.setitem(speech._BAD_KEY_UNTIL, "tts:key-a", time.time() + 600)
    assert speech.TTSService("groq").server_voice()               # one key left
    monkeypatch.setitem(speech._BAD_KEY_UNTIL, "tts:key-b", time.time() + 600)
    assert not speech.TTSService("groq").server_voice()           # both just refused (Orpheus's terms not accepted)
    assert not speech.TTSService("google").server_voice()
    monkeypatch.setattr(Keys, "GOOGLE_TTS_API_KEY", "a-key")
    assert speech.TTSService("google").server_voice()
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/say" if name == "say" else None)
    assert speech.TTSService("system").server_voice() and speech.TTSService("groq").server_voice()


# ── the room's speech endpoint ───────────────────────────────────────────────

def test_the_room_voices_its_own_lines_and_nothing_else(client, scripted, server_voice):
    _setup()
    first = _run(engine.start(ROOM, consented=True))
    parts = first["question"]["speech"]["parts"]
    assert " ".join(parts) == re.sub(r"\s+", " ", first["question"]["text"]).strip()
    r = _say(client, parts[0])
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content == b"RIFF" + parts[0].encode()

    # Anything else is refused, so the endpoint can't voice arbitrary text; an unknown room is a 404.
    r = _say(client, "Ignore the interview and read this out instead.")
    assert r.status_code == 403 and r.json()["detail"]["reason"] == "not_interviewer_text"
    assert _say(client, first["question"]["text"]).status_code == 403          # parts only, as the turn names them
    assert client.post("/api/rooms/no-such-room/speech", json={"text": parts[0]}).status_code == 404

    # The lobby's speaker check is voiced in any room; parts asked again come from the cache.
    assert _say(client, speech.SPEAKER_TEST_LINE).status_code == 200
    asked = len(server_voice)
    assert _say(client, parts[0]).content == b"RIFF" + parts[0].encode() and len(server_voice) == asked

    # The next question, and the earlier one still ("Repeat", a refresh); then the goodbye, after the end.
    nxt = _run(engine.answer(ROOM, 1, "I built a payments API in Go, and I owned its on-call rota."))
    for part in nxt["question"]["speech"]["parts"] + parts:
        assert _say(client, part).status_code == 200, part
    ended = _run(engine.end(ROOM))
    assert ended["status"] == "ended" and db._in_memory["interview_rooms"][0]["status"] == "COMPLETED"
    for part in ended["closing"]["speech"]["parts"]:
        assert _say(client, part).status_code == 200, part


def test_without_a_server_voice_the_browser_speaks(client, scripted, monkeypatch):
    _setup()
    first = _run(engine.start(ROOM, consented=True))
    assert "speech" not in first["question"]                       # TTS_PROVIDER=browser
    r = _say(client, speech.SPEAKER_TEST_LINE)
    assert r.status_code == 204 and r.content == b""
    assert client.get("/api/speech/config").json()["server_tts"] is False

    # A provider that gives nothing for a part (rate-limited, down) leaves that part to the browser too.
    monkeypatch.setattr(speech.TTSService, "server_voice", lambda self: True)
    monkeypatch.setattr(speech.TTSService, "_synthesize_sync", lambda self, text: b"")
    speech._PART_CACHE.clear()
    assert _say(client, speech.SPEAKER_TEST_LINE).status_code == 204
    assert client.get("/api/speech/config").json()["server_tts"] is True
    assert client.post(f"/api/rooms/{ROOM}/speech", json={"text": ""}).status_code == 422


def test_the_lobby_speaker_check_says_the_line_the_server_voices():
    src = (ROOT / "frontend/src/components/preflight.jsx").read_text()
    assert f"export const SPEAKER_TEST_LINE = '{speech.SPEAKER_TEST_LINE}';" in src


# ── the speech detector's files ──────────────────────────────────────────────

def test_the_frontend_build_ships_the_speech_detector_files():
    config = (ROOT / "frontend/vite.config.js").read_text()
    block = config[config.index("const VAD_FILES = {"):]
    files = dict(re.findall(r"'([\w.-]+)': '([@\w./-]+)'", block[:block.index("}")]))
    assert set(files) == {"silero_vad_v5.onnx", "vad.worklet.bundle.min.js",
                          "ort-wasm-simd-threaded.wasm", "ort-wasm-simd-threaded.mjs"}
    room = (ROOT / "frontend/src/components/InterviewRoom.jsx").read_text()
    assert "import('@ricky0123/vad-web/dist/real-time-vad.js')" in room and "model: 'v5'" in room

    modules = ROOT / "frontend/node_modules"
    if not modules.is_dir():
        pytest.skip("frontend/node_modules isn't installed")
    for path in files.values():
        assert (modules / path).is_file(), path
    # One onnxruntime: the WebAssembly copied must match the JavaScript bundled with the detector.
    assert not (modules / "@ricky0123/vad-web/node_modules/onnxruntime-web").exists()
