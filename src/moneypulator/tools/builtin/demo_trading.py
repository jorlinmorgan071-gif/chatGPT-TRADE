"""Demo trading tools: accounts, orders, risk guardian, positions.

Every order routed anywhere passes the server-side RiskGuardian immediately
before submission, inside this permission-checked/recorded/evented pipeline —
there is no path to a broker adapter that bypasses the risk check. Without a
configured demo-broker adapter the order tools are honestly ``unconfigured``
and never pretend to trade. Real-money routing is architecturally absent.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from ...common import utcnow
from ...config import Settings
from ...errors import AppError, ConflictError, NotFoundError, RiskRejectedError
from ...events.contracts import EventName
from ...market_data.persistence import latest_reference_price
from ...market_data.service import MarketDataService
from ...security.permissions import Permission
from ...trading import accounts as accounts_service
from ...trading import orders as orders_service
from ...trading.broker import (
    BrokerOrderRequest,
    BrokerOrderState,
    DemoBrokerError,
    resolve_broker,
)
from ...trading.paper import PaperBroker
from ...trading.risk_guardian import RiskGuardian
from ..types import Tool, ToolContext, ToolStatus

_DEMO_PERMISSIONS = frozenset({Permission.DEMO_TRADE})


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #


class DemoAccountCreateInput(BaseModel):
    starting_balance: float = Field(gt=0, le=100_000_000)
    currency: str = Field(default="USD", min_length=3, max_length=8)
    label: str = Field(default="", max_length=128)


class DemoAccountListInput(BaseModel):
    pass


class DemoOrderSubmitInput(BaseModel):
    demo_account_id: str = Field(min_length=8, max_length=44)
    instrument: str = Field(min_length=1, max_length=64)
    side: str = Field(pattern=r"^(buy|sell)$")
    order_type: str = Field(default="market", pattern=r"^(market|limit)$")
    quantity: float = Field(gt=0)
    limit_price: float | None = Field(default=None, gt=0)
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=64)
    #: Optional InstrumentSpec fields (Zhimski's contract): when supplied the
    #: venue validates the volume grid and converts P&L to account currency.
    instrument_spec: dict[str, Any] | None = Field(default=None)


class DemoOrderStatusInput(BaseModel):
    order_id: str = Field(min_length=8, max_length=44)


class DemoOrderCancelInput(BaseModel):
    order_id: str = Field(min_length=8, max_length=44)


class DemoOrdersListInput(BaseModel):
    demo_account_id: str | None = Field(default=None, min_length=8, max_length=44)
    limit: int = Field(default=100, ge=1, le=500)


class DemoPositionsListInput(BaseModel):
    demo_account_id: str | None = Field(default=None, min_length=8, max_length=44)


class RiskLimitsGetInput(BaseModel):
    pass


class RiskLimitsSetInput(BaseModel):
    max_risk_per_trade_pct: float | None = Field(default=None, gt=0, le=100)
    max_position_value: float | None = Field(default=None, gt=0)
    max_aggregate_exposure: float | None = Field(default=None, gt=0)
    max_open_positions: int | None = Field(default=None, ge=1, le=1000)
    max_daily_loss_pct: float | None = Field(default=None, gt=0, le=100)
    max_equity_drawdown_pct: float | None = Field(default=None, gt=0, le=100)
    min_trade_interval_seconds: int | None = Field(default=None, ge=0, le=86400)
    allowed_instruments: list[str] | None = Field(default=None, max_length=200)


class RiskEmergencyStopInput(BaseModel):
    activate: bool = True
    reason: str = Field(default="manual emergency stop", max_length=255)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _broker_status(settings: Settings) -> ToolStatus:
    resolution = resolve_broker(settings)
    if resolution.status == "operational":
        return ToolStatus.OPERATIONAL
    if resolution.status == "unavailable":
        return ToolStatus.UNAVAILABLE
    return ToolStatus.UNCONFIGURED


def _require_broker(ctx: ToolContext):
    resolution = resolve_broker(ctx.settings)
    if resolution.driver is None:
        # Defensive: the registry refuses non-operational tools first; this
        # guard protects direct (non-registry) misuse of the tool object.
        raise DemoBrokerError(f"no operational demo broker adapter: {resolution.detail}")
    return resolution


def _own_order(ctx: ToolContext, order_id: str):
    from sqlalchemy import select

    from ...db.models import Order

    order = ctx.db.scalar(select(Order).where(Order.id == order_id))
    if order is None or order.user_id != ctx.user_id:
        raise NotFoundError(f"order {order_id} not found")
    return order


# --------------------------------------------------------------------------- #
# Demo accounts
# --------------------------------------------------------------------------- #


class DemoAccountCreateTool(Tool[DemoAccountCreateInput]):
    name = "demo.account.create"
    description = (
        "Create a local simulated demo account ledger (starting balance in "
        "account currency). Execution requires a configured demo broker adapter."
    )
    input_model = DemoAccountCreateInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL  # local deterministic ledger operation

    def invoke(self, payload: DemoAccountCreateInput, ctx: ToolContext) -> dict[str, Any]:
        row = accounts_service.create_account(
            ctx.db,
            ctx.user_id or "",
            starting_balance=Decimal(str(payload.starting_balance)),
            currency=payload.currency,
            label=payload.label,
        )
        resolution = resolve_broker(self._settings)
        return accounts_service.account_view(row, broker_status=resolution.detail)


class DemoAccountListTool(Tool[DemoAccountListInput]):
    name = "demo.account.list"
    description = "List the caller's demo account ledgers."
    input_model = DemoAccountListInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: DemoAccountListInput, ctx: ToolContext) -> dict[str, Any]:
        rows = accounts_service.list_accounts(ctx.db, ctx.user_id or "")
        resolution = resolve_broker(self._settings)
        return {
            "accounts": [
                accounts_service.account_view(row, broker_status=resolution.detail)
                for row in rows
            ],
            "count": len(rows),
        }


# --------------------------------------------------------------------------- #
# Demo orders
# --------------------------------------------------------------------------- #


class DemoOrderSubmitTool(Tool[DemoOrderSubmitInput]):
    name = "demo.order.submit"
    description = (
        "Submit a demo order: validates input, enforces the server-side risk "
        "limits, then routes through the demo broker adapter. Requires a "
        "configured adapter; duplicate submissions with the same idempotency "
        "key return the original order."
    )
    input_model = DemoOrderSubmitInput
    required_permissions = _DEMO_PERMISSIONS
    external = True
    timeout_seconds = 10.0
    status_hint = (
        "configure MONEYPULATOR_DEMO_BROKER (no demo broker driver ships with "
        "this milestone; the seam refuses to trade without one)"
    )

    def __init__(self, settings: Settings, market: MarketDataService) -> None:
        self._settings = settings
        self._market = market
        self._guardian = RiskGuardian()

    def status(self) -> ToolStatus:
        return _broker_status(self._settings)

    def invoke(self, payload: DemoOrderSubmitInput, ctx: ToolContext) -> dict[str, Any]:
        account = accounts_service.get_account(
            ctx.db, ctx.user_id or "", payload.demo_account_id
        )
        if account is None:
            raise NotFoundError(f"demo account {payload.demo_account_id} not found")

        resolution = _require_broker(ctx)
        assert resolution.driver is not None  # noqa: S101 - guarded above

        orders_service.validate_order_request(
            instrument=payload.instrument,
            side=payload.side,
            order_type=payload.order_type,
            quantity=payload.quantity,
            limit_price=payload.limit_price,
            broker_supports_limit_orders=resolution.driver.supports_limit_orders,
        )

        # Duplicate-order protection: same key → the original order, never a
        # second submission.
        if payload.idempotency_key:
            existing = orders_service.find_by_idempotency_key(
                ctx.db, ctx.user_id or "", payload.idempotency_key
            )
            if existing is not None:
                return orders_service.order_view(existing, duplicate=True)

        # Reference price for risk assessment (effective-time freshness:
        # quote time or completed-candle close time; provider named so the
        # guardian can enforce provider executability).
        if payload.order_type == "market":
            reference = latest_reference_price(ctx.db, payload.instrument)
            reference_price = reference[0] if reference else None
            reference_age = (
                (utcnow() - reference[1]).total_seconds() if reference else None
            )
            reference_provider = reference.provider if reference else None
            market_operational = self._market.tool_status() is ToolStatus.OPERATIONAL
        else:
            reference_price = payload.limit_price
            reference_age = None
            reference_provider = None
            market_operational = True  # limit notional is self-contained

        decision = self._guardian.check_order(
            ctx.db,
            user_id=ctx.user_id or "",
            account=account,
            instrument=payload.instrument,
            order_type=payload.order_type,
            quantity=payload.quantity,
            reference_price=reference_price,
            reference_price_age_seconds=reference_age,
            market_data_operational=market_operational,
            reference_provider=reference_provider,
        )
        if not decision.allowed:
            ctx.bus.publish_new(
                EventName.RISK_LIMIT_REACHED,
                producer="risk-guardian",
                correlation_id=ctx.trace_id,
                actor_user_id=ctx.user_id,
                payload={
                    "limit": decision.limit,
                    "reason": decision.reason,
                    "observed": decision.observed,
                    "instrument": payload.instrument,
                },
            )
            raise RiskRejectedError(
                decision.limit or "unknown", decision.reason, decision.observed
            )

        try:
            order = orders_service.create_requested_order(
                ctx.db,
                account_id=account.id,
                user_id=ctx.user_id or "",
                instrument=payload.instrument,
                side=payload.side,
                order_type=payload.order_type,
                quantity=payload.quantity,
                limit_price=payload.limit_price,
                idempotency_key=payload.idempotency_key,
            )
        except IntegrityError:
            # Lost the SELECT-then-INSERT race: a concurrent submission
            # with the SAME (user_id, idempotency_key) inserted first -
            # the unique partial index is the arbiter (Mission 09; same
            # recovery pattern as the mission-job enqueue). The original
            # order is returned as a duplicate, never a second submission.
            if payload.idempotency_key:
                ctx.db.rollback()
                existing = orders_service.find_by_idempotency_key(
                    ctx.db, ctx.user_id or "", payload.idempotency_key
                )
                if existing is not None:
                    return orders_service.order_view(existing, duplicate=True)
            raise
        if payload.instrument_spec is not None:
            meta = dict(order.metadata_json or {})
            meta["instrument_spec"] = payload.instrument_spec
            order.metadata_json = meta
        request = BrokerOrderRequest(
            order_id=order.id,
            idempotency_key=payload.idempotency_key,
            instrument=payload.instrument,
            side=payload.side,
            order_type=payload.order_type,
            quantity=payload.quantity,
            limit_price=payload.limit_price,
            created_at=order.created_at,
            instrument_spec=payload.instrument_spec,
        )
        driver = resolution.driver
        try:
            if isinstance(driver, PaperBroker):
                submission = driver.submit_order(ctx.db, request, resolution.credentials)
            else:
                submission = driver.submit_order(request, resolution.credentials)
        except AppError:
            # The REQUESTED row remains as the audit trail of the attempt;
            # nothing pretends the order reached the venue.
            raise
        orders_service.apply_submission(order, submission)
        if isinstance(driver, PaperBroker):
            # SIMULATED immediate fills apply to the position ledger in the
            # SAME transaction (paper broker owns fill application; the
            # external adapter path books fills via reconciliation only).
            driver.apply_fills_to_positions(ctx.db, order)
        ctx.bus.publish_new(
            EventName.DEMO_ORDER_SUBMITTED,
            producer="demo-broker",
            correlation_id=ctx.trace_id,
            causation_id=order.id,
            actor_user_id=ctx.user_id,
            payload={
                "order_id": order.id,
                "broker_order_id": order.broker_order_id,
                "instrument": order.instrument,
                "side": order.side,
                "quantity": float(order.quantity),
                "order_type": order.order_type,
                "state": order.status,
                "execution": "paper_simulated" if resolution.is_paper else "external_broker",
            },
        )
        view = orders_service.order_view(order)
        view["simulated"] = resolution.is_paper
        return view


class DemoOrderStatusTool(Tool[DemoOrderStatusInput]):
    name = "demo.order.status"
    description = (
        "Read an order's state; with an operational broker adapter this "
        "RECONCILES broker-confirmed status/fills — a submission response is "
        "never treated as execution proof."
    )
    input_model = DemoOrderStatusInput
    required_permissions = _DEMO_PERMISSIONS
    external = True
    timeout_seconds = 10.0
    status_hint = "configure MONEYPULATOR_DEMO_BROKER (reconciliation needs a broker driver)"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def status(self) -> ToolStatus:
        return _broker_status(self._settings)

    def invoke(self, payload: DemoOrderStatusInput, ctx: ToolContext) -> dict[str, Any]:
        order = _own_order(ctx, payload.order_id)
        resolution = resolve_broker(ctx.settings)
        reconciled = False
        driver = resolution.driver
        if driver is not None and order.broker_order_id:
            if isinstance(driver, PaperBroker):
                broker_status = driver.order_status(
                    ctx.db, order.broker_order_id, resolution.credentials
                )
                previous_status = order.status
                orders_service.apply_broker_status(ctx.db, order, broker_status)
                # Paper fills (created at submission or at this reconciliation)
                # apply to the position ledger in THIS transaction.
                driver.apply_fills_to_positions(ctx.db, order)
                transitioned_to_confirmed = (
                    broker_status.state in (
                        BrokerOrderState.FILLED,
                        BrokerOrderState.PARTIALLY_FILLED,
                    )
                    and previous_status not in ("filled", "partially_filled")
                )
                if transitioned_to_confirmed:
                    ctx.bus.publish_new(
                        EventName.DEMO_ORDER_CONFIRMED,
                        producer="paper-venue",
                        correlation_id=ctx.trace_id,
                        causation_id=order.id,
                        actor_user_id=ctx.user_id,
                        payload={
                            "order_id": order.id,
                            "broker_order_id": order.broker_order_id,
                            "state": order.status,
                            "filled_quantity": broker_status.filled_quantity,
                            "average_fill_price": broker_status.average_fill_price,
                            "execution": "paper_simulated",
                            "fill_status": "paper_simulated_fill",
                            "simulated": True,
                        },
                    )
                reconciled = True
            else:
                broker_status = driver.order_status(
                    order.broker_order_id, resolution.credentials
                )
                previous_status = order.status
                orders_service.apply_broker_status(ctx.db, order, broker_status)
                transitioned_to_confirmed = (
                    broker_status.state in (
                        BrokerOrderState.FILLED,
                        BrokerOrderState.PARTIALLY_FILLED,
                    )
                    and previous_status not in ("filled", "partially_filled")
                )
                if transitioned_to_confirmed:
                    ctx.bus.publish_new(
                        EventName.DEMO_ORDER_CONFIRMED,
                        producer="demo-broker",
                        correlation_id=ctx.trace_id,
                        causation_id=order.id,
                        actor_user_id=ctx.user_id,
                        payload={
                            "order_id": order.id,
                            "broker_order_id": order.broker_order_id,
                            "state": order.status,
                            "filled_quantity": broker_status.filled_quantity,
                            "average_fill_price": broker_status.average_fill_price,
                            "execution": "external_broker",
                        },
                    )
                reconciled = True
        view = orders_service.order_view(order)
        view["reconciled_with_broker"] = reconciled
        if resolution.is_paper:
            view["execution"] = "paper_simulated"
            view["simulated"] = True
        if not reconciled:
            view["reconciliation"] = (
                "not reconciled: " + resolution.detail
            )
        return view


class DemoOrderCancelTool(Tool[DemoOrderCancelInput]):
    name = "demo.order.cancel"
    description = (
        "Request order cancellation through the broker adapter; the truth is "
        "read back via demo.order.status reconciliation."
    )
    input_model = DemoOrderCancelInput
    required_permissions = _DEMO_PERMISSIONS
    external = True
    timeout_seconds = 10.0
    status_hint = "configure MONEYPULATOR_DEMO_BROKER (cancellation needs a broker driver)"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def status(self) -> ToolStatus:
        return _broker_status(self._settings)

    def invoke(self, payload: DemoOrderCancelInput, ctx: ToolContext) -> dict[str, Any]:
        order = _own_order(ctx, payload.order_id)
        resolution = _require_broker(ctx)
        assert resolution.driver is not None  # noqa: S101 - guarded above
        if order.status in ("filled", "cancelled", "rejected", "expired"):
            raise ConflictError(f"order is already terminal ({order.status})")
        if not order.broker_order_id:
            raise ConflictError("order was never submitted to a venue")
        driver = resolution.driver
        if isinstance(driver, PaperBroker):
            accepted = driver.cancel_order(ctx.db, order.broker_order_id, resolution.credentials)
        else:
            accepted = driver.cancel_order(order.broker_order_id, resolution.credentials)
        meta = dict(order.metadata_json or {})
        meta["cancel_requested"] = accepted
        order.metadata_json = meta
        return {
            "order_id": order.id,
            "cancel_accepted": accepted,
            "note": "cancellation is confirmed only via demo.order.status reconciliation",
        }


class DemoOrdersListTool(Tool[DemoOrdersListInput]):
    name = "demo.orders.list"
    description = "List the caller's demo orders (newest first)."
    input_model = DemoOrdersListInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: DemoOrdersListInput, ctx: ToolContext) -> dict[str, Any]:
        rows = orders_service.list_orders(
            ctx.db, ctx.user_id or "", account_id=payload.demo_account_id,
            limit=payload.limit,
        )
        return {
            "orders": [orders_service.order_view(row) for row in rows],
            "count": len(rows),
        }


class DemoPositionsListTool(Tool[DemoPositionsListInput]):
    name = "demo.positions.list"
    description = "List the caller's demo positions (broker-confirmed fills only)."
    input_model = DemoPositionsListInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: DemoPositionsListInput, ctx: ToolContext) -> dict[str, Any]:
        rows = orders_service.list_positions(
            ctx.db, ctx.user_id or "", account_id=payload.demo_account_id
        )
        return {
            "positions": [orders_service.position_view(row) for row in rows],
            "count": len(rows),
        }


# --------------------------------------------------------------------------- #
# Risk guardian
# --------------------------------------------------------------------------- #


class RiskLimitsGetTool(Tool[RiskLimitsGetInput]):
    name = "risk.limits.get"
    description = "The caller's server-enforced demo risk limits."
    input_model = RiskLimitsGetInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self) -> None:
        self._guardian = RiskGuardian()

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: RiskLimitsGetInput, ctx: ToolContext) -> dict[str, Any]:
        row = self._guardian.limits_for(ctx.db, ctx.user_id or "")
        return _limits_view(row)


class RiskLimitsSetTool(Tool[RiskLimitsSetInput]):
    name = "risk.limits.set"
    description = "Set/adjust the caller's demo risk limits (conservative by default)."
    input_model = RiskLimitsSetInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self) -> None:
        self._guardian = RiskGuardian()

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: RiskLimitsSetInput, ctx: ToolContext) -> dict[str, Any]:
        overrides = payload.model_dump(exclude_unset=True)
        row, change = self._guardian.set_limits(ctx.db, ctx.user_id or "", overrides)
        view = _limits_view(row)
        # Versioned change record: the previous values survive in the output
        # (and in the audit trail with the exact before/after).
        view["change"] = change
        return view


class RiskEmergencyStopTool(Tool[RiskEmergencyStopInput]):
    name = "risk.emergency_stop"
    description = (
        "Halt (or clear) all demo order submission for the caller. While "
        "active, every order attempt is refused by the risk guardian."
    )
    input_model = RiskEmergencyStopInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self) -> None:
        self._guardian = RiskGuardian()

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: RiskEmergencyStopInput, ctx: ToolContext) -> dict[str, Any]:
        if payload.activate:
            row = self._guardian.emergency_stop(ctx.db, ctx.user_id or "", payload.reason)
        else:
            row = self._guardian.clear_emergency_stop(ctx.db, ctx.user_id or "")
        return _limits_view(row)


def _limits_view(row) -> dict[str, Any]:  # noqa: ANN001 - RiskLimitsRow
    return {
        "max_risk_per_trade_pct": float(row.max_risk_per_trade_pct),
        "max_position_value": float(row.max_position_value),
        "max_aggregate_exposure": float(row.max_aggregate_exposure),
        "max_open_positions": int(row.max_open_positions),
        "max_daily_loss_pct": float(row.max_daily_loss_pct),
        "max_equity_drawdown_pct": float(row.max_equity_drawdown_pct),
        "min_trade_interval_seconds": int(row.min_trade_interval_seconds),
        "allowed_instruments": row.allowed_instruments,
        "emergency_stop": {
            "active": bool(row.emergency_stop),
            "activated_at": row.emergency_stop_at.isoformat()
            if row.emergency_stop_at else None,
            "reason": row.emergency_stop_reason,
        },
    }
