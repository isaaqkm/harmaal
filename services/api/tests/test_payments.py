"""Tests for tenant WaafiPay checkout and payment confirmation."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from decimal import Decimal

import httpx
from sqlalchemy import select

from api.config import settings
from api.internal import waafipay
from api.models.orm import Payment, Property, Tenant, User, WaafiPayAttempt
from api.routers import payments


async def _tenant_with_charge(client, session_factory) -> tuple[str, int]:
    email = "paying-tenant@harmaal.io"
    registration = await client.post(
        "/auth/register",
        json={"email": email, "password": "Zephyr9!Kview", "role": "tenant"},
    )
    assert registration.status_code == 201, registration.text
    login = await client.post("/auth/login", json={"email": email, "password": "Zephyr9!Kview"})
    assert login.status_code == 200, login.text

    async with session_factory() as session:
        user = (await session.execute(select(User).where(User.email == email))).scalar_one()
        owner = (await session.execute(select(User).where(User.email == "admin@harmaal.local"))).scalar_one()
        prop = Property(address="Payment Test Property", units=1, owner_id=owner.id)
        session.add(prop)
        await session.flush()
        tenant = Tenant(
            name="Payment Test Tenant",
            email=email,
            phone="+252 61 1111111",
            rent_amount=75.50,
            lease_start_date="2026-01-01",
            lease_end_date="2027-01-01",
            property_id=prop.id,
            user_id=user.id,
        )
        session.add(tenant)
        await session.flush()
        charge = Payment(
            amount=75.50,
            period="2026-07",
            due_date="2026-07-01",
            status="pending",
            tenant_id=tenant.id,
        )
        session.add(charge)
        await session.commit()
        charge_id = charge.id

    return login.cookies["harmaal_session"], charge_id


def _enable_sandbox(monkeypatch) -> None:
    monkeypatch.setattr(settings, "waafipay_enabled", True)
    monkeypatch.setattr(settings, "waafipay_merchant_uid", "M400394")
    monkeypatch.setattr(settings, "waafipay_store_id", "123456")
    monkeypatch.setattr(settings, "waafipay_hpp_key", "test-hpp-key")
    monkeypatch.setattr(settings, "waafipay_webhook_secret", "test-webhook-secret")
    monkeypatch.setattr(settings, "waafipay_public_url", "https://payments.example.test")


async def test_hpp_request_uses_usd_and_public_api_proxy_paths(monkeypatch):
    _enable_sandbox(monkeypatch)
    captured_requests = []
    transport = httpx.MockTransport(
        lambda request: (
            captured_requests.append(json.loads(request.content))
            or httpx.Response(
                200,
                json={
                    "responseCode": "2001",
                    "errorCode": "0",
                    "params": {
                        "hppUrl": "https://sandbox.waafipay.com/hpp/token/test",
                        "orderId": "order-123",
                    },
                },
            )
        )
    )
    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        waafipay.httpx,
        "AsyncClient",
        lambda **kwargs: original_client(transport=transport, **kwargs),
    )

    url, order_id = await waafipay.create_hpp_checkout(
        charge_id=12,
        callback_token="callback-token",
        reference_id="HM-test-ref",
        amount=Decimal("75.50"),
        description="July rent",
        subscription_id="252611111111",
    )

    params = captured_requests[0]["serviceParams"]
    assert url == "https://sandbox.waafipay.com/hpp/token/test"
    assert order_id == "order-123"
    assert params["transactionInfo"]["amount"] == 75.5
    assert params["transactionInfo"]["currency"] == "USD"
    assert params["hppSuccessCallbackUrl"].startswith(
        "https://payments.example.test/api/payments/waafipay/hpp/success?"
    )
    assert params["hppFailureCallbackUrl"].startswith(
        "https://payments.example.test/api/payments/waafipay/hpp/failure?"
    )


async def _fake_hpp_checkout(**_kwargs):
    return "https://sandbox.waafipay.com/hpp/token/test", "sandbox-order-1"


def _signed_webhook(payload: dict[str, object], event_id: str) -> tuple[bytes, dict[str, str]]:
    raw_body = json.dumps(payload, separators=(",", ":")).encode()
    timestamp = str(int(time.time()))
    signing_string = timestamp.encode() + b"." + event_id.encode() + b"." + raw_body
    signature = hmac.new(b"test-webhook-secret", signing_string, hashlib.sha256).hexdigest()
    headers = {
        "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Event-Id": event_id,
        "X-Webhook-Signature-Alg": "HMAC-SHA256",
        "X-Webhook-Signature": signature,
    }
    return raw_body, headers


async def test_tenant_can_start_checkout_but_charge_remains_unpaid(client, session_factory, monkeypatch):
    _enable_sandbox(monkeypatch)
    monkeypatch.setattr(payments, "create_hpp_checkout", _fake_hpp_checkout)
    token, charge_id = await _tenant_with_charge(client, session_factory)

    response = await client.post(
        f"/tenants/me/charges/{charge_id}/checkout",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "checkout_url": "https://sandbox.waafipay.com/hpp/token/test",
        "status": "pending",
    }
    async with session_factory() as session:
        charge = await session.get(Payment, charge_id)
        assert charge is not None
        assert charge.status == "pending"
        assert charge.method is None


async def test_tenant_cannot_checkout_another_tenants_charge(client, session_factory, monkeypatch):
    _enable_sandbox(monkeypatch)
    token, _ = await _tenant_with_charge(client, session_factory)
    response = await client.post(
        "/tenants/me/charges/99999/checkout",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404


async def test_failure_callback_releases_pending_checkout_without_paying_charge(
    client, session_factory, monkeypatch
):
    _enable_sandbox(monkeypatch)
    monkeypatch.setattr(payments, "create_hpp_checkout", _fake_hpp_checkout)
    token, charge_id = await _tenant_with_charge(client, session_factory)
    started = await client.post(
        f"/tenants/me/charges/{charge_id}/checkout",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert started.status_code == 200
    async with session_factory() as session:
        attempt = (
            await session.execute(select(WaafiPayAttempt).where(WaafiPayAttempt.charge_id == charge_id))
        ).scalar_one()
        callback_token = attempt.callback_token

    callback = await client.post(
        "/payments/waafipay/hpp/failure",
        params={"charge_id": charge_id, "token": callback_token},
    )
    assert callback.status_code == 200
    async with session_factory() as session:
        attempt = (
            await session.execute(select(WaafiPayAttempt).where(WaafiPayAttempt.charge_id == charge_id))
        ).scalar_one()
        charge = await session.get(Payment, charge_id)
        assert attempt.status == "cancelled"
        assert charge is not None
        assert charge.status == "pending"


async def test_verified_webhook_marks_charge_paid_once(client, session_factory, monkeypatch):
    _enable_sandbox(monkeypatch)
    monkeypatch.setattr(payments, "create_hpp_checkout", _fake_hpp_checkout)
    token, charge_id = await _tenant_with_charge(client, session_factory)
    started = await client.post(
        f"/tenants/me/charges/{charge_id}/checkout",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert started.status_code == 200

    async with session_factory() as session:
        attempt = (
            await session.execute(select(WaafiPayAttempt).where(WaafiPayAttempt.charge_id == charge_id))
        ).scalar_one()
        reference_id = attempt.reference_id

    event_id = "event-123"
    raw_body, headers = _signed_webhook(
        {
            "event": "authorization",
            "merchant_uid": "M400394",
            "payment": {
                "status": "APPROVED",
                "amount": 75.5,
                "currency": "USD",
                "reference_id": reference_id,
                "transaction_id": "txn-123",
            },
        },
        event_id,
    )

    accepted = await client.post("/payments/waafipay/webhook", content=raw_body, headers=headers)
    assert accepted.status_code == 200, accepted.text
    duplicate = await client.post("/payments/waafipay/webhook", content=raw_body, headers=headers)
    assert duplicate.status_code == 200, duplicate.text

    async with session_factory() as session:
        charge = await session.get(Payment, charge_id)
        assert charge is not None
        assert charge.status == "paid"
        assert charge.method == "waafipay"
        assert charge.paid_date


async def test_webhook_rejects_amount_mismatch(client, session_factory, monkeypatch):
    _enable_sandbox(monkeypatch)
    monkeypatch.setattr(payments, "create_hpp_checkout", _fake_hpp_checkout)
    token, charge_id = await _tenant_with_charge(client, session_factory)
    await client.post(
        f"/tenants/me/charges/{charge_id}/checkout",
        headers={"Authorization": f"Bearer {token}"},
    )
    async with session_factory() as session:
        attempt = (
            await session.execute(select(WaafiPayAttempt).where(WaafiPayAttempt.charge_id == charge_id))
        ).scalar_one()
        reference_id = attempt.reference_id

    raw_body, headers = _signed_webhook(
        {
            "event": "authorization",
            "merchant_uid": "M400394",
            "payment": {
                "status": "APPROVED",
                "amount": 75.49,
                "currency": "USD",
                "reference_id": reference_id,
            },
        },
        "event-wrong-amount",
    )
    response = await client.post("/payments/waafipay/webhook", content=raw_body, headers=headers)
    assert response.status_code == 400
    async with session_factory() as session:
        charge = await session.get(Payment, charge_id)
        assert charge is not None
        assert charge.status == "pending"


async def test_webhook_rejects_invalid_signature_without_changing_charge(
    client, session_factory, monkeypatch
):
    _enable_sandbox(monkeypatch)
    monkeypatch.setattr(payments, "create_hpp_checkout", _fake_hpp_checkout)
    token, charge_id = await _tenant_with_charge(client, session_factory)
    await client.post(
        f"/tenants/me/charges/{charge_id}/checkout",
        headers={"Authorization": f"Bearer {token}"},
    )
    body = json.dumps(
        {
            "event": "authorization",
            "merchant_uid": "M400394",
            "payment": {"status": "APPROVED", "amount": 75.5, "currency": "USD", "reference_id": "fake"},
        }
    )
    timestamp = str(int(time.time()))
    response = await client.post(
        "/payments/waafipay/webhook",
        content=body,
        headers={
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Event-Id": "event-invalid",
            "X-Webhook-Signature-Alg": "HMAC-SHA256",
            "X-Webhook-Signature": "0" * 64,
        },
    )
    assert response.status_code == 401
    async with session_factory() as session:
        charge = await session.get(Payment, charge_id)
        assert charge is not None
        assert charge.status == "pending"
