"""Daily scheduler for recurring rent billing."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from api.db import AsyncSessionFactory
from api.internal.notifications import dispatch_email_outbox
from api.jobs.billing import generate_monthly_rent_charges

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def run() -> None:
    next_billing = datetime.now(UTC)
    while True:
        now = datetime.now(UTC)
        if now >= next_billing:
            period = now.strftime("%Y-%m")
            try:
                async with AsyncSessionFactory() as session:
                    count = await generate_monthly_rent_charges(session, period)
                logger.info("Generated %s rent charge(s) for %s", count, period)
            except SQLAlchemyError:
                logger.exception("Recurring rent generation failed for %s", period)
            next_billing = now.replace(hour=0, minute=5, second=0, microsecond=0) + timedelta(days=1)

        try:
            async with AsyncSessionFactory() as session:
                delivered = await dispatch_email_outbox(session)
            if delivered:
                logger.info("Delivered %s queued email(s)", delivered)
        except SQLAlchemyError:
            logger.exception("Email outbox dispatch failed")

        seconds_until_billing = max(1, (next_billing - datetime.now(UTC)).total_seconds())
        await asyncio.sleep(min(60, seconds_until_billing))


if __name__ == "__main__":
    asyncio.run(run())
