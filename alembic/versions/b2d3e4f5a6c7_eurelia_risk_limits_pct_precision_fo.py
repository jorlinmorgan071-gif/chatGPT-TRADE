"""eurelia risk_limits: percent precision widened for PostgreSQL

Revision ID: b2d3e4f5a6c7
Revises: a1f2c4d7e8b9
Create Date: 2027-01-01 10:15:00.000000

Mission 09 (PostgreSQL paper-parity): the three percentage columns on
risk_limits were Numeric(6, 4) — max 99.9999 — while the tool contract
(risk.limits.set) accepts values up to le=100. SQLite does not enforce
numeric precision so every SQLite run silently stored 100.0; PostgreSQL
ENFORCES it and raised NumericValueOutOfRange. Widened to Numeric(8, 4)
(max 9999.9999) — a safe widening on both engines (PostgreSQL ALTER
TYPE to a wider numeric; SQLite rebuilt via batch mode, values
unchanged).
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = 'b2d3e4f5a6c7'
down_revision: str | None = 'a1f2c4d7e8b9'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("risk_limits") as batch:
        batch.alter_column(
            "max_risk_per_trade_pct",
            existing_type=sa.Numeric(6, 4),
            type_=sa.Numeric(8, 4),
            existing_nullable=False,
        )
        batch.alter_column(
            "max_daily_loss_pct",
            existing_type=sa.Numeric(6, 4),
            type_=sa.Numeric(8, 4),
            existing_nullable=False,
        )
        batch.alter_column(
            "max_equity_drawdown_pct",
            existing_type=sa.Numeric(6, 4),
            type_=sa.Numeric(8, 4),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("risk_limits") as batch:
        batch.alter_column(
            "max_risk_per_trade_pct",
            existing_type=sa.Numeric(8, 4),
            type_=sa.Numeric(6, 4),
            existing_nullable=False,
        )
        batch.alter_column(
            "max_daily_loss_pct",
            existing_type=sa.Numeric(8, 4),
            type_=sa.Numeric(6, 4),
            existing_nullable=False,
        )
        batch.alter_column(
            "max_equity_drawdown_pct",
            existing_type=sa.Numeric(8, 4),
            type_=sa.Numeric(6, 4),
            existing_nullable=False,
        )
