"""Generic SMTP delivery used by the durable email outbox."""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage

from api.config import settings


class EmailDeliveryError(Exception):
    """Raised when an email cannot be delivered with the configured SMTP server."""


def smtp_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_from_email)


def _send_sync(recipient: str, subject: str, body: str) -> None:
    if not smtp_configured():
        raise EmailDeliveryError("SMTP host and sender address must be configured")

    message = EmailMessage()
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    context = ssl.create_default_context()

    if settings.smtp_ssl:
        with smtplib.SMTP_SSL(
            settings.smtp_host,
            settings.smtp_port,
            timeout=15,
            context=context,
        ) as server:
            _authenticate(server)
            server.send_message(message)
    else:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.ehlo()
            if settings.smtp_starttls:
                server.starttls(context=context)
                server.ehlo()
            _authenticate(server)
            server.send_message(message)


def _authenticate(server: smtplib.SMTP) -> None:
    if settings.smtp_username or settings.smtp_password:
        if not settings.smtp_username or not settings.smtp_password:
            raise EmailDeliveryError("SMTP username and password must both be configured")
        server.login(settings.smtp_username, settings.smtp_password)


async def send_email(recipient: str, subject: str, body: str) -> None:
    try:
        await asyncio.to_thread(_send_sync, recipient, subject, body)
    except (smtplib.SMTPException, OSError, TimeoutError, ValueError) as exc:
        raise EmailDeliveryError("SMTP delivery failed") from exc
