"""Pydantic v2 request/response schemas.

All request models set ``extra="forbid"`` so unexpected fields are rejected at
the boundary (ported convention from avis_tools). Response models use
``from_attributes=True`` to read straight off ORM objects.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from api.internal.password_validation import validate_password_strength

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str
    role: str = "tenant"
    display_name: str | None = None
    phone: str | None = None

    @field_validator("display_name", "phone")
    @classmethod
    def blank_to_none(cls, v: str | None) -> str | None:
        v = v.strip() if v else v
        return v or None

    @field_validator("email")
    @classmethod
    def email_valid(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Invalid email address")
        return v

    @field_validator("role")
    @classmethod
    def role_valid(cls, v: str) -> str:
        # Self-registration cannot create admins.
        if v not in {"tenant", "owner"}:
            raise ValueError("Role must be 'tenant' or 'owner'")
        return v

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        validate_password_strength(v)
        return v


class VerifyMFARequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mfa_token: str
    code: str


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str

    @field_validator("email")
    @classmethod
    def email_valid(cls, value: str) -> str:
        value = value.strip().lower()
        if "@" not in value or "." not in value.split("@")[-1]:
            raise ValueError("Invalid email address")
        return value


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=20, max_length=200)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, value: str) -> str:
        validate_password_strength(value)
        return value


class PasswordResetResponse(BaseModel):
    message: str


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        validate_password_strength(v)
        return v


class ConfirmTotpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str


class DisableTotpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str


class SetupTotpResponse(BaseModel):
    secret: str
    qr_uri: str


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    role: str = "owner"
    display_name: str | None = None
    phone: str | None = None

    @field_validator("display_name", "phone")
    @classmethod
    def blank_to_none(cls, v: str | None) -> str | None:
        v = v.strip() if v else v
        return v or None

    @field_validator("email")
    @classmethod
    def email_valid(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Invalid email address")
        return v

    @field_validator("role")
    @classmethod
    def role_valid(cls, v: str) -> str:
        allowed = {"admin", "manager", "maintenance", "owner", "tenant"}
        if v not in allowed:
            raise ValueError(f"Role must be one of {sorted(allowed)}")
        return v


class AdminResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        validate_password_strength(v)
        return v


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    description: str | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    role: str
    display_name: str | None = None
    phone: str | None = None
    is_active: bool
    is_system: bool
    totp_enabled: bool
    must_change_password: bool
    is_otp: bool
    created_at: datetime
    last_login_at: datetime | None = None
    roles: list[RoleOut] = []
    permissions: list[str] = []


class LoginResponse(BaseModel):
    status: str = "ok"  # "ok" | "mfa_required"
    mfa_token: str | None = None
    user: UserResponse | None = None
    must_change_password: bool = False


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor_user_id: int | None = None
    action: str
    entity_type: str
    entity_id: str
    created_at: datetime


class CreateUserResponse(BaseModel):
    user: UserResponse
    generated_otp: str


# ---------------------------------------------------------------------------
# Business entities (ported from harmaal, Pydantic v2)
# ---------------------------------------------------------------------------


# --- Rent ledger ---


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    amount: float
    amount_paid: float = 0
    period: str
    due_date: str
    charge_type: str = "rent"
    description: str | None = None
    paid_date: str | None = None
    status: str
    method: str | None = None
    deposited: bool = False
    deposited_date: str | None = None
    tenant_id: int


class CheckoutResponse(BaseModel):
    checkout_url: str
    status: str


class PaymentAvailability(BaseModel):
    available: bool


class ReleaseCheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed_unpaid: Literal[True]


class ReleaseCheckoutResponse(BaseModel):
    charge_id: int
    released_attempts: int


class RecordPaymentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str | None = "cash"
    paid_date: str | None = None  # defaults to today on the server


class ChargeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: int = Field(gt=0)
    amount: Decimal = Field(gt=0, decimal_places=2)
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    due_date: date
    charge_type: Literal["rent", "prorated_rent", "deposit", "late_fee", "adjustment"]
    description: str = Field(min_length=1, max_length=200)


class DepositRequest(BaseModel):
    """Toggle a paid cash charge between 'on hand' and 'deposited'."""

    model_config = ConfigDict(extra="forbid")
    deposited: bool
    deposited_date: str | None = None  # defaults to today when marking deposited


class ChargeRow(BaseModel):
    """A rent-roll row enriched with tenant/property context for staff views."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    tenant_id: int
    tenant_name: str
    unit_label: str | None = None
    property_id: int | None = None
    property_address: str | None = None
    amount: float
    amount_paid: float = 0
    period: str
    due_date: str
    charge_type: str = "rent"
    description: str | None = None
    paid_date: str | None = None
    status: str  # pending | paid | overdue (derived)
    method: str | None = None
    deposited: bool = False
    deposited_date: str | None = None
    checkout_pending: bool = False


