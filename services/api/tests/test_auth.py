"""Auth/2FA/RBAC tests."""

from __future__ import annotations

import pyotp
from sqlalchemy import select

from api.internal.auth import verify_password
from api.models.orm import EmailOutbox, User

GOOD_PW = "Zephyr9!Kview"  # passes the strength policy (no common roots)


async def _register(client, email="owner1@harmaal.io", password=GOOD_PW, role="owner"):
    return await client.post("/auth/register", json={"email": email, "password": password, "role": role})


async def _login(client, email="owner1@harmaal.io", password=GOOD_PW):
    return await client.post("/auth/login", json={"email": email, "password": password})


async def test_register_then_login(client):
    r = await _register(client)
    assert r.status_code == 201, r.text
    assert r.json()["email"] == "owner1@harmaal.io"

    r = await _login(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ok"
    assert "access_token" not in body
    assert "harmaal_session" in r.cookies
    assert "httponly" in r.headers["set-cookie"].lower()
    assert body["user"]["role"] == "owner"


async def test_register_rejects_weak_password(client):
    r = await _register(client, password="short")
    assert r.status_code == 422


async def test_register_rejects_staff_roles(client):
    r = await _register(client, email="notstaff@harmaal.io", role="maintenance")
    assert r.status_code == 422


async def test_login_wrong_password(client):
    await _register(client)
    r = await _login(client, password="WrongPass!234")
    assert r.status_code == 401


async def test_lockout_after_five_failures(client):
    await _register(client)
    for _ in range(5):
        await _login(client, password="WrongPass!234")
    r = await _login(client, password="WrongPass!234")
    assert r.status_code == 423  # locked


async def test_totp_2fa_flow(client):
    await _register(client)
    token = (await _login(client)).cookies["harmaal_session"]
    headers = {"Authorization": f"Bearer {token}"}

    setup = await client.post("/auth/setup-totp", headers=headers)
    assert setup.status_code == 200, setup.text
    secret = setup.json()["secret"]
    assert setup.json()["qr_uri"].startswith("otpauth://")

    code = pyotp.TOTP(secret).now()
    confirm = await client.post("/auth/confirm-totp", json={"code": code}, headers=headers)
    assert confirm.status_code == 204, confirm.text

    # Next login now requires the second factor
    login = await _login(client)
    assert login.json()["status"] == "mfa_required"
    mfa_token = login.json()["mfa_token"]

    verify = await client.post(
        "/auth/verify-2fa",
        json={"mfa_token": mfa_token, "code": pyotp.TOTP(secret).now()},
    )
    assert verify.status_code == 200, verify.text
    assert "harmaal_session" in verify.cookies


async def test_rbac_admin_only_endpoint(client):
    # A tenant has no "admin" permission → 403 on user management
    await _register(client, email="t1@harmaal.io", role="tenant")
    tenant_token = (await _login(client, email="t1@harmaal.io")).cookies["harmaal_session"]
    r = await client.get("/auth/users", headers={"Authorization": f"Bearer {tenant_token}"})
    assert r.status_code == 403

    # The seeded root admin can list users
    root = await client.post("/auth/login", json={"email": "admin@harmaal.local", "password": "changeme"})
    admin_token = root.cookies["harmaal_session"]
    r = await client.get("/auth/users", headers={"Authorization": f"Bearer {admin_token}"})
    assert r.status_code == 200


async def test_cookie_auth_requires_an_allowed_origin_for_state_changes(client):
    await _register(client)
    await _login(client)
    without_origin = await client.post("/auth/setup-totp")
    assert without_origin.status_code == 403
    with_origin = await client.post(
        "/auth/setup-totp",
        headers={"Origin": "http://test"},
    )
    assert with_origin.status_code == 200
    foreign_origin = await client.post(
        "/auth/setup-totp",
        headers={"Origin": "https://attacker.example"},
    )
    assert foreign_origin.status_code == 403


async def test_password_reset_is_single_use_and_invalidates_sessions(client, session_factory):
    await _register(client)
    old_login = await _login(client)
    old_token = old_login.cookies["harmaal_session"]
    response = await client.post("/auth/forgot-password", json={"email": "owner1@harmaal.io"})
    assert response.status_code == 202
    assert "exists" in response.json()["message"]

    async with session_factory() as session:
        queued = (await session.execute(select(EmailOutbox))).scalar_one()
        token = queued.body.split("token=", 1)[1].splitlines()[0]

    new_password = "Northstar5!Grove"
    reset = await client.post(
        "/auth/reset-password",
        json={"token": token, "new_password": new_password},
    )
    assert reset.status_code == 200, reset.text
    reused = await client.post(
        "/auth/reset-password",
        json={"token": token, "new_password": new_password},
    )
    assert reused.status_code == 400
    old_session = await client.get("/auth/me", headers={"Authorization": f"Bearer {old_token}"})
    assert old_session.status_code == 401
    new_login = await _login(client, password=new_password)
    assert new_login.status_code == 200, new_login.text

    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.email == "owner1@harmaal.io"))).scalar_one()
        assert verify_password(new_password, user.hashed_password)


async def test_audit_log_is_admin_only_and_records_property_changes(client):
    await _register(client, email="tenant-audit@harmaal.io", role="tenant")
    tenant_token = (await _login(client, email="tenant-audit@harmaal.io")).cookies["harmaal_session"]
    denied = await client.get("/auth/audit", headers={"Authorization": f"Bearer {tenant_token}"})
    assert denied.status_code == 403

    root = await client.post("/auth/login", json={"email": "admin@harmaal.local", "password": "changeme"})
    admin_token = root.cookies["harmaal_session"]
    created = await client.post(
        "/properties/",
        json={"address": "Audit Test Property", "units": 2},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert created.status_code == 201, created.text

    events = await client.get("/auth/audit", headers={"Authorization": f"Bearer {admin_token}"})
    assert events.status_code == 200
    assert any(event["action"] == "property_created" for event in events.json())
