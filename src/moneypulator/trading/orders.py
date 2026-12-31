"""Demo order lifecycle: validation, idempotency, submission, reconciliation.

Honesty rules enforced here:
- an order is only marked SUBMITTED after the broker adapter acknowledged it;
- a submission response is never treated as execution: fills/status come from
  broker-confirmed reconciliation (``apply_broker_status``);
- idempotency keys make duplicate submissions return the original order
  instead of creating a second one;
- without an operational broker adapter, submission is honestly refused
  before any row is created.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import Order, Position
from .broker import BrokerOrderState, BrokerOrderStatus, BrokerSubmission

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Valid local states for an order row (superset of broker states).
VALID_SIDES = frozenset({"buy", "sell"})
VALID_ORDER_TYPES = frozenset({"market", "limit"})


def validate_order_request(
    *,
    instrument: str,
    side: str,
    order_type: str,
    quantity: float,
    limit_price: float | None,
    broker_supports_limit_orders: bool,
) -> None:
    """Deterministic order validation (raises InvalidInputError)."""
    from ..errors import InvalidInputError

    if not instrument or len(instrument) > 64:
        raise InvalidInputError("instrument must be 1..64 characters")
    if side not in VALID_SIDES:
        raise InvalidInputError(f"side must be one of {sorted(VALID_SIDES)}")
    if order_type not in VALID_ORDER_TYPES:
        raise InvalidInputError(f"order_type must be one of {sorted(VALID_ORDER_TYPES)}")
    if quantity <= 0:
        raise InvalidInputError("quantity must be positive")
    if Decimal(str(quantity)) != Decimal(str(quantity)).quantize(Decimal("1E-8")):
        raise InvalidInputError("quantity precision must not exceed 8 decimals")
    if order_type == "limit":
        if limit_price is None or limit_price <= 0:
            raise InvalidInputError("limit orders require a positive limit_price")
        if not broker_supports_limit_orders:
            raise InvalidInputError("the configured broker adapter does not support limit orders")


def find_by_idempotency_key(
    session: Session, user_id: str, idempotency_key: str
) -> Order | None:
    return session.scalar(
        select(Order).where(
            Order.user_id == user_id,
            Order.idempotency_key == idempotency_key,
        )
    )


def create_requested_order(
    session: Session,
    *,
    account_id: str,
    user_id: str,
    instrument: str,
    side: str,
    order_type: str,
    quantity: float,
    limit_price: float | None,
    idempotency_key: str | None,
) -> Order:
    """Persist a REQUESTED order row (pre-broker)."""
    row = Order(
        id=new_id("ord"),
        demo_account_id=account_id,
        user_id=user_id,
        instrument=instrument,
        side=side,
        order_type=order_type,
        quantity=float(quantity),
        limit_price=float(limit_price) if limit_price is not None else None,
        status=BrokerOrderState.REQUESTED.value,
        idempotency_key=idempotency_key,
        submitted_at=None,
        confirmed_at=None,
        metadata_json={},
        created_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def apply_submission(order: Order, submission: BrokerSubmission) -> Order:
    """Apply the broker's submission acknowledgement (NOT execution proof)."""
    order.broker_order_id = submission.broker_order_id
    order.status = submission.state.value
    order.submitted_at = utcnow()
    order.metadata_json = dict(order.metadata_json or {})
    if submission.message:
        order.metadata_json["broker_message"] = submission.message[:255]
    return order


def apply_broker_status(
    session: Session, order: Order, status: BrokerOrderStatus
) -> Order:
    """Reconcile an order with venue-reported status/fills.

    External adapters: broker-confirmed fills/costs book through this
    function (idempotent delta booking). PAPER orders (execution_source
    ``paper_simulated``) book fills/costs through the PaperBroker ledger in
    the same transaction instead — this function then updates status and
    metadata only, so nothing is ever double-booked."""
    order.status = status.state.value
    meta = dict(order.metadata_json or {})
    meta["filled_quantity"] = status.filled_quantity
    if status.average_fill_price is not None:
        meta["average_fill_price"] = status.average_fill_price
    if status.costs:
        meta["costs"] = status.costs

    if order.execution_source != "paper_simulated":
        # Idempotent fill booking: only the delta since the last
        # reconciliation extends the position.
        previous_fill = Decimal(str(meta.get("applied_fill_quantity", 0)))
        new_fill = Decimal(str(status.filled_quantity))
        if new_fill > previous_fill and status.average_fill_price is not None:
            delta = float(new_fill - previous_fill)
            _upsert_position(
                session, order=order, filled_quantity=delta,
                avg_price=status.average_fill_price,
            )
            meta["applied_fill_quantity"] = float(new_fill)

        # Idempotent costs booking (costs are cumulative per the contract).
        previous_costs = Decimal(str(meta.get("applied_costs_total", 0)))
        new_costs = sum(
            (Decimal(str(value)) for value in status.costs.values() if value), Decimal(0)
        )
        if new_costs > previous_costs:
            _apply_costs(session, order, new_costs - previous_costs)
            meta["applied_costs_total"] = float(new_costs)

    if status.state in (
        BrokerOrderState.FILLED,
        BrokerOrderState.PARTIALLY_FILLED,
        BrokerOrderState.CANCELLED,
        BrokerOrderState.REJECTED,
        BrokerOrderState.EXPIRED,
    ):
        order.confirmed_at = utcnow()
    order.metadata_json = meta
    return order


