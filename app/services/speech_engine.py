"""Speech Engine (STT & TTS) with non-blocking async execution.

STT providers (resolved automatically, in order):
  1. "deepgram" — Deepgram Nova-2 REST API (needs DEEPGRAM_API_KEY)
  2. "whisper"  — Groq Whisper large-v3-turbo (needs any working GROQ_API_KEY*)
  3. "browser"  — no server STT; the client falls back to the Web Speech API

  STT_PROVIDER=system/auto picks the first one that is configured.

TTS providers (each falls back to the next on failure):
  "groq"    — Groq Orpheus (needs terms accepted in the Groq console)
  "google"  — Google Cloud TTS (needs GOOGLE_TTS_API_KEY)
  "openai"  — OpenAI tts-1 (needs OPENAI_API_KEY)
  "system"  — macOS `say` when the server runs on a Mac
  "browser" — no server voice
  If every provider returns nothing, the client speaks the text with the
  browser's speechSynthesis API.

The interview room speaks sentence by sentence (docs/INTERVIEW_V2_PLAN.md C5): a turn names the parts of
the interviewer's line (split_for_speech), and the browser asks for each part's audio while the one before
plays (POST /api/rooms/{room_id}/speech), so the first words start before the last are synthesized. A part
the server can't voice is spoken by the browser, with the rest of the line.
"""
from __future__ import annotations

import asyncio
import base64
import html
import logging
import re
from collections import OrderedDict
from typing import Any

logger = logging.getLogger("talentops.speech_engine")

# Whisper is known to hallucinate these on near-silent clips.
# Groq keys that recently returned 401/403/"restricted" are skipped for a while.
_BAD_KEY_UNTIL: dict[str, float] = {}
_BAD_KEY_TTL_SEC = 600

_WHISPER_SILENCE_HALLUCINATIONS = {
    "thank you.", "thank you", "thanks for watching!", "thanks for watching.",
    "you", ".", "bye.", "bye", "thank you very much.",
}


