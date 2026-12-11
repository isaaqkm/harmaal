"""Helpers for recording actor-attributed business changes."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from api.models.orm import AuditLog


def record_audit(
    session: AsyncSession,
    *,
    actor_user_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int | str,
) -> None:
    session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
        )
    )
