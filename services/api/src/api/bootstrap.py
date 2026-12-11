"""Initialize shared database seed data once before starting API workers."""

from __future__ import annotations

import asyncio

from api.config import settings
from api.db import AsyncSessionFactory
from api.mock_data import seed_demo_if_empty
from api.seed import seed


async def bootstrap() -> None:
    async with AsyncSessionFactory() as session:
        await seed(session)
    if settings.seed_demo_data and settings.environment != "production":
        await seed_demo_if_empty()


if __name__ == "__main__":
    asyncio.run(bootstrap())