def _detect_audio_content_type(audio_bytes: bytes) -> str:
    """Detect audio container format from header bytes."""
    if audio_bytes.startswith(b"RIFF"):
        return "audio/wav"
    if audio_bytes.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    if audio_bytes.startswith(b"OggS"):
        return "audio/ogg"
    if audio_bytes.startswith(b"ID3") or audio_bytes[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if audio_bytes.startswith(b"fLaC"):
        return "audio/flac"
    if audio_bytes[4:8] == b"ftyp":
        return "audio/mp4"
    return "application/octet-stream"


def detect_audio_mime(audio_bytes: bytes) -> str:
    mime = _detect_audio_content_type(audio_bytes)
    return "audio/wav" if mime == "application/octet-stream" else mime


def _clean_for_speech(text: str) -> str:
    return re.sub(r"[*_#`]", "", text or "").strip()


# Spoken-English rewrites so written shorthand doesn't get read out literally.
_SPOKEN = [
    (r"\be\.g\.,?", "for example,"), (r"\bi\.e\.,?", "that is,"), (r"\betc\.", "and so on."),
    (r"\bvs\.?\b", "versus"), (r"\s&\s", " and "), (r"\bCI/CD\b", "C I C D"),
    (r"(?<=\w)/(?=\w)", " or "), (r"\bSQL\b", "sequel"), (r"\bk8s\b", "Kubernetes"),
    (r"\s*[—–]\s*", ", "), (r"\s*\(([^)]{1,80})\)", r", \1,"), (r"\s{2,}", " "),
]

# Natural-sounding macOS voices, best first. Premium/Enhanced voices are neural and far
# less robotic than the compact defaults; they're installed from System Settings →
# Accessibility → Spoken Content → System Voice → Manage Voices.
_PREFERRED_VOICES = [
    "Ava (Premium)", "Zoe (Premium)", "Evan (Premium)", "Nathan (Premium)", "Joelle (Premium)",
    "Noelle (Premium)", "Tom (Premium)", "Susan (Premium)", "Allison (Premium)", "Serena (Premium)",
    "Jamie (Premium)", "Isha (Premium)", "Karen (Premium)", "Lee (Premium)", "Matilda (Premium)",
    "Ava (Enhanced)", "Zoe (Enhanced)", "Evan (Enhanced)", "Samantha (Enhanced)", "Allison (Enhanced)",
    "Kate (Enhanced)", "Serena (Enhanced)", "Oliver (Enhanced)", "Daniel (Enhanced)",
    "Sangeeta (Enhanced)", "Veena (Enhanced)", "Rishi (Enhanced)", "Samantha",
]
_voice_cache: dict[str, str] = {}


def _installed_voices() -> list[str]:
    import subprocess
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
    # Lines look like "Ava (Premium)       en_US    # Hello..." — the name ends where the locale starts.
    return [m.group(1).strip() for m in re.finditer(r"^(.+?)\s+[a-z]{2}_[A-Z]{2}\s+#", out, re.M)]


def system_voice() -> str:
    """The `say` voice to use: TTS_VOICE if set, else the most natural English voice installed."""
    from app.config import get_settings
    configured = (get_settings().TTS_VOICE or "auto").strip()
    if configured.lower() not in ("", "auto"):
        return configured
    if "auto" not in _voice_cache:
        try:
            installed = set(_installed_voices())
        except Exception:
            installed = set()
        _voice_cache["auto"] = next((v for v in _PREFERRED_VOICES if v in installed), "")
        logger.info("[system-tts] using voice: %s", _voice_cache["auto"] or "system default")
    return _voice_cache["auto"]


def prepare_spoken_text(text: str) -> str:
    """Make written text sound natural when spoken by `say`.

    Rewrites shorthand, then adds short silences ([[slnc N]]) after sentences and a
    breath before the actual question, which is what makes the delivery sound paced
    and conversational instead of one breathless run-on line.
    """
    t = _clean_for_speech(text)
    for pattern, repl in _SPOKEN:
        t = re.sub(pattern, repl, t)
    t = re.sub(r",\s*([.?!])", r"\1", t).strip(" ,")
    sentences = re.split(r"(?<=[.?!])\s+", t)
    parts: list[str] = []
    for i, sentence in enumerate(sentences):
        if not sentence:
            continue
        if i and sentence.endswith("?") and not sentences[i - 1].endswith("?"):
            parts.append("[[slnc 350]]")    # beat before the question itself
        parts.append(sentence)
        if i < len(sentences) - 1:
            parts.append("[[slnc 220]]" if sentence.endswith((".", "!")) else "[[slnc 160]]")
    return re.sub(r"\[\[slnc \d+\]\] (\[\[slnc \d+\]\])", r"\1", " ".join(parts))


SPEECH_PART_MAX = 200        # characters per part: Groq's advice for Orpheus, and short enough to start quickly
_SHORT_PART = 40             # a part shorter than this ("Thanks.", "Okay.") is joined to the next one
SPEAKER_TEST_LINE = "This is how your interviewer will sound."     # the lobby's speaker check (preflight.jsx)


def split_for_speech(text: str, limit: int = SPEECH_PART_MAX) -> list[str]:
    """The interviewer's line in the parts the browser asks the server voice for, one request each.

    Sentences, with a short one joined to the next (fewer requests, no clipped one-word clips) and a long
    one split at a comma or semicolon (else at a space), so no part is longer than `limit`. The room's
    speech endpoint voices only parts of the room's own lines, split by this same function.
    """
    clean = re.sub(r"\s+", " ", _clean_for_speech(text)).strip()
    pieces: list[str] = []
    for sentence in re.split(r"(?<=[.?!])\s+", clean) if clean else []:
        while len(sentence) > limit:
            cut = max(sentence.rfind(", ", 0, limit), sentence.rfind("; ", 0, limit))
            cut = cut + 1 if cut > limit // 3 else sentence.rfind(" ", 0, limit)
            if cut <= 0:
                cut = limit
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            pieces.append(sentence)
    parts: list[str] = []
    for piece in pieces:
        if parts and len(parts[-1]) < _SHORT_PART and len(parts[-1]) + 1 + len(piece) <= limit:
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    return parts


# Voiced parts, newest last, by (provider, text): "Repeat", the closing heard again and lines every
# interview shares ("Okay, one last question.") cost nothing the second time. Bounded by size.
_PART_CACHE: OrderedDict[tuple[str, str], tuple[bytes, str]] = OrderedDict()
_PART_CACHE_BYTES = 24_000_000


def resolve_stt_provider() -> str:
    """Return the STT backend that will actually be used: deepgram | whisper | browser."""
    from app.config import get_settings
    settings = get_settings()
    requested = (settings.STT_PROVIDER or "auto").lower()
    has_deepgram = bool(settings.DEEPGRAM_API_KEY) and not settings.DEEPGRAM_API_KEY.startswith("your-")
    has_groq = bool(settings.groq_api_keys)

    if requested == "browser":
        return "browser"
    if requested == "deepgram" and has_deepgram:
        return "deepgram"
    if requested in ("whisper", "groq") and has_groq:
        return "whisper"
    # auto / system / misconfigured provider: pick the best available
    if has_deepgram:
        return "deepgram"
    if has_groq:
        return "whisper"
    return "browser"


class STTService:
    """Async Speech-to-Text for candidate answers."""

    def __init__(self, provider: str | None = None):
        self.provider = resolve_stt_provider() if provider in (None, "", "auto", "system") else provider

    @property
    def available(self) -> bool:
        return self.provider in ("deepgram", "whisper")

    async def transcribe_audio(self, audio_bytes: bytes, mime_type: str | None = None) -> str:
        if not audio_bytes:
            return ""
        return await asyncio.to_thread(self._transcribe_sync, audio_bytes, mime_type)

    def _transcribe_sync(self, audio_bytes: bytes, mime_type: str | None = None) -> str:
        if self.provider == "deepgram":
            text = self._transcribe_deepgram(audio_bytes, mime_type)
            if text:
                return text
            # Deepgram failed — try Whisper before giving up
            return self._transcribe_whisper(audio_bytes, mime_type)
        if self.provider == "whisper":
            return self._transcribe_whisper(audio_bytes, mime_type)
        raise RuntimeError("No server-side STT provider is configured (set DEEPGRAM_API_KEY or GROQ_API_KEY).")

    def _transcribe_deepgram(self, audio_bytes: bytes, mime_type: str | None) -> str:
        import httpx
        from app.config import get_settings
        api_key = get_settings().DEEPGRAM_API_KEY
        if not api_key:
            return ""
        content_type = (mime_type or "").split(";")[0] or _detect_audio_content_type(audio_bytes)
        url = "https://api.deepgram.com/v1/listen?model=nova-2&smart_format=true&punctuate=true&language=en"
        try:
            r = httpx.post(url, content=audio_bytes,
                           headers={"Authorization": f"Token {api_key}", "Content-Type": content_type},
                           timeout=20.0)
            r.raise_for_status()
            alt = r.json().get("results", {}).get("channels", [{}])[0].get("alternatives", [{}])[0]
            text = (alt.get("transcript") or "").strip()
            logger.info("[deepgram-stt] %d bytes -> %d chars", len(audio_bytes), len(text))
            return text
        except Exception as exc:
            logger.warning("[deepgram-stt] call failed: %s", exc)
            return ""

    def _transcribe_whisper(self, audio_bytes: bytes, mime_type: str | None) -> str:
        """Groq Whisper, rotating through every configured key (some keys may be restricted)."""
        import httpx
        from app.config import get_settings
        keys = get_settings().groq_api_keys
        if not keys:
            raise RuntimeError("No Groq API key configured for Whisper STT.")

        content_type = (mime_type or "").split(";")[0] or _detect_audio_content_type(audio_bytes)
        ext = {
            "audio/wav": "wav", "audio/webm": "webm", "audio/ogg": "ogg", "audio/mpeg": "mp3",
            "audio/mp3": "mp3", "audio/flac": "flac", "audio/mp4": "m4a", "audio/x-m4a": "m4a",
        }.get(content_type, "webm")

        import time
        now = time.time()
        usable = [(i, k) for i, k in enumerate(keys, start=1) if _BAD_KEY_UNTIL.get(k, 0) < now] or list(enumerate(keys, start=1))

        last_err: Exception | None = None
        for idx, key in usable:
            try:
                r = httpx.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {key}"},
                    files={"file": (f"answer.{ext}", audio_bytes, content_type)},
                    data={"model": "whisper-large-v3-turbo", "language": "en", "temperature": "0"},
                    timeout=30.0,
                )
                if r.status_code in (401, 403) or (r.status_code == 400 and "restricted" in r.text):
                    logger.warning("[whisper-stt] Groq key %d rejected (%s) — skipping it for %ds", idx, r.status_code, _BAD_KEY_TTL_SEC)
                    _BAD_KEY_UNTIL[key] = now + _BAD_KEY_TTL_SEC
                    last_err = RuntimeError(r.text[:200])
                    continue
                if r.status_code == 429:
                    logger.warning("[whisper-stt] Groq key %d rate-limited — trying next key", idx)
                    last_err = RuntimeError("rate limited")
                    continue
                r.raise_for_status()
                text = (r.json().get("text") or "").strip()
                if text.lower() in _WHISPER_SILENCE_HALLUCINATIONS:
                    text = ""
                logger.info("[whisper-stt] %d bytes (%s) -> %d chars via key %d", len(audio_bytes), content_type, len(text), idx)
                return text
            except httpx.HTTPStatusError as exc:
                last_err = exc
                logger.warning("[whisper-stt] key %d failed: %s %s", idx, exc.response.status_code, exc.response.text[:200])
            except Exception as exc:
                last_err = exc
                logger.warning("[whisper-stt] key %d error: %s", idx, exc)
        raise RuntimeError(f"Whisper STT failed with all Groq keys: {last_err}")


