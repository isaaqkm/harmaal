"""Authentication primitives: password hashing, JWT, request guards, TOTP.

Ported from avis_tools' ``internal/admin_auth.py`` and adapted for harmaal's
unified ``users`` table: a single JWT secret, tokens carry both the coarse
``role`` and the fine-grained ``permissions`` list, and TOTP helpers live here
(secrets stored plaintext in Core scope — no pgcrypto).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlsplit

import bcrypt as _bcrypt
import jwt as _jwt
import pyotp
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.config import settings
from api.db import get_session
from api.models.orm import Role, User

SESSION_COOKIE = "harmaal_session"


def _is_trusted_origin(request: Request, origin: str | None) -> bool:
    if origin is None:
        return False
    if origin in settings.cors_origins_list:
        return True
    try:
        parsed_origin = urlsplit(origin)
    except ValueError:
        return False
    request_host = request.headers.get("host", "").lower()
    forwarded_scheme = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip()
    request_scheme = forwarded_scheme or request.url.scheme
    return (
        parsed_origin.scheme == request_scheme
        and parsed_origin.netloc.lower() == request_host
        and parsed_origin.path == ""
        and not parsed_origin.query
        and not parsed_origin.fragment
    )


# ---------------------------------------------------------------------------
# Password helpers
# ---------------------------------------------------------------------------


def hash_password(plain: str) -> str:
    return _bcrypt.hashpw(plain.encode(), _bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return _bcrypt.checkpw(plain.encode(), hashed.encode())


# A constant dummy hash so that login attempts against a non-existent user take
# the same time as a real verify — defeats user-enumeration via timing.
_DUMMY_HASH = hash_password("dummy-password-for-timing-defense")


def dummy_verify() -> None:
    verify_password("nope", _DUMMY_HASH)


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------


def create_access_token(
    user_id: int,
    email: str,
    role: str,
    permissions: list[str],
    *,
    must_change_password: bool = False,
    session_version: int = 0,
) -> str:
    expire = datetime.now(UTC) + timedelta(hours=settings.jwt_expire_hours)
    payload: dict = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "permissions": permissions,
        "must_change_password": must_change_password,
        "session_version": session_version,
        "exp": expire,
    }
    return _jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def create_mfa_token(user_id: int, email: str) -> str:
    """Short-lived token carrying identity through the 2FA challenge."""
    expire = datetime.now(UTC) + timedelta(minutes=settings.mfa_token_expire_minutes)
    return _jwt.encode(
        {"sub": str(user_id), "email": email, "type": "mfa", "exp": expire},
        settings.jwt_secret,
        algorithm="HS256",
    )


def decode_token(token: str) -> dict:
    return _jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])


# ---------------------------------------------------------------------------
# Request context
# ---------------------------------------------------------------------------


class TokenData:
    def __init__(
        self,
        sub: str,
        email: str,
        role: str,
        permissions: list[str],
        must_change_password: bool = False,
    ) -> None:
        self.user_id = int(sub)
        self.email = email
        self.role = role
        self.permissions = permissions
        self.must_change_password = must_change_password

    def has_permission(self, perm: str) -> bool:
        return perm in self.permissions


async def get_current_user(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TokenData:
    """Validate a session cookie or API bearer token and load current RBAC."""
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    token = value if scheme.lower() == "bearer" and value else None
    cookie_token = request.cookies.get(SESSION_COOKIE)
    if token is None and cookie_token:
        token = cookie_token
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if not _is_trusted_origin(request, origin):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid request origin")
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_token(token)
        if payload.get("type") == "mfa":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        user_id = int(payload["sub"])
    except (_jwt.PyJWTError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    user = (
        await session.execute(
            select(User)
            .options(selectinload(User.roles).selectinload(Role.permissions))
            .where(User.id == user_id)
        )
    ).scalar_one_or_none()
    if user is None or not user.is_active or payload.get("session_version", 0) != user.session_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenData(
        sub=str(user.id),
        email=user.email,
        role=user.role,
        permissions=user.permission_names,
        must_change_password=user.must_change_password,
    )


async def get_setup_or_current(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> TokenData:
    """TOTP enrollment requires a fully authenticated session."""
    return await get_current_user(request, session)


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


class RequirePermission:
    """Class-based dependency that asserts a fine-grained permission."""

    def __init__(self, permission: str) -> None:
        self.permission = permission

    async def __call__(self, user: Annotated[TokenData, Depends(get_current_user)]) -> TokenData:
        if not user.has_permission(self.permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission required: {self.permission}",
            )
        return user


class RequireAnyPermission:
    """Dependency that passes if the user holds ANY of the given permissions.

    Used where multiple roles legitimately reach an endpoint (e.g. both full
    IAM admins and staff managers manage users). Also smooths permission
    additions: a newly-seeded permission need not be present in already-issued
    JWTs as long as the caller still carries one of the accepted alternatives.
    """

    def __init__(self, *permissions: str) -> None:
        self.permissions = permissions

    async def __call__(self, user: Annotated[TokenData, Depends(get_current_user)]) -> TokenData:
        if not any(user.has_permission(p) for p in self.permissions):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission required: one of {', '.join(self.permissions)}",
            )
        return user


class RequireRole:
    """Class-based dependency that asserts the coarse role."""

    def __init__(self, role: str) -> None:
        self.role = role

    async def __call__(self, user: Annotated[TokenData, Depends(get_current_user)]) -> TokenData:
        if user.role != self.role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role required: {self.role}",
            )
        return user


# ---------------------------------------------------------------------------
# TOTP helpers
# ---------------------------------------------------------------------------


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def totp_provisioning_uri(secret: str, account_name: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=account_name, issuer_name=settings.totp_issuer)


def verify_totp(secret: str, code: str) -> bool:
    return pyotp.TOTP(secret).verify(code.strip(), valid_window=1)
