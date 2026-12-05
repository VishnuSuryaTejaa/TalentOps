"""Test setup: everything runs offline.

Supabase, Groq and server-side speech are switched off before the app is imported, so tests use
the in-memory database and a temporary local document file, and never touch real services.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.update({
    "SUPABASE_URL": "", "SUPABASE_KEY": "", "SUPABASE_SERVICE_ROLE_KEY": "",
    "GROQ_API_KEY": "", "GROQ_API_KEY2": "", "GROQ_API_KEY3": "", "GROQ_API_KEY4": "",
    "TTS_PROVIDER": "browser", "STT_PROVIDER": "browser", "DEEPGRAM_API_KEY": "",
    "SMTP_SERVER": "", "IS_PRODUCTION": "false", "DATA_NAMESPACE": "test",
    "DEV_SEED_PASSWORD": "Test-only-password-123",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def offline_storage(tmp_path, monkeypatch):
    """A fresh document file and an empty in-memory database for every test."""
    from app.config import settings
    from app.services import doc_store
    from app.services.database import db

    monkeypatch.setattr(settings, "DOCUMENTS_FILE", str(tmp_path / "documents.json"))
    doc_store._backend = None
    db._in_memory.clear()
    db._client = None
    yield
    doc_store._backend = None
    db._in_memory.clear()


@pytest.fixture(autouse=True)
def base_ladder(request, monkeypatch):
    """Interviews draw one of a task's ladders of bugs; most tests expect the base ladder (the hand-written
    bugs, in order), so they get it. Tests marked `ladders` see the real draw."""
    if request.node.get_closest_marker("ladders"):
        return
    from app.workspace import controller, tasks

    def base(task_id: str, seed: str, n: int) -> list[str]:
        m = tasks.manifest(task_id)
        return ((m.get("stages") or {}).get("fix", {}).get("bugs") or [b["id"] for b in m["bugs"]])[:n]
    monkeypatch.setattr(controller, "choose_ladder", base)


def pytest_configure(config):
    config.addinivalue_line("markers", "ladders: the test sees the real draw of a task's ladders of bugs")
