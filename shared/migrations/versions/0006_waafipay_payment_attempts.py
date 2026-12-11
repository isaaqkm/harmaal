"""WaafiPay payment attempts and webhook idempotency

Revision ID: 0006
Revises: 0005
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "waafipay_attempts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("charge_id", sa.Integer(), sa.ForeignKey("payments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reference_id", sa.String(length=50), nullable=False),
        sa.Column("callback_token", sa.String(length=64), nullable=False, unique=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("status", sa.String(length=15), nullable=False, server_default="pending"),
        sa.Column("checkout_url", sa.String(length=500), nullable=True),
        sa.Column("order_id", sa.String(length=50), nullable=True),
        sa.Column("transaction_id", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_waafipay_attempts_charge_id", "waafipay_attempts", ["charge_id"])
    op.create_index("ix_waafipay_attempts_reference_id", "waafipay_attempts", ["reference_id"], unique=True)
    op.create_table(
        "waafipay_webhook_events",
        sa.Column("event_id", sa.String(length=100), primary_key=True),
        sa.Column(
            "attempt_id",
            sa.Integer(),
            sa.ForeignKey("waafipay_attempts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=30), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_waafipay_webhook_events_attempt_id", "waafipay_webhook_events", ["attempt_id"])


def downgrade() -> None:
    op.drop_index("ix_waafipay_webhook_events_attempt_id", table_name="waafipay_webhook_events")
    op.drop_table("waafipay_webhook_events")
    op.drop_index("ix_waafipay_attempts_reference_id", table_name="waafipay_attempts")
    op.drop_index("ix_waafipay_attempts_charge_id", table_name="waafipay_attempts")
    op.drop_table("waafipay_attempts")
