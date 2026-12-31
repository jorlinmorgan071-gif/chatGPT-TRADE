"""Demo account ledger operations.

A demo account is a LOCAL SIMULATED LEDGER: starting/current balance in the
platform database. It is never an external broker account; order execution
against one requires a configured demo broker adapter (see broker.py), and
balances change only through broker-confirmed fills recorded by the
reconciliation flow — never by invention.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import DemoAccount

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Fixed broker label for the local simulated ledger (honest: not a broker).
LOCAL_LEDGER_BROKER = "local-simulated"


def create_account(
    session: Session,
    user_id: str,
    *,
    starting_balance: Decimal,
    currency: str = "USD",
    label: str = "",
) -> DemoAccount:
    if starting_balance <= 0:
        raise ValueError("starting_balance must be positive")
    row = DemoAccount(
        id=new_id("dac"),
        user_id=user_id,
        broker=LOCAL_LEDGER_BROKER,
        label=label[:128],
        currency=currency[:8].upper(),
        starting_balance=float(starting_balance),
        current_balance=float(starting_balance),
        status="active",
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def list_accounts(session: Session, user_id: str) -> list[DemoAccount]:
    return list(
        session.scalars(
            select(DemoAccount)
            .where(DemoAccount.user_id == user_id)
            .order_by(DemoAccount.created_at.desc())
        )
    )


def get_account(
    session: Session, user_id: str, account_id: str
) -> DemoAccount | None:
    """User-scoped fetch: another user's account is indistinguishable from
    a missing one (no existence leak)."""
    row = session.get(DemoAccount, account_id)
    if row is None or row.user_id != user_id:
        return None
    return row


def account_view(row: DemoAccount, *, broker_status: str) -> dict[str, Any]:
    """Public JSON view; always states the execution truth."""
    return {
        "id": row.id,
        "label": row.label,
        "currency": row.currency,
        "starting_balance": float(row.starting_balance),
        "current_balance": float(row.current_balance),
        "status": row.status,
        "created_at": row.created_at.isoformat(),
        "ledger": "local simulated ledger",
        "execution": broker_status,
    }
