"""Rent ledger endpoints — rent roll, overdue, recording payments, tenant ledger."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.db import get_session
from api.internal.audit import record_audit
from api.internal.auth import RequirePermission, TokenData, get_current_user
from api.internal.scoping import tenant_ids_for_user
from api.models.orm import Payment, Property, Tenant, WaafiPayAttempt
from api.models.schemas import ChargeCreate, ChargeRow, DepositRequest, PaymentResponse, RecordPaymentRequest

router = APIRouter(tags=["rent"])

ManageTenants = Annotated[TokenData, Depends(RequirePermission("manage_tenants"))]
ViewTenants = Annotated[TokenData, Depends(RequirePermission("view_tenants"))]


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def _derive_status(payment: Payment, today: str) -> str:
    if payment.status == "paid":
        return "paid"
    if payment.due_date and payment.due_date < today:
        return "overdue"
    if payment.amount_paid > 0:
        return "partial"
    return "pending"


@router.get("/rent/charges", response_model=list[ChargeRow])
async def rent_roll(
    _: ViewTenants,
    session: Annotated[AsyncSession, Depends(get_session)],
    status: str | None = None,
    period: str | None = None,
) -> list[ChargeRow]:
    today = _today()
    rows = (
        await session.execute(
            select(Payment, Tenant, Property)
            .join(Tenant, Payment.tenant_id == Tenant.id)
            .join(Property, Tenant.property_id == Property.id)
            .order_by(Payment.due_date.desc())
        )
    ).all()
    pending_attempts = (
        await session.execute(
            select(WaafiPayAttempt.charge_id, WaafiPayAttempt.expires_at).where(
                WaafiPayAttempt.status == "pending"
            )
        )
    ).all()
    now = datetime.now(UTC)
    active_checkout_ids = set()
    for charge_id, expires_at in pending_attempts:
        normalized_expiry = expires_at.replace(tzinfo=UTC) if expires_at.tzinfo is None else expires_at
        if normalized_expiry > now:
            active_checkout_ids.add(charge_id)
    charges: list[ChargeRow] = []
    for payment, tenant, prop in rows:
        derived = _derive_status(payment, today)
        if status and derived != status:
            continue
        if period and payment.period != period:
            continue
        charges.append(
            ChargeRow(
                id=payment.id,
                tenant_id=tenant.id,
                tenant_name=tenant.name,
                unit_label=tenant.unit_label,
                property_id=prop.id,
                property_address=prop.address,
                amount=payment.amount,
                amount_paid=payment.amount_paid,
                period=payment.period,
                due_date=payment.due_date,
                charge_type=payment.charge_type,
                description=payment.description,
                paid_date=payment.paid_date,
                status=derived,
                method=payment.method,
                deposited=payment.deposited,
                deposited_date=payment.deposited_date,
                checkout_pending=payment.id in active_checkout_ids,
            )
        )
    return charges


@router.get("/rent/overdue", response_model=list[ChargeRow])
async def overdue_charges(
    current: ViewTenants,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[ChargeRow]:
    return [c for c in await rent_roll(current, session) if c.status == "overdue"]


@router.post("/rent/charges", response_model=ChargeRow, status_code=201)
async def create_charge(
    body: ChargeCreate,
    current: ManageTenants,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ChargeRow:
    tenant = (await session.execute(select(Tenant).where(Tenant.id == body.tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    charge = Payment(
        tenant_id=tenant.id,
        amount=float(body.amount),
        period=body.period,
        due_date=body.due_date.isoformat(),
        charge_type=body.charge_type,
        description=body.description,
        status="pending",
    )
    session.add(charge)
    await session.flush()
    record_audit(
        session,
        actor_user_id=current.user_id,
        action="charge_created",
        entity_type="payment",
        entity_id=charge.id,
    )
    await session.commit()
    await session.refresh(charge)
    prop = (await session.execute(select(Property).where(Property.id == tenant.property_id))).scalar_one()
    return ChargeRow(
        id=charge.id,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        unit_label=tenant.unit_label,
        property_id=prop.id,
        property_address=prop.address,
        amount=charge.amount,
        amount_paid=charge.amount_paid,
        period=charge.period,
        due_date=charge.due_date,
        charge_type=charge.charge_type,
        description=charge.description,
        paid_date=charge.paid_date,
        status=_derive_status(charge, _today()),
        method=charge.method,
        deposited=charge.deposited,
        deposited_date=charge.deposited_date,
    )


@router.post("/charges/{charge_id}/pay", response_model=PaymentResponse)
async def record_payment(
    charge_id: int,
    body: RecordPaymentRequest,
    current: ManageTenants,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Payment:
    payment = (
        await session.execute(select(Payment).where(Payment.id == charge_id).with_for_update())
    ).scalar_one_or_none()
    if not payment:
        raise HTTPException(status_code=404, detail="Charge not found")
    if payment.status == "paid" or payment.amount_paid >= payment.amount:
        raise HTTPException(status_code=409, detail="Charge already paid")
    pending_checkouts = (
        (
            await session.execute(
                select(WaafiPayAttempt).where(
                    WaafiPayAttempt.charge_id == payment.id,
                    WaafiPayAttempt.status == "pending",
                )
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    active_checkouts = []
    for attempt in pending_checkouts:
        expires_at = attempt.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            attempt.status = "expired"
        else:
            active_checkouts.append(attempt)
    if active_checkouts:
        await session.commit()
        raise HTTPException(status_code=409, detail="An online checkout is still in progress")
    payment.amount_paid = payment.amount
    payment.status = "paid"
    payment.paid_date = body.paid_date or _today()
    payment.method = body.method or "cash"
    record_audit(
        session,
        actor_user_id=current.user_id,
        action="payment_recorded",
        entity_type="payment",
        entity_id=payment.id,
    )
    await session.commit()
    await session.refresh(payment)
    return payment


@router.patch("/charges/{charge_id}/deposit", response_model=PaymentResponse)
async def set_deposited(
    charge_id: int,
    body: DepositRequest,
    current: ManageTenants,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> Payment:
    """Check a paid cash charge off as deposited (or undo it)."""
    payment = (await session.execute(select(Payment).where(Payment.id == charge_id))).scalar_one_or_none()
    if not payment:
        raise HTTPException(status_code=404, detail="Charge not found")
    if payment.status != "paid" or payment.amount_paid < payment.amount:
        raise HTTPException(status_code=409, detail="Only paid charges can be deposited")
    previous_value = payment.deposited
    payment.deposited = body.deposited
    payment.deposited_date = (body.deposited_date or _today()) if body.deposited else None
    if previous_value != payment.deposited:
        record_audit(
            session,
            actor_user_id=current.user_id,
            action="payment_deposited" if payment.deposited else "payment_deposit_reversed",
            entity_type="payment",
            entity_id=payment.id,
        )
    await session.commit()
    await session.refresh(payment)
    return payment


@router.get("/tenants/me/charges", response_model=list[PaymentResponse])
async def my_charges(
    current: Annotated[TokenData, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[Payment]:
    if current.role != "tenant":
        raise HTTPException(status_code=403, detail="Tenant access only.")
    ids = await tenant_ids_for_user(current.user_id, current.email, session)
    if not ids:
        return []
    today = _today()
    payments = (
        (
            await session.execute(
                select(Payment).where(Payment.tenant_id.in_(ids)).order_by(Payment.due_date.desc())
            )
        )
        .scalars()
        .all()
    )
    # reflect derived overdue status to the tenant
    for p in payments:
        p.status = _derive_status(p, today)
    return list(payments)
