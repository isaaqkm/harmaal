"""Authentication & user-management endpoints (prefix ``/auth``).

Ported from avis_tools' ``routers/admin_auth.py``, trimmed to harmaal's Core
scope: password login + TOTP (authenticator-app) 2FA + RBAC + DB-backed
brute-force lockout + strong password validation + reset email outbox.
"""

from __future__ import annotations

import hashlib
import secrets
import string
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import quote

import jwt as _jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from api.config import settings
from api.db import get_session
from api.internal.audit import record_audit
from api.internal.auth import (
    SESSION_COOKIE,
    RequireAnyPermission,
    RequirePermission,
    TokenData,
    create_access_token,
    create_mfa_token,
    dummy_verify,
    generate_totp_secret,
    get_current_user,
    get_setup_or_current,
    hash_password,
    totp_provisioning_uri,
    verify_password,
    verify_totp,
)
from api.internal.notifications import queue_email
from api.models.orm import AuditLog, PasswordResetToken, Role, User
from api.models.schemas import (
    AdminResetPasswordRequest,
    AuditLogResponse,
    ChangePasswordRequest,
    ConfirmTotpRequest,
    CreateUserRequest,
    CreateUserResponse,
    DisableTotpRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    PasswordResetResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SetupTotpResponse,
    UserResponse,
    VerifyMFARequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])

_MAX_LOGIN_ATTEMPTS = 5
_LOCKOUT_MINUTES = 15
_OTP_LENGTH = 14
_OTP_CHARS = string.ascii_uppercase + string.ascii_lowercase + string.digits + "!@#$%&*"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _with_roles(stmt):
    """Eager-load roles + their permissions (avoids async lazy-load errors) and
    force-refresh the identity-mapped instance so server-default columns load."""
    return stmt.options(selectinload(User.roles).selectinload(Role.permissions)).execution_options(
        populate_existing=True
    )


async def _load_user(user_id: int, session: AsyncSession) -> User:
    user = (await session.execute(_with_roles(select(User).where(User.id == user_id)))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


async def _get_user_by_email(email: str, session: AsyncSession) -> User | None:
    return (
        await session.execute(_with_roles(select(User).where(User.email == email.strip().lower())))
    ).scalar_one_or_none()


async def _get_role(role_name: str, session: AsyncSession) -> Role | None:
    """Fetch the RBAC Role row matching the coarse role name (permissions eager-loaded)."""
    return (
        await session.execute(
            select(Role).options(selectinload(Role.permissions)).where(Role.name == role_name)
        )
    ).scalar_one_or_none()


def _generate_otp() -> str:
    """One-time password that satisfies the strength policy (>=1 of each class)."""
    required = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!@#$%&*"),
    ]
    remaining = [secrets.choice(_OTP_CHARS) for _ in range(_OTP_LENGTH - len(required))]
    chars = required + remaining
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _session_token(user: User) -> str:
    return create_access_token(
        user.id,
        user.email,
        user.role,
        user.permission_names,
        must_change_password=user.must_change_password,
        session_version=user.session_version,
    )


def _set_session_cookie(response: Response, user: User) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=_session_token(user),
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        max_age=settings.jwt_expire_hours * 3600,
        path="/",
    )


def _delete_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
    )


# Roles a non-admin staff manager (holds "manage_staff" but not "admin") may see
# in the roster. Excludes admin/owner/tenant so managers never view privileged
# or resident accounts.
STAFF_VISIBLE_ROLES = {"manager", "maintenance"}

# Roles a non-admin staff manager may CREATE. Deliberately narrower than what
# they can view: excludes "manager" so only full admins can mint privileged
# manager peers. This prevents a compromised manager from self-replicating its
# own permission set (manage_staff + business access) for persistence.
STAFF_ASSIGNABLE_ROLES = {"maintenance"}


