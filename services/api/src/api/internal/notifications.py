"""Durable, deduplicated email notification queue."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from api.internal.email import EmailDeliveryError, send_email
from api.models.orm import EmailOutbox

logger = logging.getLogger(__name__)


async def queue_email(
    session: AsyncSession,
    *,
    recipient: str,
    subject: str,
    body: str,
    notification_key: str | None = None,
) -> None:
    if notification_key is not None:
        existing = await session.scalar(
            select(EmailOutbox.id).where(EmailOutbox.notification_key == notification_key)
        )
        if existing is not None:
            return
    session.add(
        EmailOutbox(
            recipient=recipient,
            subject=subject,
            body=body,
            notification_key=notification_key,
        )
    )


async def dispatch_email_outbox(session: AsyncSession, batch_size: int = 20) -> int:
    messages = (
        (
            await session.execute(
                select(EmailOutbox)
                .where(EmailOutbox.status == "pending")
                .order_by(EmailOutbox.created_at, EmailOutbox.id)
                .limit(batch_size)
            )
        )
        .scalars()
        .all()
    )
    sent = 0
    for message in messages:
        try:
            await send_email(message.recipient, message.subject, message.body)
        except EmailDeliveryError:
            message.attempts += 1
            message.last_error = "Email delivery failed"
            logger.exception("Email outbox delivery failed for message %s", message.id)
            if message.attempts >= 5:
                message.status = "failed"
                message.body = ""
        else:
            message.status = "sent"
            message.sent_at = datetime.now(UTC)
            message.body = ""
            message.last_error = None
            sent += 1
    try:
        await session.commit()
    except SQLAlchemyError:
        await session.rollback()
        raise
    return sent
