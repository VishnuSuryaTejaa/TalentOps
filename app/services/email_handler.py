import asyncio
import smtplib
from email.message import EmailMessage
from app.config import settings
from app.services.database import db
from app.services.logging import get_logger, log_async_function, get_request_id

logger = None
metrics_collector = None


def smtp_configured() -> bool:
    return bool(settings.SMTP_SERVER) and not settings.is_offline_mode


def _dispatch_smtp_email(to: str, subject: str, body: str, html: str | None = None) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.SMTP_FROM_EMAIL or settings.SMTP_USERNAME or settings.FROM_ADDRESS
    msg["To"] = to
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")

    if settings.SMTP_PORT == 465:
        with smtplib.SMTP_SSL(settings.SMTP_SERVER, settings.SMTP_PORT, timeout=15) as server:
            if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
            server.send_message(msg)
        return

    with smtplib.SMTP(settings.SMTP_SERVER, settings.SMTP_PORT, timeout=15) as server:
        server.ehlo()
        if settings.SMTP_USE_TLS:
            server.starttls()
            server.ehlo()
        if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
            server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        server.send_message(msg)


@log_async_function("email_service")
async def send_email(to: str, subject: str, body: str, html: str | None = None) -> dict:
    """Send an email over SMTP (when configured) and record it in the `comms` audit table.

    The returned record's `status` is one of:
      - "sent"           — SMTP accepted the message
      - "not_configured" — SMTP_SERVER is not set; nothing was delivered
      - "delivery_error" — SMTP was configured but delivery failed (see `error`)
    """
    global logger, metrics_collector
    if logger is None:
        from app.services.logging import get_metrics
        logger = get_logger(__name__)
        metrics_collector = get_metrics()

    status = "not_configured"
    error = ""
    if smtp_configured():
        try:
            await asyncio.to_thread(_dispatch_smtp_email, to, subject, body, html)
            status = "sent"
            logger.info("SMTP email sent", extra={"to": to, "request_id": get_request_id()})
        except Exception as smtp_err:
            status = "delivery_error"
            error = f"{type(smtp_err).__name__}: {smtp_err}"
            logger.error("SMTP delivery failed: %s", error, extra={"to": to, "request_id": get_request_id()})
            if metrics_collector:
                metrics_collector.increment_error_count("email", "send")
    else:
        logger.warning(
            "SMTP_SERVER not configured — email to %s recorded but NOT delivered", to,
            extra={"request_id": get_request_id()},
        )

    try:
        record = await db.insert("comms", {"to": to, "subject": subject, "body": body, "status": status})
    except Exception as db_err:
        logger.error("Failed to record email in comms table: %s", db_err)
        record = {"to": to, "subject": subject, "status": status}

    record = dict(record or {})
    record["status"] = status
    if error:
        record["error"] = error
    return record
