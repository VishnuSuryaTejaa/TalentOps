"""Staff authentication and role-based access.

Roles
─────
  admin           — system settings, users, email log, fairness; can do everything
  recruiter       — sources/screens candidates, schedules and manages interviews
  hiring_manager  — reviews completed interviews, debriefs, records hiring decisions

Candidates never sign in: they reach their interview room through the private link.

Accounts are documents in the "staff_users" collection of the document store
(app/services/doc_store.py: the Supabase app_documents table, or a local file in development),
with PBKDF2 password hashes. When there are no accounts yet, one demo account per role is
seeded: in development with DEV_SEED_PASSWORD (default in .env.example); in production only
when DEV_SEED_PASSWORD is explicitly set to a strong value (12+ characters, not the default).

Tokens are HMAC-SHA256 signed with AUTH_SECRET (required in production; a random secret in
data/.auth_secret locally) and expire after TOKEN_TTL_HOURS.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

from fastapi import Depends, Header, HTTPException

from app.config import settings

logger = logging.getLogger("talentops.auth")

ROLES = ("admin", "recruiter", "hiring_manager")
ROLE_LABELS = {"admin": "Admin", "recruiter": "Recruiter", "hiring_manager": "Hiring Manager"}
TOKEN_TTL_HOURS = 12
_PBKDF2_ITERATIONS = 200_000
_lock = threading.Lock()


# ── storage ──────────────────────────────────────────────────────────────────

USERS_COLLECTION = "staff_users"
DEFAULT_DEV_PASSWORD = "TalentOps-dev-2026"
_USERS_CACHE_SEC = 15          # short cache: one store read per instance every 15 s
_cache: dict[str, Any] = {"at": 0.0, "users": None}


def _hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), _PBKDF2_ITERATIONS).hex()
    return f"pbkdf2${_PBKDF2_ITERATIONS}${salt}${digest}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt, digest = stored.split("$")
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(iterations)).hex()
        return hmac.compare_digest(candidate, digest)
    except Exception:
        return False


def _invalidate_cache() -> None:
    _cache["at"], _cache["users"] = 0.0, None


def _load_users(fresh: bool = False) -> list[dict[str, Any]]:
    from app.services import doc_store
    if not fresh and _cache["users"] is not None and time.time() - _cache["at"] < _USERS_CACHE_SEC:
        return [dict(u) for u in _cache["users"]]
    users = doc_store.list_docs(USERS_COLLECTION)
    if not users:
        users = _seed_users()
    users.sort(key=lambda u: u.get("created_at") or 0)
    _cache["at"], _cache["users"] = time.time(), users
    return [dict(u) for u in users]


def _save_user(user: dict[str, Any]) -> None:
    from app.services import doc_store
    doc_store.put_doc(USERS_COLLECTION, user["email"].lower(), user)
    _invalidate_cache()


def _seed_users() -> list[dict[str, Any]]:
    """Create one demo account per role when there are no accounts at all."""
    password = getattr(settings, "DEV_SEED_PASSWORD", "") or ""
    if settings.IS_PRODUCTION:
        if len(password) < 12 or password == DEFAULT_DEV_PASSWORD:
            logger.warning("No staff accounts yet. Set a strong DEV_SEED_PASSWORD (12+ characters) to seed "
                           "the demo accounts, or create accounts with scripts/create_user.py")
            return []
    else:
        password = password or DEFAULT_DEV_PASSWORD
    users = [
        {"email": "admin@talentops.local", "name": "Avery Admin", "role": "admin"},
        {"email": "recruiter@talentops.local", "name": "Riley Recruiter", "role": "recruiter"},
        {"email": "manager@talentops.local", "name": "Morgan Manager", "role": "hiring_manager"},
    ]
    from app.services import doc_store
    for u in users:
        u.update(password_hash=_hash_password(password), active=True, created_at=time.time())
        doc_store.put_doc(USERS_COLLECTION, u["email"], u)
    logger.warning("Seeded demo staff accounts (namespace %s; password = DEV_SEED_PASSWORD)", settings.data_namespace)
    return users


def _secret() -> bytes:
    configured = getattr(settings, "AUTH_SECRET", "")
    if configured:
        return configured.encode()
    if settings.on_vercel or settings.IS_PRODUCTION:
        # A per-instance random secret would make tokens fail on other instances.
        raise RuntimeError("AUTH_SECRET is not set. Add a long random AUTH_SECRET environment variable.")
    path = Path("data/.auth_secret")
    with _lock:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(secrets.token_hex(32))
        return path.read_text().strip().encode()


def public_user(u: dict[str, Any]) -> dict[str, Any]:
    return {"email": u["email"], "name": u.get("name") or u["email"], "role": u["role"],
            "role_label": ROLE_LABELS.get(u["role"], u["role"]), "active": u.get("active", True)}


# ── tokens ───────────────────────────────────────────────────────────────────

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def issue_token(user: dict[str, Any]) -> str:
    payload = {"sub": user["email"], "role": user["role"], "name": user.get("name"),
               "exp": int(time.time() + TOKEN_TTL_HOURS * 3600)}
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_token(token: str) -> dict[str, Any] | None:
    try:
        body, sig = token.split(".")
        expected = _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64(body))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


# ── public API ───────────────────────────────────────────────────────────────

def authenticate(email: str, password: str) -> dict[str, Any] | None:
    email = (email or "").strip().lower()
    for u in _load_users():
        if u["email"].lower() == email and u.get("active", True) and _verify_password(password or "", u["password_hash"]):
            return u
    return None


def list_users() -> list[dict[str, Any]]:
    return [public_user(u) for u in _load_users()]


def create_user(email: str, name: str, role: str, password: str) -> dict[str, Any]:
    email = (email or "").strip().lower()
    if role not in ROLES:
        raise ValueError(f"Role must be one of: {', '.join(ROLES)}")
    if "@" not in email:
        raise ValueError("Enter a valid email address.")
    if len(password or "") < 10:
        raise ValueError("Password must be at least 10 characters.")
    with _lock:
        users = _load_users(fresh=True)
        if any(u["email"].lower() == email for u in users):
            raise ValueError("A user with that email already exists.")
        user = {"email": email, "name": name.strip() or email, "role": role,
                "password_hash": _hash_password(password), "active": True, "created_at": time.time()}
        _save_user(user)
    return public_user(user)


def update_user(email: str, *, role: str | None = None, active: bool | None = None,
                password: str | None = None, acting_email: str | None = None) -> dict[str, Any]:
    email = (email or "").strip().lower()
    with _lock:
        users = _load_users(fresh=True)
        user = next((u for u in users if u["email"].lower() == email), None)
        if user is None:
            raise LookupError("User not found.")
        if acting_email and acting_email.lower() == email and (active is False or (role and role != "admin")):
            raise ValueError("You can't deactivate or demote your own account.")
        if role is not None:
            if role not in ROLES:
                raise ValueError(f"Role must be one of: {', '.join(ROLES)}")
            user["role"] = role
        if active is not None:
            user["active"] = active
        if password:
            if len(password) < 10:
                raise ValueError("Password must be at least 10 characters.")
            user["password_hash"] = _hash_password(password)
        if not any(u["role"] == "admin" and u.get("active", True) for u in users):
            raise ValueError("At least one active admin is required.")
        _save_user(user)
    return public_user(user)


# ── FastAPI dependencies ─────────────────────────────────────────────────────

async def current_user(authorization: str | None = Header(None)) -> dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Sign in required.")
    payload = verify_token(authorization.split(" ", 1)[1].strip())
    if payload is None:
        raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    user = next((u for u in _load_users() if u["email"].lower() == payload["sub"].lower()), None)
    if user is None or not user.get("active", True):
        raise HTTPException(status_code=401, detail="This account is no longer active.")
    return public_user(user)


def require_roles(*roles: str) -> Callable[..., Any]:
    """Dependency: the signed-in user must have one of `roles` (admins always pass)."""
    async def _dep(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] != "admin" and user["role"] not in roles:
            raise HTTPException(status_code=403, detail="You don't have access to this.")
        return user
    return _dep


STAFF = ("recruiter", "hiring_manager")
