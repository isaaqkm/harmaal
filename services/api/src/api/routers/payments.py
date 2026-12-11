"""Tenant WaafiPay checkout and signed webhook endpoints."""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.config import settings
from api.db import get_session
from api.internal.audit import record_audit
from api.internal.auth import RequirePermission, TokenData, get_current_user
from api.internal.scoping import tenant_ids_for_user
from api.internal.waafipay import WaafiPayError, create_hpp_checkout
from api.models.orm import Payment, Tenant, WaafiPayAttempt, WaafiPayWebhookEvent
from api.models.schemas import (
    CheckoutResponse,
    PaymentAvailability,
    ReleaseCheckoutRequest,
    ReleaseCheckoutResponse,
)

router = APIRouter(tags=["payments"])
logger = logging.getLogger(__name__)
MAX_WEBHOOK_BODY = 64 * 1024
_CENT = Decimal("0.01")
_AMOUNT_TOLERANCE = Decimal("0.000000001")
ManageTenants = Annotated[TokenData, Depends(RequirePermission("manage_tenants"))]


def _configuration_ready() -> bool:
    public_url = urlsplit(settings.waafipay_public_url)
    api_url = urlsplit(settings.waafipay_api_url)
    hpp_host = settings.waafipay_hpp_host.lower()
    provider_urls_ready = (
        api_url.scheme == "https"
        and api_url.hostname is not None
        and hpp_host
        and (
            (settings.waafipay_environment == "sandbox" and api_url.hostname == "sandbox.waafipay.com")
            or (
                settings.waafipay_environment == "production"
                and api_url.hostname != "sandbox.waafipay.com"
                and hpp_host != "sandbox.waafipay.com"
            )
        )
    )
    return bool(
        settings.waafipay_enabled
        and provider_urls_ready
        and settings.waafipay_checkout_timeout_minutes > 0
        and settings.waafipay_merchant_uid
        and settings.waafipay_store_id.isdigit()
        and settings.waafipay_hpp_key
        and settings.waafipay_webhook_secret
        and public_url.scheme == "https"
        and public_url.hostname
        and public_url.path in {"", "/"}
        and not public_url.query
        and not public_url.fragment
    )


def _usd_amount(value: object) -> Decimal | None:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0:
            return None
        quantized = amount.quantize(_CENT)
    except (InvalidOperation, ValueError):
        return None
    return quantized if abs(amount - quantized) <= _AMOUNT_TOLERANCE else None


