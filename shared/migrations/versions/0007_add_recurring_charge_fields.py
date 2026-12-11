"""add recurring charge fields

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11 01:26:19.701980
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'payments',
        sa.Column('charge_type', sa.String(length=24), server_default='rent', nullable=False),
    )
    op.add_column('payments', sa.Column('description', sa.String(length=200), nullable=True))
    op.add_column('payments', sa.Column('billing_key', sa.String(length=100), nullable=True))
    op.create_index('uq_payments_billing_key', 'payments', ['billing_key'], unique=True)


def downgrade() -> None:
    op.drop_index('uq_payments_billing_key', table_name='payments')
    op.drop_column('payments', 'billing_key')
    op.drop_column('payments', 'description')
    op.drop_column('payments', 'charge_type')