def _apply_costs(session: Session, order: Order, costs: Decimal) -> None:
    """Broker-confirmed costs are the only money movement applied to the
    local ledger here; realized PnL requires a closing flow the broker
    reports (not invented locally)."""
    from ..db.models import DemoAccount

    account = session.get(DemoAccount, order.demo_account_id)
    if account is None or costs <= 0:
        return
    account.current_balance = float(Decimal(str(account.current_balance)) - costs)


def _upsert_position(
    session: Session, *, order: Order, filled_quantity: float, avg_price: float | None
) -> None:
    """Broker-confirmed fill → position row (same instrument, same account)."""
    position = session.scalar(
        select(Position).where(
            Position.demo_account_id == order.demo_account_id,
            Position.instrument == order.instrument,
            Position.status == "open",
        )
    )
    if avg_price is None:
        # No confirmed price yet: nothing to book; the fill stays recorded on
        # the order row only (no invented average price).
        return
    if position is None:
        session.add(
            Position(
                id=new_id("pos"),
                demo_account_id=order.demo_account_id,
                user_id=order.user_id,
                instrument=order.instrument,
                side=order.side,
                quantity=filled_quantity,
                avg_price=avg_price,
                realized_pnl=None,
                status="open",
                opened_at=utcnow(),
            )
        )
    else:
        total = Decimal(str(position.quantity)) + Decimal(str(filled_quantity))
        old_value = Decimal(str(position.quantity)) * Decimal(str(position.avg_price or 0))
        new_value = Decimal(str(filled_quantity)) * Decimal(str(avg_price))
        blended = (old_value + new_value) / total if total > 0 else Decimal(0)
        position.quantity = float(total)
        position.avg_price = float(blended)


def list_orders(
    session: Session, user_id: str, *, account_id: str | None = None, limit: int = 100
) -> list[Order]:
    stmt = (
        select(Order)
        .where(Order.user_id == user_id)
        .order_by(Order.created_at.desc())
        .limit(max(1, limit))
    )
    if account_id:
        stmt = stmt.where(Order.demo_account_id == account_id)
    return list(session.scalars(stmt))


def list_positions(
    session: Session, user_id: str, *, account_id: str | None = None
) -> list[Position]:
    stmt = select(Position).where(Position.user_id == user_id).order_by(
        Position.opened_at.desc()
    )
    if account_id:
        stmt = stmt.where(Position.demo_account_id == account_id)
    return list(session.scalars(stmt))


def order_view(row: Order, *, duplicate: bool = False) -> dict[str, Any]:
    meta = dict(row.metadata_json or {})
    is_paper = row.execution_source == "paper_simulated"
    return {
        "id": row.id,
        "demo_account_id": row.demo_account_id,
        "instrument": row.instrument,
        "side": row.side,
        "order_type": row.order_type,
        "quantity": float(row.quantity),
        "limit_price": float(row.limit_price) if row.limit_price is not None else None,
        "status": row.status,
        "broker_order_id": row.broker_order_id,
        "idempotency_key": row.idempotency_key,
        "execution_source": row.execution_source or "external_broker_path",
        "simulated": is_paper,
        "fill_status": meta.get("fill_status", ""),
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "created_at": row.created_at.isoformat(),
        "broker_fills": {
            "filled_quantity": meta.get("filled_quantity"),
            "average_fill_price": meta.get("average_fill_price"),
            "costs": meta.get("costs"),
            "simulated": is_paper,
        },
        "duplicate": duplicate,
    }


def position_view(row: Position) -> dict[str, Any]:
    return {
        "id": row.id,
        "demo_account_id": row.demo_account_id,
        "instrument": row.instrument,
        "side": row.side,
        "quantity": float(row.quantity),
        "avg_price": float(row.avg_price) if row.avg_price is not None else None,
        "realized_pnl": float(row.realized_pnl) if row.realized_pnl is not None else None,
        "status": row.status,
        "opened_at": row.opened_at.isoformat() if row.opened_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
    }
