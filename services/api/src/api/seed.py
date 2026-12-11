"""Idempotent seeding of RBAC roles/permissions and the root admin user.

Runs on app startup. Safe to call repeatedly — it only creates what's missing.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.config import settings
from api.internal.auth import hash_password
from api.models.orm import Permission, Role, User

# permission name -> description
PERMISSIONS: dict[str, str] = {
    "admin": "Full IAM / user management",
    "manage_staff": "Create and manage staff employees (non-admin roles)",
    "manage_properties": "Create, update, and delete properties",
    "manage_tenants": "Manage tenants and collect rent",
    "view_properties": "View property portfolio",
    "view_tenants": "View tenants and rent ledger",
    "view_business": "View business intelligence summary",
    "manage_maintenance": "View and update maintenance work orders",
}

# role name -> permission names
# Staff access portal roles: admin, manager (management employees), maintenance.
# owner/tenant remain for self-registration and the tenant portal.
# manage_staff lets managers onboard employees; admins keep full IAM via "admin".
ROLES: dict[str, list[str]] = {
    "admin": [
        "admin",
        "manage_staff",
        "manage_properties",
        "manage_tenants",
        "view_properties",
        "view_tenants",
        "view_business",
        "manage_maintenance",
    ],
    "manager": [
        "manage_staff",
        "manage_properties",
        "manage_tenants",
        "view_properties",
        "view_tenants",
        "view_business",
        "manage_maintenance",
    ],
    "maintenance": ["manage_maintenance"],
    "owner": ["view_properties", "view_tenants", "view_business"],
    "tenant": [],
}


async def seed(session: AsyncSession) -> None:
    # Permissions
    perms: dict[str, Permission] = {}
    for name, desc in PERMISSIONS.items():
        perm = (await session.execute(select(Permission).where(Permission.name == name))).scalar_one_or_none()
        if not perm:
            perm = Permission(name=name, description=desc)
            session.add(perm)
        perms[name] = perm
    await session.flush()

    # Roles (eager-load permissions so reassignment doesn't trigger async lazy IO)
    for name, perm_names in ROLES.items():
        role = (
            await session.execute(
                select(Role).options(selectinload(Role.permissions)).where(Role.name == name)
            )
        ).scalar_one_or_none()
        if not role:
            role = Role(name=name, description=f"{name} role", is_system=True)
            session.add(role)
        role.permissions = [perms[p] for p in perm_names]
    await session.flush()

    # Root admin
    root = (
        await session.execute(select(User).where(User.email == settings.root_email.lower()))
    ).scalar_one_or_none()
    if not root:
        admin_role = (await session.execute(select(Role).where(Role.name == "admin"))).scalar_one()
        root = User(
            email=settings.root_email.lower(),
            hashed_password=hash_password(settings.root_password),
            role="admin",
            display_name="Root Admin",
            is_system=True,
            must_change_password=(settings.root_password == "changeme"),
            password_changed_at=datetime.now(UTC),
        )
        root.roles = [admin_role]
        session.add(root)

    await session.commit()
