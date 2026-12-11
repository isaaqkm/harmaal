"""Idempotent generation of full-month rent charges."""

from __future__ import annotations

import argparse
import asyncio
import calendar
import logging
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import AsyncSessionFactory
from api.models.orm import Payment, Tenant

logger = logging.getLogger(__name__)


async def generate_monthly_rent_charges(session: AsyncSession, period: str) -> int:
    month_start = date.fromisoformat(f"{period}-01")
    last_day = calendar.monthrange(month_start.year, month_start.month)[1]
    month_end = date(month_start.year, month_start.month, last_day)
    start_text = month_start.isoformat()
    end_text = month_end.isoformat()
    tenants = (
        (
            await session.execute(
                select(Tenant).where(
                    Tenant.lease_start_date <= start_text,
                    Tenant.lease_end_date >= end_text,
                )
            )
        )
        .scalars()
        .all()
    )
    due_date = f"{period}-05"
    created = 0

    for tenant in tenants:
        billing_key = f"rent:{tenant.id}:{period}"
        existing = (
            await session.execute(
                select(Payment)
                .where(
                    Payment.tenant_id == tenant.id,
                    Payment.period == period,
                    Payment.charge_type == "rent",
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing:
            if existing.billing_key is None:
                existing.billing_key = billing_key
            continue

        values = {
            "tenant_id": tenant.id,
            "amount": tenant.rent_amount,
            "period": period,
            "due_date": due_date,
            "charge_type": "rent",
            "description": f"Monthly rent {period}",
            "billing_key": billing_key,
            "status": "pending",
        }
        dialect_name = session.get_bind().dialect.name
        if dialect_name == "postgresql":
            statement = (
                postgresql_insert(Payment)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[Payment.billing_key])
            )
            result = await session.execute(statement)
            created += result.rowcount or 0
        elif dialect_name == "sqlite":
            statement = (
                sqlite_insert(Payment)
                .values(**values)
                .on_conflict_do_nothing(index_elements=[Payment.billing_key])
            )
            result = await session.execute(statement)
            created += result.rowcount or 0
        else:
            session.add(Payment(**values))
            created += 1

    await session.commit()
    return created


async def _main(period: str) -> None:
    async with AsyncSessionFactory() as session:
        count = await generate_monthly_rent_charges(session, period)
    logger.info("Generated %s rent charge(s) for %s", count, period)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate full-month rent charges.")
    parser.add_argument(
        "--period",
        default=datetime.now(UTC).strftime("%Y-%m"),
        help="Target month in YYYY-MM format (defaults to the current UTC month).",
    )
    args = parser.parse_args()
    date.fromisoformat(f"{args.period}-01")
    asyncio.run(_main(args.period))


if __name__ == "__main__":
    main()