async def _read_limited_body(request: Request) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_WEBHOOK_BODY:
            raise HTTPException(status_code=413, detail="Webhook payload too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _verify_signature(request: Request, raw_body: bytes) -> str:
    timestamp = request.headers.get("x-webhook-timestamp", "")
    event_id = request.headers.get("x-webhook-event-id", "")
    signature = request.headers.get("x-webhook-signature", "")
    algorithm = request.headers.get("x-webhook-signature-alg", "")
    if (
        algorithm != "HMAC-SHA256"
        or not event_id
        or len(event_id) > 100
        or not re.fullmatch(r"[0-9a-f]{64}", signature)
    ):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        sent_at = int(timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid webhook timestamp") from exc
    if abs(int(time.time()) - sent_at) > 300:
        raise HTTPException(status_code=401, detail="Webhook timestamp expired")
    signed = timestamp.encode() + b"." + event_id.encode() + b"." + raw_body
    expected = hmac.new(settings.waafipay_webhook_secret.encode(), signed, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    return event_id


async def _find_event_attempt(
    event: str,
    details: dict[str, object],
    session: AsyncSession,
) -> WaafiPayAttempt | None:
    if event in {"refund", "void"}:
        transaction_id = details.get("original_transaction_id") or details.get("originalTransactionId")
        reference_id = details.get("original_reference_id") or details.get("reference_id")
        if isinstance(transaction_id, str):
            query = select(WaafiPayAttempt).where(WaafiPayAttempt.transaction_id == transaction_id)
        elif isinstance(reference_id, str):
            query = select(WaafiPayAttempt).where(WaafiPayAttempt.reference_id == reference_id)
        else:
            return None
    else:
        reference_id = details.get("reference_id")
        if not isinstance(reference_id, str):
            return None
        query = select(WaafiPayAttempt).where(WaafiPayAttempt.reference_id == reference_id)
    return (await session.execute(query.with_for_update())).scalar_one_or_none()


async def _apply_approved_event(
    attempt: WaafiPayAttempt,
    details: dict[str, object],
    session: AsyncSession,
) -> None:
    received_amount = _usd_amount(details.get("amount"))
    if details.get("currency") != "USD" or received_amount != attempt.amount:
        raise HTTPException(status_code=400, detail="Webhook amount or currency mismatch")
    payment = await session.get(Payment, attempt.charge_id, with_for_update=True)
    if payment is not None:
        paid_before = payment.amount_paid or 0
        if paid_before >= payment.amount:
            logger.error(
                "Late WaafiPay approval arrived after charge was settled charge_id=%s attempt_id=%s",
                payment.id,
                attempt.id,
            )
        else:
            payment.amount_paid = min(payment.amount, paid_before + float(attempt.amount))
            payment.status = "paid" if payment.amount_paid >= payment.amount else "partial"
            payment.paid_date = datetime.now(UTC).date().isoformat()
            payment.method = "waafipay"
        expiry = attempt.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if expiry < datetime.now(UTC):
            logger.warning(
                "Late WaafiPay approval received for expired checkout charge_id=%s attempt_id=%s",
                payment.id,
                attempt.id,
            )
    attempt.status = "approved"
    attempt.transaction_id = str(details.get("transaction_id", ""))[:50] or None
    attempt.order_id = str(details.get("order_id", ""))[:50] or attempt.order_id


async def _apply_reversal_event(
    attempt: WaafiPayAttempt,
    event: str,
    details: dict[str, object],
    session: AsyncSession,
) -> None:
    payment = await session.get(Payment, attempt.charge_id, with_for_update=True)
    if payment is None:
        return
    if details.get("currency") != "USD":
        raise HTTPException(status_code=400, detail="Webhook currency mismatch")
    outstanding_amount = attempt.amount - attempt.amount_refunded
    reversal_amount = outstanding_amount if event == "void" else _usd_amount(details.get("amount"))
    if (
        reversal_amount is None
        or reversal_amount <= 0
        or reversal_amount > outstanding_amount
        or reversal_amount > Decimal(str(payment.amount_paid or 0))
    ):
        raise HTTPException(status_code=400, detail="Invalid refund or void amount")
    attempt.amount_refunded += reversal_amount
    payment.amount_paid = max(0, payment.amount_paid - float(reversal_amount))
    payment.status = (
        "paid"
        if payment.amount_paid >= payment.amount
        else "partial"
        if payment.amount_paid > 0
        else "pending"
    )
    if payment.amount_paid == 0:
        payment.paid_date = None
        payment.method = None
        payment.deposited = False
        payment.deposited_date = None
    fully_reversed = attempt.amount_refunded >= attempt.amount
    attempt.status = "voided" if event == "void" else "refunded" if fully_reversed else "partially_refunded"


async def _process_purchase_event(
    event_id: str,
    event: str,
    details: dict[str, object],
    session: AsyncSession,
) -> None:
    if await session.get(WaafiPayWebhookEvent, event_id):
        return

    attempt = await _find_event_attempt(event, details, session)
    if not attempt:
        logger.warning("WaafiPay webhook references an unknown checkout or transaction")
        return

    provider_status = str(details.get("status", "")).upper()
    if event == "authorization" and provider_status == "APPROVED":
        await _apply_approved_event(attempt, details, session)
    elif event in {"refund", "void"} and provider_status in {"APPROVED", "SUCCESS", "COMPLETED", "VOIDED"}:
        await _apply_reversal_event(attempt, event, details, session)
    else:
        attempt.status = {
            "CANCELLED": "cancelled",
            "DECLINED": "declined",
            "FAILED": "failed",
        }.get(provider_status, "failed")

    record_audit(
        session,
        actor_user_id=None,
        action=f"waafipay_{event}_{attempt.status}",
        entity_type="payment",
        entity_id=attempt.charge_id,
    )
    session.add(WaafiPayWebhookEvent(event_id=event_id, attempt_id=attempt.id, event_type=event))
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        if await session.get(WaafiPayWebhookEvent, event_id):
            return
        raise


def _checkout_amount(payment: Payment) -> Decimal:
    if payment.status == "paid":
        raise HTTPException(status_code=409, detail="Charge already paid")
    remaining = Decimal(str(payment.amount)) - Decimal(str(payment.amount_paid or 0))
    amount = _usd_amount(remaining)
    if amount is None:
        raise HTTPException(status_code=409, detail="Charge amount must be a positive USD amount in cents")
    return amount


def _checkout_phone(tenant: Tenant) -> str:
    phone = "".join(char for char in (tenant.phone or "") if char.isdigit())
    if not phone.startswith("252") or not 9 <= len(phone) <= 15:
        raise HTTPException(
            status_code=422,
            detail="Add the tenant's international +252 phone number before online checkout.",
        )
    return phone


async def _find_active_attempt(
    charge_id: int,
    session: AsyncSession,
    now: datetime,
) -> WaafiPayAttempt | None:
    attempts = (
        (
            await session.execute(
                select(WaafiPayAttempt)
                .where(WaafiPayAttempt.charge_id == charge_id, WaafiPayAttempt.status == "pending")
                .order_by(WaafiPayAttempt.id.desc())
            )
        )
        .scalars()
        .all()
    )
    active = None
    for attempt in attempts:
        expires_at = attempt.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            attempt.status = "expired"
        elif active is None:
            active = attempt
    return active


@router.get("/payments/waafipay/availability", response_model=PaymentAvailability)
async def payment_availability(
    current: Annotated[TokenData, Depends(get_current_user)],
) -> PaymentAvailability:
    if current.role != "tenant":
        raise HTTPException(status_code=403, detail="Tenant access only.")
    return PaymentAvailability(available=_configuration_ready())


@router.post("/tenants/me/charges/{charge_id}/checkout", response_model=CheckoutResponse)
async def start_checkout(
    charge_id: int,
    current: Annotated[TokenData, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CheckoutResponse:
    if current.role != "tenant":
        raise HTTPException(status_code=403, detail="Tenant access only.")
    if not _configuration_ready():
        raise HTTPException(status_code=503, detail="Online payments are not configured yet.")

    tenant_ids = await tenant_ids_for_user(current.user_id, current.email, session)
    if not tenant_ids:
        raise HTTPException(status_code=404, detail="Charge not found")
    payment = (
        await session.execute(
            select(Payment)
            .where(Payment.id == charge_id, Payment.tenant_id.in_(tenant_ids))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not payment:
        raise HTTPException(status_code=404, detail="Charge not found")
    amount = _checkout_amount(payment)

    tenant = (await session.execute(select(Tenant).where(Tenant.id == payment.tenant_id))).scalar_one()
    phone = _checkout_phone(tenant)
    now = datetime.now(UTC)
    active_attempt = await _find_active_attempt(payment.id, session, now)
    if active_attempt:
        if active_attempt.checkout_url:
            return CheckoutResponse(checkout_url=active_attempt.checkout_url, status="pending")
        raise HTTPException(status_code=409, detail="Checkout is being prepared; try again shortly.")

    attempt = WaafiPayAttempt(
        charge_id=payment.id,
        reference_id=f"HM-{uuid4().hex}",
        callback_token=uuid4().hex,
        amount=amount,
        status="pending",
        expires_at=now + timedelta(minutes=settings.waafipay_checkout_timeout_minutes),
    )
    session.add(attempt)
    await session.commit()
    await session.refresh(attempt)

    try:
        checkout_url, order_id = await create_hpp_checkout(
            charge_id=payment.id,
            callback_token=attempt.callback_token,
            reference_id=attempt.reference_id,
            amount=amount,
            description=f"Rent {payment.period} - charge {payment.id}",
            subscription_id=phone,
        )
    except WaafiPayError as exc:
        attempt.status = "failed"
        await session.commit()
        logger.warning("WaafiPay checkout creation failed for charge %s: %s", payment.id, exc)
        raise HTTPException(status_code=502, detail="Payment provider could not start checkout.") from exc

    attempt.checkout_url = checkout_url
    attempt.order_id = order_id
    await session.commit()
    return CheckoutResponse(checkout_url=checkout_url, status="pending")


@router.post(
    "/payments/waafipay/charges/{charge_id}/release",
    response_model=ReleaseCheckoutResponse,
)
async def release_checkout(
    charge_id: int,
    _body: ReleaseCheckoutRequest,
    _: ManageTenants,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ReleaseCheckoutResponse:
    attempts = (
        (
            await session.execute(
                select(WaafiPayAttempt)
                .where(WaafiPayAttempt.charge_id == charge_id, WaafiPayAttempt.status == "pending")
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not attempts:
        raise HTTPException(status_code=404, detail="No pending checkout found for this charge")
    for attempt in attempts:
        attempt.status = "expired"
    await session.commit()
    return ReleaseCheckoutResponse(charge_id=charge_id, released_attempts=len(attempts))


@router.post("/payments/waafipay/webhook")
async def waafipay_webhook(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> dict[str, str]:
    raw_body = await _read_limited_body(request)
    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Invalid webhook payload")

    if payload.get("event") == "webhook.test":
        return {"status": "ok"}
    if not settings.waafipay_webhook_secret:
        raise HTTPException(status_code=503, detail="Webhook is not configured")
    event_id = _verify_signature(request, raw_body)
    if payload.get("merchant_uid") != settings.waafipay_merchant_uid:
        raise HTTPException(status_code=401, detail="Invalid webhook merchant")

    event = payload.get("event")
    details = payload.get("payment")
    if event not in {"authorization", "declined", "refund", "void"} or not isinstance(details, dict):
        return {"status": "ignored"}
    await _process_purchase_event(event_id, event, details, session)
    return {"status": "ok"}


def _return_page(charge_id: int | None) -> HTMLResponse:
    charge_query = f"&charge_id={charge_id}" if charge_id is not None else ""
    target = html.escape(
        f"{settings.frontend_url.rstrip('/')}/portal/payments?checkout=processing{charge_query}",
        quote=True,
    )
    content = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0;url={target}">'
        "<title>Returning to Harmaal</title></head><body>"
        f'<p>Payment submitted. <a href="{target}">Return to Harmaal</a></p>'
        "</body></html>"
    )
    return HTMLResponse(content=content, status_code=200)


@router.post("/payments/waafipay/hpp/success", include_in_schema=False)
async def hpp_success_return(charge_id: int | None = None) -> HTMLResponse:
    return _return_page(charge_id)


@router.post("/payments/waafipay/hpp/failure", include_in_schema=False)
async def hpp_failure_return(
    session: Annotated[AsyncSession, Depends(get_session)],
    charge_id: int | None = None,
    token: str | None = None,
) -> HTMLResponse:
    if charge_id is not None and token:
        attempt = (
            await session.execute(
                select(WaafiPayAttempt).where(
                    WaafiPayAttempt.charge_id == charge_id,
                    WaafiPayAttempt.callback_token == token,
                    WaafiPayAttempt.status == "pending",
                )
            )
        ).scalar_one_or_none()
        if attempt:
            attempt.status = "cancelled"
            await session.commit()
    return _return_page(charge_id)