def _user_out(user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        email=user.email,
        role=user.role,
        display_name=user.display_name,
        phone=user.phone,
        is_active=user.is_active,
        is_system=user.is_system,
        totp_enabled=user.totp_enabled,
        must_change_password=user.must_change_password,
        is_otp=user.is_otp,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        roles=list(user.roles),
        permissions=user.permission_names,
    )


# ---------------------------------------------------------------------------
# Public endpoints
# ---------------------------------------------------------------------------


@router.post("/register", response_model=UserResponse, status_code=201)
async def register(
    body: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UserResponse:
    """Open self-registration for tenants/owners (admins are created via /auth/users)."""
    if await _get_user_by_email(body.email, session):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    role = await _get_role(body.role, session)
    user = User(
        email=body.email,
        hashed_password=hash_password(body.password),
        role=body.role,
        display_name=body.display_name,
        phone=body.phone,
        password_changed_at=datetime.now(UTC),
        roles=[role] if role else [],
    )
    session.add(user)
    await session.commit()
    return _user_out(await _load_user(user.id, session))


@router.post("/forgot-password", response_model=PasswordResetResponse, status_code=202)
async def forgot_password(
    body: ForgotPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PasswordResetResponse:
    user = await _get_user_by_email(body.email, session)
    if user and user.is_active:
        now = datetime.now(UTC)
        recent_reset = await session.scalar(
            select(PasswordResetToken.id)
            .where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.created_at >= now - timedelta(minutes=2),
            )
            .limit(1)
        )
        if recent_reset is None:
            raw_token = secrets.token_urlsafe(32)
            prior_tokens = (
                (
                    await session.execute(
                        select(PasswordResetToken).where(
                            PasswordResetToken.user_id == user.id,
                            PasswordResetToken.used_at.is_(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            for prior_token in prior_tokens:
                prior_token.used_at = now
            session.add(
                PasswordResetToken(
                    user_id=user.id,
                    token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
                    expires_at=now + timedelta(minutes=30),
                )
            )
            reset_url = f"{settings.frontend_url.rstrip('/')}/reset-password?token={quote(raw_token)}"
            await queue_email(
                session,
                recipient=user.email,
                subject="Reset your Harmaal password",
                body=(
                    "A password reset was requested for your Harmaal account. "
                    f"Use this one-time link within 30 minutes: {reset_url}\n"
                    "If you did not request this, you can ignore this message."
                ),
            )
            record_audit(
                session,
                actor_user_id=None,
                action="password_reset_requested",
                entity_type="user",
                entity_id=user.id,
            )
    await session.commit()
    return PasswordResetResponse(
        message="If an account exists for that email, password reset instructions will be sent."
    )


@router.post("/reset-password", response_model=PasswordResetResponse)
async def reset_password(
    body: ResetPasswordRequest,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PasswordResetResponse:
    token_hash = hashlib.sha256(body.token.encode()).hexdigest()
    reset = (
        await session.execute(
            select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash).with_for_update()
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    expires_at = reset.expires_at if reset else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    if reset is None or reset.used_at is not None or expires_at is None or expires_at <= now:
        raise HTTPException(status_code=400, detail="Invalid or expired reset link")

    user = await _load_user(reset.user_id, session)
    user.hashed_password = hash_password(body.new_password)
    user.password_changed_at = now
    user.must_change_password = False
    user.is_otp = False
    user.session_version += 1
    user.login_attempts = 0
    user.login_locked_until = None
    reset.used_at = now
    unused_tokens = (
        (
            await session.execute(
                select(PasswordResetToken).where(
                    PasswordResetToken.user_id == user.id,
                    PasswordResetToken.used_at.is_(None),
                    PasswordResetToken.id != reset.id,
                )
            )
        )
        .scalars()
        .all()
    )
    for old_token in unused_tokens:
        old_token.used_at = now
    record_audit(
        session,
        actor_user_id=user.id,
        action="password_reset_completed",
        entity_type="user",
        entity_id=user.id,
    )
    await session.commit()
    return PasswordResetResponse(message="Password updated. Sign in with your new password.")


@router.post("/login", response_model=LoginResponse)
async def login(
    body: LoginRequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> LoginResponse:
    now = datetime.now(UTC)
    user = await _get_user_by_email(body.email, session)

    # Lockout check (before revealing whether the account exists).
    # Coerce to UTC-aware: Postgres returns tz-aware datetimes, SQLite naive.
    locked_until = user.login_locked_until if user else None
    if locked_until is not None and locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=UTC)
    if locked_until is not None and locked_until > now:
        wait = int((locked_until - now).total_seconds() / 60) + 1
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"Account locked. Try again in {wait} minute(s).",
        )

    if not user or not user.is_active or not verify_password(body.password, user.hashed_password):
        if not user:
            dummy_verify()  # constant-time defense against user enumeration
        else:
            user.login_attempts = (user.login_attempts or 0) + 1
            if user.login_attempts >= _MAX_LOGIN_ATTEMPTS:
                user.login_locked_until = now + timedelta(minutes=_LOCKOUT_MINUTES)
                user.login_attempts = 0
            await session.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    # Success — clear lockout counters
    user.login_attempts = 0
    user.login_locked_until = None

    # 2FA (opt-in): if TOTP is enabled, issue a short-lived challenge token.
    if user.totp_enabled:
        await session.commit()
        _delete_session_cookie(response)
        return LoginResponse(status="mfa_required", mfa_token=create_mfa_token(user.id, user.email))

    user.last_login_at = now
    await session.commit()
    _set_session_cookie(response, user)
    return LoginResponse(
        status="ok",
        user=_user_out(user),
        must_change_password=user.must_change_password,
    )


@router.post("/verify-2fa", response_model=LoginResponse)
async def verify_2fa(
    body: VerifyMFARequest,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> LoginResponse:
    try:
        payload = _jwt.decode(body.mfa_token, settings.jwt_secret, algorithms=["HS256"])
        if payload.get("type") != "mfa":
            raise ValueError("wrong token type")
        user_id = int(payload["sub"])
    except (_jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid MFA token") from exc

    user = await _load_user(user_id, session)
    if not user.totp_enabled or not user.totp_secret or not verify_totp(user.totp_secret, body.code):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired verification code",
        )

    user.last_login_at = datetime.now(UTC)
    await session.commit()
    _set_session_cookie(response, user)
    return LoginResponse(
        status="ok",
        user=_user_out(user),
        must_change_password=user.must_change_password,
    )


@router.post("/logout", status_code=204)
async def logout(
    response: Response,
    _: Annotated[TokenData, Depends(get_current_user)],
) -> None:
    _delete_session_cookie(response)


# ---------------------------------------------------------------------------
# Authenticated: password & 2FA management
# ---------------------------------------------------------------------------


@router.get("/audit", response_model=list[AuditLogResponse])
async def list_audit_events(
    _: Annotated[TokenData, Depends(RequirePermission("admin"))],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditLog]:
    result = await session.execute(
        select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
    )
    return list(result.scalars().all())


@router.post("/change-password", status_code=204)
async def change_password(
    body: ChangePasswordRequest,
    current: Annotated[TokenData, Depends(get_current_user)],
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    user = await _load_user(current.user_id, session)
    if not verify_password(body.current_password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is incorrect")
    user.hashed_password = hash_password(body.new_password)
    user.must_change_password = False
    user.is_otp = False
    user.password_changed_at = datetime.now(UTC)
    user.session_version += 1
    record_audit(
        session,
        actor_user_id=current.user_id,
        action="password_changed",
        entity_type="user",
        entity_id=user.id,
    )
    await session.commit()
    _set_session_cookie(response, user)


@router.post("/setup-totp", response_model=SetupTotpResponse)
async def setup_totp(
    current: Annotated[TokenData, Depends(get_setup_or_current)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> SetupTotpResponse:
    """Generate a TOTP secret + provisioning URI. Not active until confirmed."""
    user = await _load_user(current.user_id, session)
    secret = generate_totp_secret()
    user.totp_secret = secret
    await session.commit()
    return SetupTotpResponse(secret=secret, qr_uri=totp_provisioning_uri(secret, user.email))


@router.post("/confirm-totp", status_code=204)
async def confirm_totp(
    body: ConfirmTotpRequest,
    current: Annotated[TokenData, Depends(get_setup_or_current)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    user = await _load_user(current.user_id, session)
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="No TOTP setup in progress. Call /auth/setup-totp first.")
    if not verify_totp(user.totp_secret, body.code):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid code. Make sure your authenticator app is synced.",
        )
    user.totp_enabled = True
    await session.commit()


@router.delete("/totp", status_code=204)
async def disable_totp(
    body: DisableTotpRequest,
    current: Annotated[TokenData, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    user = await _load_user(current.user_id, session)
    if not verify_password(body.current_password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is incorrect")
    user.totp_enabled = False
    user.totp_secret = None
    await session.commit()


@router.get("/me", response_model=UserResponse)
async def me(
    current: Annotated[TokenData, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UserResponse:
    return _user_out(await _load_user(current.user_id, session))


# ---------------------------------------------------------------------------
# User management (requires "admin" permission)
# ---------------------------------------------------------------------------


@router.get("/users", response_model=list[UserResponse])
async def list_users(
    actor: Annotated[TokenData, Depends(RequireAnyPermission("admin", "manage_staff"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[UserResponse]:
    """List users. Full IAM admins see everyone; staff managers see only the
    non-admin employees they are allowed to manage."""
    users = (await session.execute(select(User).order_by(User.id))).scalars().all()
    if not actor.has_permission("admin"):
        users = [u for u in users if u.role in STAFF_VISIBLE_ROLES]
    return [_user_out(u) for u in users]


@router.post("/users", response_model=CreateUserResponse, status_code=201)
async def create_user(
    body: CreateUserRequest,
    actor: Annotated[TokenData, Depends(RequireAnyPermission("admin", "manage_staff"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CreateUserResponse:
    """Create an account with a generated one-time password (must change on first login).

    Full IAM admins may create any role. Staff managers (``manage_staff`` without
    ``admin``) may only onboard non-privileged employees, guarding against a
    manager minting an admin/owner account and escalating their own access.
    """
    if not actor.has_permission("admin") and body.role not in STAFF_ASSIGNABLE_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You may only create staff employees ({', '.join(sorted(STAFF_ASSIGNABLE_ROLES))})",
        )
    if await _get_user_by_email(body.email, session):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    otp = _generate_otp()
    role = await _get_role(body.role, session)
    user = User(
        email=body.email,
        hashed_password=hash_password(otp),
        role=body.role,
        display_name=body.display_name,
        phone=body.phone,
        must_change_password=True,
        is_otp=True,
        password_changed_at=datetime.now(UTC),
        roles=[role] if role else [],
    )
    session.add(user)
    await session.commit()
    return CreateUserResponse(user=_user_out(await _load_user(user.id, session)), generated_otp=otp)


@router.put("/users/{user_id}/password", status_code=204)
async def admin_reset_password(
    user_id: int,
    body: AdminResetPasswordRequest,
    current: Annotated[TokenData, Depends(RequirePermission("admin"))],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> None:
    user = await _load_user(user_id, session)
    user.hashed_password = hash_password(body.password)
    user.must_change_password = True
    user.login_attempts = 0
    user.login_locked_until = None
    user.session_version += 1
    user.password_changed_at = datetime.now(UTC)
    reset_tokens = (
        (
            await session.execute(
                select(PasswordResetToken).where(
                    PasswordResetToken.user_id == user.id,
                    PasswordResetToken.used_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for token in reset_tokens:
        token.used_at = datetime.now(UTC)
    record_audit(
        session,
        actor_user_id=current.user_id,
        action="admin_password_reset",
        entity_type="user",
        entity_id=user.id,
    )
    await session.commit()
