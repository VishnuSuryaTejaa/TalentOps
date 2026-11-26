"""Job-board connections: share a published job to LinkedIn, Naukri, Indeed or any webhook.

Every post links back to the job's page on our careers site, where candidates apply.

* LinkedIn — posts to a member or company page through LinkedIn's Posts API with an
  OAuth access token (scope w_member_social or w_organization_social).
* Naukri / Indeed — neither offers a public self-serve posting API; access is through
  their partner / ATS integration programmes or an automation tool (Zapier, Make, n8n).
  These connectors POST a signed JSON event to the endpoint HR gets from that
  integration, which creates the listing on the board.
* Webhook — the same signed JSON event to any URL.

Secrets (tokens, signing keys) stay on the server and are never returned to the browser.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.services import hiring_store as store

logger = logging.getLogger("talentops.job_boards")

PROVIDERS: dict[str, dict[str, Any]] = {
    "linkedin": {
        "name": "LinkedIn",
        "kind": "linkedin_api",
        "description": "Shares each new job as a post on your LinkedIn profile or company page.",
        "fields": [
            {"key": "access_token", "label": "Access token", "secret": True,
             "help": "OAuth token from your LinkedIn developer app with w_member_social (profile) or w_organization_social (company page)."},
            {"key": "author_urn", "label": "Post as (URN)", "placeholder": "urn:li:organization:12345678",
             "help": "urn:li:organization:<id> for a company page, or urn:li:person:<id> for a profile."},
            {"key": "api_version", "label": "API version", "placeholder": "202605", "optional": True,
             "help": "LinkedIn-Version header (YYYYMM). Leave blank for the default."},
        ],
    },
    "naukri": {
        "name": "Naukri",
        "kind": "webhook",
        "description": "Sends each new job to your Naukri partner integration or automation endpoint.",
        "fields": [
            {"key": "webhook_url", "label": "Integration endpoint URL",
             "help": "From your Naukri RMS/partner API integration, or a Zapier/Make/n8n hook that creates the Naukri listing."},
            {"key": "secret", "label": "Signing secret", "secret": True, "optional": True,
             "help": "If set, each request carries an X-TalentOps-Signature HMAC-SHA256 header."},
        ],
    },
    "indeed": {
        "name": "Indeed",
        "kind": "webhook",
        "description": "Sends each new job to your Indeed partner integration or automation endpoint.",
        "fields": [
            {"key": "webhook_url", "label": "Integration endpoint URL",
             "help": "From your Indeed partner/ATS integration, or a Zapier/Make/n8n hook."},
            {"key": "secret", "label": "Signing secret", "secret": True, "optional": True},
        ],
    },
    "webhook": {
        "name": "Custom webhook",
        "kind": "webhook",
        "description": "Sends a signed JSON event to any URL when a job is published or closed.",
        "fields": [
            {"key": "webhook_url", "label": "Webhook URL"},
            {"key": "secret", "label": "Signing secret", "secret": True, "optional": True},
        ],
    },
}

DEFAULT_LINKEDIN_VERSION = "202605"


def public_site_url() -> str:
    return (settings.PUBLIC_SITE_URL or settings.ROOM_BASE_URL or "http://localhost:5173").rstrip("/")


def job_url(job: dict[str, Any], source: str | None = None) -> str:
    url = f"{public_site_url()}/careers/{job['slug']}"
    return f"{url}?source={source}" if source else url


# ── connection management ────────────────────────────────────────────────────

def _validate_url(url: str) -> str:
    url = (url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Enter a full http(s) URL.")
    if settings.IS_PRODUCTION:
        if parsed.scheme != "https":
            raise ValueError("Use an https:// URL.")
        host = parsed.hostname
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                raise ValueError("Internal addresses are not allowed.")
        except ValueError as exc:
            if "not allowed" in str(exc):
                raise
        if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
            raise ValueError("Internal addresses are not allowed.")
    return url


def connect(provider: str, config: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    spec = PROVIDERS.get(provider)
    if not spec:
        raise LookupError(f"Unknown job board: {provider}")
    existing = (store.get_integrations().get(provider) or {}).get("config", {})
    clean: dict[str, str] = {}
    for field in spec["fields"]:
        value = str(config.get(field["key"]) or "").strip()
        if not value and field.get("secret"):
            value = existing.get(field["key"], "")  # keep the stored secret when the form leaves it blank
        if not value and not field.get("optional"):
            raise ValueError(f"{field['label']} is required.")
        clean[field["key"]] = value
    if spec["kind"] == "webhook":
        clean["webhook_url"] = _validate_url(clean["webhook_url"])
    if provider == "linkedin" and not clean["author_urn"].startswith(("urn:li:organization:", "urn:li:person:")):
        raise ValueError("Post as must look like urn:li:organization:<id> or urn:li:person:<id>.")
    store.set_integration(provider, {
        "config": clean,
        "connected_by": user.get("email"),
        "connected_at": store.now_iso(),
        "auto_post": True,
    })
    return public_integrations()[provider]


def disconnect(provider: str) -> None:
    store.set_integration(provider, None)


def set_auto_post(provider: str, enabled: bool) -> None:
    current = store.get_integrations().get(provider)
    if not current:
        raise LookupError("Not connected.")
    current["auto_post"] = bool(enabled)
    store.set_integration(provider, current)


def _mask(value: str) -> str:
    return f"••••{value[-4:]}" if len(value) > 4 else "••••"


def public_integrations() -> dict[str, Any]:
    """Provider catalogue + connection state, with secrets masked."""
    stored = store.get_integrations()
    out: dict[str, Any] = {}
    for key, spec in PROVIDERS.items():
        conn = stored.get(key)
        cfg = {}
        if conn:
            for field in spec["fields"]:
                v = conn["config"].get(field["key"], "")
                cfg[field["key"]] = _mask(v) if (field.get("secret") and v) else v
        out[key] = {
            "id": key, "name": spec["name"], "description": spec["description"], "fields": spec["fields"],
            "connected": bool(conn), "auto_post": bool(conn and conn.get("auto_post", True)),
            "connected_by": conn.get("connected_by") if conn else None,
            "connected_at": conn.get("connected_at") if conn else None,
            "config": cfg,
        }
    return out


# ── posting ──────────────────────────────────────────────────────────────────

def _job_payload(job: dict[str, Any], provider: str, event: str) -> dict[str, Any]:
    return {
        "event": event,
        "provider": provider,
        "company": settings.COMPANY_NAME,
        "job": {
            "id": job["id"],
            "title": job["title"],
            "department": job.get("department", ""),
            "location": job.get("location", ""),
            "workplace": job.get("workplace", ""),
            "employment_type": job.get("employment_type", ""),
            "salary_range": job.get("salary_range", ""),
            "description": job.get("description", ""),
            "requirements": job.get("requirements", ""),
            "apply_url": job_url(job, provider),
            "published_at": job.get("published_at"),
        },
    }


async def _post_webhook(cfg: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload).encode()
    headers = {"Content-Type": "application/json", "User-Agent": "TalentOps-JobSync/1.0"}
    if cfg.get("secret"):
        headers["X-TalentOps-Signature"] = "sha256=" + hmac.new(cfg["secret"].encode(), body, hashlib.sha256).hexdigest()
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.post(cfg["webhook_url"], content=body, headers=headers)
    if r.status_code >= 300:
        raise RuntimeError(f"Endpoint answered HTTP {r.status_code}: {r.text[:200]}")
    external_url = ""
    try:
        data = r.json()
        external_url = data.get("url") or data.get("listing_url") or ""
    except Exception:
        pass
    return {"external_url": external_url}


def linkedin_commentary(job: dict[str, Any], url: str) -> str:
    bits = [b for b in (job.get("location"), job.get("workplace"), job.get("employment_type")) if b]
    lines = [f"We're hiring: {job['title']}" + (f" ({' · '.join(bits)})" if bits else "")]
    if job.get("summary"):
        lines.append("")
        lines.append(job["summary"][:600])
    lines += ["", f"Apply here: {url}", "", "#hiring #jobs"]
    return "\n".join(lines)


async def _post_linkedin(cfg: dict[str, str], job: dict[str, Any]) -> dict[str, Any]:
    url = job_url(job, "linkedin")
    body = {
        "author": cfg["author_urn"],
        "commentary": linkedin_commentary(job, url),
        "visibility": "PUBLIC",
        "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
        "content": {"article": {"source": url, "title": f"{job['title']} — {settings.COMPANY_NAME}",
                                "description": (job.get("summary") or job.get("description") or "")[:250]}},
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }
    headers = {
        "Authorization": f"Bearer {cfg['access_token']}",
        "LinkedIn-Version": cfg.get("api_version") or DEFAULT_LINKEDIN_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post("https://api.linkedin.com/rest/posts", json=body, headers=headers)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"LinkedIn answered HTTP {r.status_code}: {r.text[:300]}")
    post_urn = r.headers.get("x-restli-id") or r.headers.get("x-linkedin-id") or ""
    return {"external_url": f"https://www.linkedin.com/feed/update/{post_urn}" if post_urn else ""}


async def post_job(job: dict[str, Any], providers: list[str] | None = None, event: str = "job.published") -> dict[str, Any]:
    """Send the job to every connected (auto-post) board, or to `providers`. Records results on the job."""
    stored = store.get_integrations()
    targets = providers if providers is not None else [p for p, c in stored.items() if c.get("auto_post", True)]
    results: dict[str, Any] = {}
    for provider in targets:
        conn = stored.get(provider)
        spec = PROVIDERS.get(provider)
        if not conn or not spec:
            results[provider] = {"status": "not_connected", "at": store.now_iso()}
            continue
        if event != "job.published" and spec["kind"] != "webhook":
            continue  # LinkedIn posts are left in place when a job closes
        try:
            if spec["kind"] == "linkedin_api":
                out = await _post_linkedin(conn["config"], job)
            else:
                out = await _post_webhook(conn["config"], _job_payload(job, provider, event))
            results[provider] = {"status": "closed" if event == "job.closed" else "posted",
                                 "external_url": out.get("external_url", ""), "at": store.now_iso()}
        except Exception as exc:
            logger.warning("Posting job %s to %s failed: %s", job.get("id"), provider, exc)
            results[provider] = {"status": "failed", "error": str(exc)[:300], "at": store.now_iso()}

    if results:
        def apply(item: dict[str, Any]) -> None:
            item.setdefault("syndication", {}).update(results)
        store.update("jobs", job["id"], apply)
    return results


async def test_connection(provider: str) -> dict[str, Any]:
    conn = store.get_integrations().get(provider)
    spec = PROVIDERS.get(provider)
    if not conn or not spec:
        raise LookupError("Not connected.")
    if spec["kind"] == "webhook":
        await _post_webhook(conn["config"], {"event": "ping", "provider": provider, "company": settings.COMPANY_NAME})
        return {"ok": True, "message": "The endpoint accepted a test event."}
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.get("https://api.linkedin.com/v2/userinfo",
                             headers={"Authorization": f"Bearer {conn['config']['access_token']}"})
    if r.status_code == 401:
        raise RuntimeError("LinkedIn rejected the access token (expired or revoked).")
    return {"ok": True, "message": "LinkedIn accepted the token." if r.status_code == 200
            else "Token is valid for LinkedIn's API; posting permission is checked on the first post."}