class TTSService:
    """Async Text-to-Speech for interviewer questions."""

    def __init__(self, provider: str = "system"):
        self.provider = (provider or "system").lower()

    def server_voice(self) -> bool:
        """Whether this provider can speak here at all; if not, the browser voice is used without asking.

        macOS `say`, every chain's last step, counts only where the server runs on a Mac; Groq counts while
        one of its keys hasn't just been refused (the terms not accepted, a restricted organization).
        """
        import shutil
        import time
        if self.provider in ("browser", "none", "off"):
            return False
        if shutil.which("say"):
            return True
        from app.config import get_settings
        settings = get_settings()
        if self.provider == "groq":
            now = time.time()
            return any(_BAD_KEY_UNTIL.get("tts:" + key, 0) <= now for key in settings.groq_api_keys)
        if self.provider == "google":
            return bool(settings.GOOGLE_TTS_API_KEY or settings.GOOGLE_CLOUD_API_KEY)
        if self.provider == "openai":
            return bool(getattr(settings, "OPENAI_API_KEY", ""))
        return False

    async def synthesize_speech(self, text: str) -> bytes:
        if not text:
            return b""
        try:
            return await asyncio.to_thread(self._synthesize_sync, text)
        except Exception as e:
            logger.warning("TTS synthesis error (provider=%s): %s", self.provider, e)
            return b""

    def _synthesize_sync(self, text: str) -> bytes:
        if self.provider in ("browser", "none", "off"):
            return b""          # the candidate's browser speaks the text (no server audio)
        chain = {
            "groq": [self._synthesize_groq, self._synthesize_system],
            "google": [self._synthesize_google, self._synthesize_system],
            "openai": [self._synthesize_openai, self._synthesize_system],
        }.get(self.provider, [self._synthesize_system])
        for fn in chain:
            try:
                audio = fn(text)
                if audio:
                    return audio
            except Exception as exc:
                logger.warning("[tts] %s failed: %s", fn.__name__, exc)
        return b""

    def _synthesize_system(self, text: str) -> bytes:
        """macOS `say` → AAC/M4A. Returns b'' elsewhere so the browser voice is used."""
        import os
        import shutil
        import subprocess
        import tempfile

        if not shutil.which("say"):
            return b""
        from app.config import get_settings
        spoken = prepare_spoken_text(text)[:1400]
        rate = str(max(120, min(int(get_settings().TTS_RATE or 178), 240)))
        voice = system_voice()
        with tempfile.TemporaryDirectory() as tmp:
            aiff_path = os.path.join(tmp, "q.aiff")
            m4a_path = os.path.join(tmp, "q.m4a")
            cmd = ["say", "-r", rate, "-o", aiff_path] + (["-v", voice] if voice else []) + ["--", spoken]
            subprocess.run(cmd, check=True, timeout=30, capture_output=True)
            target = aiff_path
            if shutil.which("afconvert"):
                # AAC in an MP4 container: ~15x smaller than WAV and plays in every browser
                subprocess.run(["afconvert", "-f", "m4af", "-d", "aac", "-b", "64000", aiff_path, m4a_path],
                               check=True, timeout=20, capture_output=True)
                target = m4a_path
            with open(target, "rb") as f:
                audio = f.read()
        logger.info("[system-tts] %d chars -> %d bytes", len(text), len(audio))
        return audio

    def _synthesize_groq(self, text: str) -> bytes:
        import httpx
        import time
        from app.config import get_settings
        keys = get_settings().groq_api_keys
        now = time.time()
        for key in keys:
            if _BAD_KEY_UNTIL.get("tts:" + key, 0) > now:
                continue
            r = httpx.post(
                "https://api.groq.com/openai/v1/audio/speech",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": "canopylabs/orpheus-v1-english", "voice": "hannah",
                      "input": _clean_for_speech(text)[:1000], "response_format": "wav"},
                timeout=30.0,
            )
            if r.status_code == 200 and r.content:
                return r.content
            logger.warning("[groq-tts] HTTP %s: %s", r.status_code, r.text[:200])
            if r.status_code in (400, 401, 403):   # restricted org / terms not accepted: skip this key for a while
                _BAD_KEY_UNTIL["tts:" + key] = now + _BAD_KEY_TTL_SEC
        return b""

    def _synthesize_openai(self, text: str) -> bytes:
        import httpx
        from app.config import get_settings
        api_key = getattr(get_settings(), "OPENAI_API_KEY", "")
        if not api_key:
            return b""
        r = httpx.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": "tts-1", "input": _clean_for_speech(text), "voice": "shimmer", "response_format": "mp3"},
            timeout=20.0,
        )
        r.raise_for_status()
        return r.content

    def _synthesize_google(self, text: str) -> bytes:
        import httpx
        from app.config import get_settings
        settings = get_settings()
        api_key = settings.GOOGLE_TTS_API_KEY or settings.GOOGLE_CLOUD_API_KEY
        if not api_key:
            return b""
        clean_text = html.escape(_clean_for_speech(text))
        r = httpx.post(
            f"https://texttospeech.googleapis.com/v1/text:synthesize?key={api_key}",
            json={
                "input": {"ssml": f"<speak><prosody rate='95%'>{clean_text}</prosody></speak>"},
                "voice": {"languageCode": "en-US", "name": "en-US-Journey-F"},
                "audioConfig": {"audioEncoding": "MP3"},
            },
            timeout=20.0,
        )
        r.raise_for_status()
        return base64.b64decode(r.json().get("audioContent", ""))

    async def synthesize_speech_b64(self, text: str) -> str | None:
        audio = await self.synthesize_speech(text)
        return base64.b64encode(audio).decode("ascii") if audio else None

    async def synthesize_part(self, text: str) -> tuple[bytes, str] | None:
        """One part of an interviewer line (split_for_speech) as (audio, mime), or None: the browser speaks it."""
        key = (self.provider, text)
        if key in _PART_CACHE:
            _PART_CACHE.move_to_end(key)
            return _PART_CACHE[key]
        audio = await self.synthesize_speech(text)
        if not audio:
            return None
        item = (audio, detect_audio_mime(audio))
        _PART_CACHE[key] = item
        while _PART_CACHE and sum(len(a) for a, _ in _PART_CACHE.values()) > _PART_CACHE_BYTES:
            _PART_CACHE.popitem(last=False)
        return item

def handle_barge_in(session_id: str) -> dict[str, Any]:
    """Handle candidate interruption (barge-in) during agent speech playback."""
    logger.info("Barge-in / interruption detected for session: %s", session_id)
    return {"session_id": session_id, "interrupted": True, "action": "stop_tts_playback"}
