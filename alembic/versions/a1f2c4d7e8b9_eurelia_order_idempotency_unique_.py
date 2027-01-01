"""eurelia order idempotency: unique partial index + race arbiter

Revision ID: a1f2c4d7e8b9
Revises: be943b9f6cd8
Create Date: 2027-01-01 09:30:00.000000

Mission 09: the SELECT-then-INSERT duplicate check in demo.order.submit
is a race window - two concurrent submissions of the SAME
(user_id, idempotency_key) could both pass the lookup and both insert
(a second, double-booked order; reproduced deterministically once the
tool routes moved to FastAPI's threadpool). The database is now the
arbiter: a UNIQUE PARTIAL index on (user_id, idempotency_key) where
idempotency_key IS NOT NULL. NULL keys (no duplicate protection
requested) remain unrestricted. The tool path recovers from the
IntegrityError by re-reading the original order (duplicate response,
never a second submission).
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = 'a1f2c4d7e8b9'
down_revision: str | None = 'be943b9f6cd8'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index('ix_orders_user_idempotency', table_name='orders')
    op.create_index(
        'uq_orders_user_idempotency',
        'orders',
        ['user_id', 'idempotency_key'],
        unique=True,
        sqlite_where=sa.text('idempotency_key IS NOT NULL'),
        postgresql_where=sa.text('idempotency_key IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('uq_orders_user_idempotency', table_name='orders')
    op.create_index(
        'ix_orders_user_idempotency',
        'orders',
        ['user_id', 'idempotency_key'],
        unique=False,
    )