# --- Expenses & cash reporting ---


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=1, max_length=200)
    amount: float = Field(gt=0)
    category: str = "general"
    period: str = Field(pattern=r"^\d{4}-\d{2}$")  # YYYY-MM
    spent_date: str | None = None  # defaults to today
    paid_in_cash: bool = True
    property_id: int | None = None


class ExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    description: str
    amount: float
    category: str
    period: str
    spent_date: str
    paid_in_cash: bool
    property_id: int | None = None
    property_address: str | None = None


class MonthlyFinancials(BaseModel):
    """One month's rent + cash-drawer rollup for the manager view."""

    period: str  # YYYY-MM
    # Rent ledger
    due: float
    collected: float
    outstanding: float
    # Cash drawer (a three-way split of cash actually collected this period)
    cash_collected: float
    cash_deposited: float
    cash_spent_on_expenses: float
    cash_on_hand: float
    # Counts for context
    charge_count: int
    paid_count: int
    undeposited_count: int  # paid cash charges not yet checked off as deposited


# --- Tenants & properties ---


class TenantCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    email: str
    phone: str | None = None
    rent_amount: float
    lease_start_date: str
    lease_end_date: str
    unit_label: str | None = None

    @field_validator("phone", "unit_label")
    @classmethod
    def blank_to_none(cls, v: str | None) -> str | None:
        v = v.strip() if v else v
        return v or None


class TenantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    phone: str | None = None
    rent_amount: float
    lease_start_date: str
    lease_end_date: str
    unit_label: str | None = None
    property_id: int
    user_id: int | None = None
    payments: list[PaymentResponse] = []


class PropertyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str
    units: int
    description: str | None = None


class PropertyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    address: str
    units: int
    description: str | None = None
    owner_id: int
    tenants: list[TenantResponse] = []


# --- Work orders ---


class WorkOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    property_id: int
    tenant_id: int | None = None
    unit_label: str | None = None
    title: str
    description: str
    category: str
    priority: str = "medium"


class WorkOrderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = None
    assigned_to: int | None = None
    priority: str | None = None
    cost: float | None = None
    paid_in_cash: bool | None = None
    scheduled_for: str | None = None


class StaffOut(BaseModel):
    id: int
    name: str
    email: str


class WorkOrderMessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: str


class WorkOrderMessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    author_id: int | None = None
    author_name: str
    author_role: str
    body: str
    created_at: datetime


class WorkOrderResponse(BaseModel):
    id: int
    property_id: int
    property_address: str | None = None
    tenant_id: int | None = None
    tenant_name: str | None = None
    unit_label: str | None = None
    title: str
    description: str
    category: str
    priority: str
    status: str
    assigned_to: int | None = None
    assignee_name: str | None = None
    created_by: int | None = None
    cost: float | None = None
    paid_in_cash: bool = True
    scheduled_for: str | None = None
    completed_at: str | None = None
    created_at: datetime
    messages: list[WorkOrderMessageOut] = []


# --- Dashboards ---


class AdminDashboard(BaseModel):
    total_properties: int
    total_units: int
    occupied_units: int
    occupancy_rate: float
    total_tenants: int
    billed_this_month: float
    collected_this_month: float
    outstanding: float
    overdue_count: int
    open_work_orders: int
    maintenance_spend_ytd: float


class OverdueTenant(BaseModel):
    tenant_id: int
    name: str
    unit_label: str | None = None
    property_address: str | None = None
    amount: float
    months_overdue: int


class ManagerDashboard(BaseModel):
    due_this_month: float
    collected_this_month: float
    overdue_total: float
    overdue: list[OverdueTenant] = []
    work_orders_by_status: dict[str, int] = {}
    open_work_orders: int


class MaintenanceDashboard(BaseModel):
    by_status: dict[str, int] = {}
    open_count: int
    in_progress_count: int
    completed_count: int


class DetailResponse(BaseModel):
    detail: str
