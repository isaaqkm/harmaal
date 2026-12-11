"""track payment balances and checkout expiry

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-11 01:30:57.995305
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('payments', sa.Column('amount_paid', sa.Float(), server_default='0', nullable=False))
    op.execute("UPDATE payments SET amount_paid = amount WHERE status = 'paid'")
    op.add_column('waafipay_attempts', sa.Column('amount_refunded', sa.Numeric(precision=12, scale=2), server_default='0', nullable=False))
    op.add_column('waafipay_attempts', sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE waafipay_attempts SET expires_at = created_at + interval '30 minutes'")
    op.alter_column('waafipay_attempts', 'expires_at', nullable=False)
    op.alter_column('waafipay_attempts', 'status',
                    existing_type=sa.VARCHAR(length=15),
                    type_=sa.String(length=20),
                    existing_nullable=False,
                    existing_server_default=sa.text("'pending'::character varying"))


def downgrade() -> None:
    op.alter_column('waafipay_attempts', 'status',
                    existing_type=sa.String(length=20),
                    type_=sa.VARCHAR(length=15),
                    existing_nullable=False,
                    existing_server_default=sa.text("'pending'::character varying"))
    op.drop_column('waafipay_attempts', 'expires_at')
    op.drop_column('waafipay_attempts', 'amount_refunded')
    op.drop_column('payments', 'amount_paid')
