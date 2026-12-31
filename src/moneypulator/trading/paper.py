"""Eurelia's internal PaperBroker: a first-party SIMULATED execution venue.

This is a genuine deterministic simulator - NOT an external broker and NOT
a test double. Every account, order and fill it produces is labelled
SIMULATED / PAPER / ``paper_simulated``; fills use the distinct status
``paper_simulated_fill`` and are NEVER represented as broker-confirmed.

Honesty contract:
- Pricing uses REAL market observations persisted by the market-data service
  (quote mid when fresh, else the latest closed candle). No observation ->
  the order is rejected with the precise reason; prices are never invented.
- Fill assumptions are deterministic, configurable and persisted with EVERY
  fill (spread, slippage, commission, latency policy, session rule, model
  version) so results are reproducible.
- Market orders fill immediately under the documented
  ``deterministic_immediate`` latency policy (ack + fill in one tick; no
  randomness, no artificial delay). Limit orders rest as ``accepted`` and
  are re-evaluated against the latest observation at each reconciliation.
- Fills are append-only rows (paper_fills) applied to the position ledger
  exactly once ((order_id, fill_seq) unique, applied flag) - double booking
  is impossible, and retries of a submission never duplicate a fill.
- The EXTERNAL broker adapter registry stays separate and empty; this
  venue is resolved only via ``MONEYPULATOR_DEMO_BROKER=paper-simulated``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import Order, PaperFillRow, Position
from ..errors import InvalidInputError
from ..market_data.persistence import _candle_close_time
from .broker import (
    PAPER_BROKER_NAME,
    BrokerOrderRequest,
    BrokerOrderState,
    BrokerOrderStatus,
    BrokerSubmission,
    DemoBrokerError,
)
from .instruments import InstrumentSpec

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Distinct fill status for paper fills - never "broker-confirmed".
PAPER_FILL_STATUS = "paper_simulated_fill"


class PaperFillAssumptions(BaseModel):
    """Deterministic fill model snapshot, persisted with every fill."""

    model_config = ConfigDict(extra="forbid")

    fill_model_version: str = "paper-1.0"
    spread: Decimal = Field(default=Decimal("0"), ge=0,
                            description="full bid-ask spread in price units")
    slippage: Decimal = Field(default=Decimal("0"), ge=0,
                              description="adverse slippage in price units per side")
    commission_per_unit: Decimal = Field(
        default=Decimal("0"), ge=0,
        description="commission per volume unit per side, account currency")
    latency_policy: str = "deterministic_immediate"
    session_rule: str = "continuous"
    #: freshness window for pricing observations; measured from the quote
    #: time or the completed candle's CLOSE time (default suits candles;
    #: quotes are additionally gated by the 60s risk-guardian window).
    max_price_age_seconds: float = 600.0
    venue: str = "internal paper simulator (SIMULATED, first-party; not an external broker)"

    def adverse_buy_price(self, reference: Decimal) -> Decimal:
        """BUY fill price: mid + half spread + slippage (adverse)."""
        return reference + self.spread / 2 + self.slippage

    def adverse_sell_price(self, reference: Decimal) -> Decimal:
        """SELL fill price: mid - half spread - slippage (adverse)."""
        return reference - self.spread / 2 - self.slippage

    def commission(self, quantity: Decimal) -> Decimal:
        return self.commission_per_unit * quantity

    def snapshot(self) -> dict[str, Any]:
        return {
            "fill_model_version": self.fill_model_version,
            "spread": str(self.spread),
            "slippage": str(self.slippage),
            "commission_per_unit": str(self.commission_per_unit),
            "latency_policy": self.latency_policy,
            "session_rule": self.session_rule,
            "max_price_age_seconds": self.max_price_age_seconds,
            # Financing is deliberately NOT simulated: positions accrue no
            # carry/interest. Stated with every fill so no one infers it.
            "financing": "not simulated (no overnight carry)",
            "venue": self.venue,
            "simulated": True,
        }


def _as_decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _snap_to_tick(
    price: Decimal, spec: InstrumentSpec | None, *, side: str
) -> tuple[Decimal, bool]:
    """Snap a computed fill price onto the instrument's tick grid.

    Price-precision validation (Mission 05): a computed adverse price may
    land between ticks; it is quantized to the nearest tick IN THE ADVERSE
    direction (buys round up, sells round down), deterministically. Returns
    (price, snapped?) - the snap is recorded in the fill's audit trail."""
    from decimal import ROUND_CEILING, ROUND_FLOOR

    if spec is None or spec.tick_size <= 0:
        return price, False
    ticks = price / spec.tick_size
    rounding = ROUND_CEILING if side == "buy" else ROUND_FLOOR
    snapped = ticks.quantize(Decimal("1"), rounding=rounding) * spec.tick_size
    return snapped, snapped != price


class PaperBroker:
    """The internal simulated venue. Shares the adapter method surface with
    the external seam, but every method takes the CALLER'S session so fills,
    positions and events join the caller's transaction atomically."""

    name = PAPER_BROKER_NAME
    requires_credentials = False
    supports_limit_orders = True
    supports_order_cancel = True
    is_paper = True  # marks SIMULATED execution; external drivers stay False

    def __init__(self, assumptions: PaperFillAssumptions | None = None) -> None:
        self.assumptions = assumptions or PaperFillAssumptions()

    # ------------------------------------------------------------------ #
    # Pricing from real observations
    # ------------------------------------------------------------------ #

    def _reference_price(
        self, session: Session, instrument: str
    ) -> tuple[Decimal, dict[str, Any]]:
        """Latest usable REAL observation from an EXECUTABLE-pricing
        provider: fresh quote mid, else the latest closed candle close.

        Reference-rate providers (frankfurter: published daily middle
        rates) are structurally barred from pricing paper fills — a
        reference number is not executable pricing. Returns
        (price, provenance) or raises."""
        from ..market_data.persistence import list_observations
        from ..market_data.service import is_executable_observation

        def _provider_refusal(rows: list) -> DemoBrokerError:
            non_executable = sorted({
                row.provider for row in rows
                if not is_executable_observation(row.provider, row.payload)
            })
            if non_executable:
                return DemoBrokerError(
                    f"no executable pricing for {instrument!r}: the only "
                    f"observations come from non-executable reference "
                    f"provider(s) {non_executable} (published reference "
                    "rates are not paper-execution prices); the paper venue "
                    "refuses to price on them"
                )
            return DemoBrokerError(
                f"no usable market observation for {instrument!r} within "
                f"{self.assumptions.max_price_age_seconds:g}s; the paper venue "
                "refuses to price on stale or missing data"
            )

        quotes = [
            row for row in list_observations(session, instrument=instrument, kind="quote", limit=1)
            if is_executable_observation(row.provider, row.payload)
        ]
        if quotes:
            row = quotes[0]
            mid = (row.payload or {}).get("mid")
            if mid is not None:
                age = (utcnow() - row.observed_at).total_seconds()
                if age <= self.assumptions.max_price_age_seconds:
                    return _as_decimal(mid), {
                        "kind": "quote_mid",
                        "observed_at": row.observed_at.isoformat(),
                        "provider": row.provider,
                        "observation_id": row.id,
                        "age_seconds": round(age, 1),
                    }
        candles = [
            row for row in list_observations(session, instrument=instrument, limit=2)
            if is_executable_observation(row.provider, row.payload)
            and (row.payload or {}).get("kind") == "candle"
            and (row.payload or {}).get("complete") is not False
            and row.timeframe
        ]
        if candles:
            row = candles[0]
            close = (row.payload or {}).get("close")
            close_time = _candle_close_time(row)
            if close is not None and close_time is not None:
                # Freshness from the candle's CLOSE, never its open. A closed
                # candle remains the honest reference for its FULL interval
                # (an hourly mission may tick up to an hour after the close),
                # so the candle window scales with its own timeframe.
                from ..market_data.contracts import Timeframe as _TF

                timeframe_seconds = _TF(row.timeframe).seconds
                window = max(
                    self.assumptions.max_price_age_seconds,
                    timeframe_seconds + 120.0,
                )
                age = (utcnow() - close_time).total_seconds()
                if age <= window:
                    return _as_decimal(close), {
                        "kind": "closed_candle_close",
                        "observed_at": row.observed_at.isoformat(),
                        "closed_at": close_time.isoformat(),
                        "provider": row.provider,
                        "timeframe": row.timeframe,
                        "observation_id": row.id,
                        "age_seconds": round(age, 1),
                    }
        # Honest reason: stale/missing vs non-executable-provider data.
        recent = list_observations(session, instrument=instrument, limit=3)
        raise _provider_refusal(recent)

    # ------------------------------------------------------------------ #
    # Adapter surface (session-bound; fills join the caller's transaction)
    # ------------------------------------------------------------------ #

    def account_metadata(self, session: Session, credentials: dict[str, str]) -> dict[str, Any]:
        return {
            "venue": "internal paper simulator",
            "simulated": True,
            "fill_model_version": self.assumptions.fill_model_version,
            "execution_labels": ["SIMULATED", "PAPER", PAPER_FILL_STATUS],
        }

    def market_available(self, session: Session, instrument: str) -> bool:
        try:
            self._reference_price(session, instrument)
        except DemoBrokerError:
            return False
        return True

    def submit_order(
        self,
        session: Session,
        request: BrokerOrderRequest,
        credentials: dict[str, str],
    ) -> BrokerSubmission:
        order = session.get(Order, request.order_id)
        if order is None:
            raise DemoBrokerError(f"order row missing for paper submission: {request.order_id}")

        if order.execution_source and order.execution_source != "paper_simulated":
            raise DemoBrokerError(
                "order is not routed to the paper venue; refusing mixed execution"
            )

        try:
            reference, provenance = self._reference_price(session, request.instrument)
        except DemoBrokerError as exc:
            return BrokerSubmission(
                broker_order_id=None,
                state=BrokerOrderState.REJECTED,
                message=str(exc)[:255],
            )

        # Deterministic volume grid checks when an instrument spec is supplied.
        spec_json = (request.instrument_spec or None)
        if spec_json:
            spec = InstrumentSpec.model_validate(spec_json)
            # Market-session check: FX/metals trade 24/5 - the paper venue
            # refuses to fill during weekend market closure (UTC), because
            # there is no honest executable price to fill against.
            if spec.asset_class in ("forex", "metals") and utcnow().weekday() >= 5:
                return BrokerSubmission(
                    broker_order_id=None,
                    state=BrokerOrderState.REJECTED,
                    message=(
                        f"{spec.asset_class} market session closed (weekend UTC); "
                        "the paper venue refuses to fill while the market is closed"
                    ),
                )
            try:
                volume = spec.normalize_volume(_as_decimal(request.quantity))
                if volume <= 0:
                    raise InvalidInputError(
                        f"volume snaps to zero on the lot grid for {spec.symbol}"
                    )
            except InvalidInputError as exc:
                return BrokerSubmission(
                    broker_order_id=None,
                    state=BrokerOrderState.REJECTED,
                    message=f"volume rejected by instrument contract: {exc}",
                )

        # Fill audit trail (Mission 05): the decision time and the exact
        # reference price the fill was priced from, next to the provenance
        # already recorded per fill.
        provenance = {
            **provenance,
            "reference_price": float(reference),
            "decision_at": (
                request.created_at.isoformat() if request.created_at else utcnow().isoformat()
            ),
        }

        buy = request.side == "buy"
        if request.order_type == "market":
            price = (
                self.assumptions.adverse_buy_price(reference)
                if buy
                else self.assumptions.adverse_sell_price(reference)
            )
            price, snapped = _snap_to_tick(
                price, spec if spec_json else None, side="buy" if buy else "sell"
            )
            if snapped:
                provenance = {**provenance, "price_snapped_to_tick": True}
            fill = self._create_fill(session, order, request, price=price,
                                    quantity=_as_decimal(request.quantity),
                                    provenance=provenance)
            return BrokerSubmission(
                broker_order_id=fill["broker_order_id"],
                state=BrokerOrderState.SUBMITTED,
                message=(
                    "paper venue acknowledged; fill recorded under the "
                    "deterministic_immediate latency policy (SIMULATED)"
                ),
            )

        # Limit order: fill only if the adverse price crosses the limit now;
        # otherwise rest as accepted (re-evaluated at each reconciliation).
        limit = _as_decimal(request.limit_price or 0)
        if limit <= 0:
            return BrokerSubmission(
                broker_order_id=None, state=BrokerOrderState.REJECTED,
                message="limit orders require a positive limit_price",
            )
        adverse = (
            self.assumptions.adverse_buy_price(reference)
            if buy
            else self.assumptions.adverse_sell_price(reference)
        )
        adverse, snapped_limit = _snap_to_tick(
            adverse, spec if spec_json else None, side="buy" if buy else "sell"
        )
        if snapped_limit:
            provenance = {**provenance, "price_snapped_to_tick": True}
        crosses = adverse <= limit if buy else adverse >= limit
        broker_order_id = f"PPR-{uuid4().hex[:16]}"
        if crosses:
            fill = self._create_fill(session, order, request, price=adverse,
                                     quantity=_as_decimal(request.quantity),
                                     provenance=provenance,
                                     broker_order_id=broker_order_id)
            del fill
            return BrokerSubmission(
                broker_order_id=broker_order_id,
                state=BrokerOrderState.SUBMITTED,
                message="paper venue acknowledged; crossing limit filled (SIMULATED)",
            )
        return BrokerSubmission(
            broker_order_id=broker_order_id,
            state=BrokerOrderState.ACCEPTED,
            message=(
                "limit not crossed by the current observation; order rests "
                "(SIMULATED) and is re-evaluated on each reconciliation"
            ),
        )

    def order_status(
        self, session: Session, broker_order_id: str, credentials: dict[str, str]
    ) -> BrokerOrderStatus:
        """Reconciliation: recompute state from persisted fills; resting
        limit orders re-evaluate against the CURRENT observation."""
        from sqlalchemy import select

        order = session.scalar(select(Order).where(Order.broker_order_id == broker_order_id))
        if order is None:
            raise DemoBrokerError(f"unknown paper order: {broker_order_id}")
        fills = list(
            session.scalars(
                select(PaperFillRow)
                .where(PaperFillRow.order_id == order.id)
                .order_by(PaperFillRow.fill_seq.asc())
            )
        )
        if not fills:
            # Resting limit: try to fill against the latest observation now.
            if order.order_type == "limit" and order.status in (
                "accepted", "submitted", "partially_filled",
            ):
                return self._try_resting_fill(session, order)
            state = BrokerOrderState(order.status) if order.status in (
                "rejected", "cancelled", "expired", "filled",
            ) else BrokerOrderState.ACCEPTED
            return BrokerOrderStatus(
                broker_order_id=broker_order_id,
                state=state,
                updated_at=utcnow(),
                raw={"execution": PAPER_FILL_STATUS, "simulated": True},
            )
        filled_qty = sum(_as_decimal(fill.quantity) for fill in fills)
        avg_price = (
            sum(_as_decimal(fill.price) * _as_decimal(fill.quantity) for fill in fills)
            / filled_qty
            if filled_qty > 0 else None
        )
        costs: dict[str, float] = {}
        for fill in fills:
            for key, value in (fill.costs or {}).items():
                costs[key] = costs.get(key, 0.0) + float(value)
        order_qty = _as_decimal(order.quantity)
        state = (
            BrokerOrderState.FILLED
            if filled_qty >= order_qty
            else BrokerOrderState.PARTIALLY_FILLED
        )
        return BrokerOrderStatus(
            broker_order_id=broker_order_id,
            state=state,
            filled_quantity=float(filled_qty),
            average_fill_price=float(avg_price) if avg_price is not None else None,
            costs=costs,
            updated_at=utcnow(),
            raw={"execution": PAPER_FILL_STATUS, "simulated": True},
        )

    def cancel_order(
        self, session: Session, broker_order_id: str, credentials: dict[str, str]
    ) -> bool:
        order = session.scalar(select(Order).where(Order.broker_order_id == broker_order_id))
        if order is None:
            return False
        fills = list(
            session.scalars(select(PaperFillRow).where(PaperFillRow.order_id == order.id))
        )
        # Any fill means nothing left to cancel; a resting order cancels trivially.
        return not fills

    # ------------------------------------------------------------------ #
    # Position ledger application (side-aware, exactly-once)
    # ------------------------------------------------------------------ #

    def apply_fills_to_positions(self, session: Session, order: Order) -> list[PaperFillRow]:
        """Apply every unapplied fill of this order to the position ledger:
        same side adds, opposite side reduces/closes with realised P&L, and
        an excess flips the position. Each fill applies exactly once."""
        fills = list(
            session.scalars(
                select(PaperFillRow)
                .where(PaperFillRow.order_id == order.id)
                .order_by(PaperFillRow.fill_seq.asc())
            )
        )
        for fill in fills:
            if fill.applied:
                continue
            self._apply_one_fill(session, order, fill)
            fill.applied = True
        session.flush()
        return fills

    def _apply_one_fill(self, session: Session, order: Order, fill: PaperFillRow) -> None:
        from ..db.models import DemoAccount

        spec = None
        meta = order.metadata_json or {}
        if meta.get("instrument_spec"):
            spec = InstrumentSpec.model_validate(meta["instrument_spec"])
        quantity = _as_decimal(fill.quantity)
        fill_price = _as_decimal(fill.price)

        # Commission debits the ledger exactly once per fill (fill.applied
        # guards re-application; realized P&L is booked below).
        account = session.get(DemoAccount, order.demo_account_id)
        if account is not None:
            commission = _as_decimal((fill.costs or {}).get("commission", 0))
            if commission != 0:
                account.current_balance = float(
                    _as_decimal(account.current_balance) - commission
                )

        position = session.scalar(
            select(Position).where(
                Position.demo_account_id == order.demo_account_id,
                Position.instrument == order.instrument,
                Position.status == "open",
            )
        )
        remaining = quantity
        if (
            position is not None
            and position.side != fill.side
            and _as_decimal(position.quantity) > 0
        ):
            close_qty = min(_as_decimal(position.quantity), remaining)
            entry = _as_decimal(position.avg_price or 0)
            # P&L follows the POSITION direction (the closing fill has the
            # opposite side): long closed by sell gains (exit - entry);
            # short closed by buy gains (entry - exit).
            position_direction = Decimal(1) if position.side == "buy" else Decimal(-1)
            gross = (fill_price - entry) * close_qty * position_direction
            if spec is not None:
                gross = gross * spec.contract_size * spec.conversion_to_account()
            position.realized_pnl = float(_as_decimal(position.realized_pnl or 0) + gross)
            position.quantity = float(_as_decimal(position.quantity) - close_qty)
            remaining -= close_qty
            if _as_decimal(position.quantity) == 0:
                position.status = "closed"
                position.closed_at = utcnow()

        if remaining > 0:
            if position is not None and position.status == "open" and position.side == fill.side:
                total = _as_decimal(position.quantity) + remaining
                blended = (
                    _as_decimal(position.quantity) * _as_decimal(position.avg_price or 0)
                    + remaining * fill_price
                ) / total
                position.quantity = float(total)
                position.avg_price = float(blended)
            else:
                session.add(
                    Position(
                        id=new_id("pos"),
                        demo_account_id=order.demo_account_id,
                        user_id=order.user_id,
                        instrument=order.instrument,
                        side=fill.side,
                        quantity=float(remaining),
                        avg_price=float(fill_price),
                        realized_pnl=0,
                        status="open",
                        opened_at=utcnow(),
                    )
                )
                session.flush()

    def _create_fill(
        self,
        session: Session,
        order: Order,
        request: BrokerOrderRequest,
        *,
        price: Decimal,
        quantity: Decimal,
        provenance: dict[str, Any],
        broker_order_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist one append-only paper fill (idempotent per order+seq)."""
        from sqlalchemy import func

        next_seq = (
            session.scalar(
                select(func.max(PaperFillRow.fill_seq)).where(PaperFillRow.order_id == order.id)
            )
            or 0
        ) + 1
        existing = session.scalar(
            select(PaperFillRow).where(
                PaperFillRow.order_id == order.id, PaperFillRow.fill_seq == next_seq
            )
        )
        if existing is not None:
            return {"broker_order_id": existing.order_id, "fill_seq": next_seq, "duplicate": True}
        broker_order_id = broker_order_id or f"PPR-{uuid4().hex[:16]}"
        row = PaperFillRow(
            id=new_id("pfl"),
            order_id=order.id,
            user_id=order.user_id,
            demo_account_id=order.demo_account_id,
            instrument=order.instrument,
            fill_seq=next_seq,
            side=request.side,
            price=float(price),
            quantity=float(quantity),
            costs={
                "commission": float(self.assumptions.commission(quantity)),
            },
            assumptions=self.assumptions.snapshot(),
            pricing_source={**provenance, "fill_status": PAPER_FILL_STATUS},
            applied=False,
            created_at=utcnow(),
        )
        session.add(row)
        session.flush()
        order.broker_order_id = broker_order_id
        meta = dict(order.metadata_json or {})
        meta["fill_status"] = PAPER_FILL_STATUS
        meta["execution"] = "paper_simulated"
        order.metadata_json = meta
        order.execution_source = "paper_simulated"
        session.flush()
        return {"broker_order_id": broker_order_id, "fill_seq": next_seq, "duplicate": False}

    def _try_resting_fill(self, session: Session, order: Order) -> BrokerOrderStatus:
        """Re-evaluate a resting limit order against the current observation."""
        try:
            reference, provenance = self._reference_price(session, order.instrument)
        except DemoBrokerError:
            return BrokerOrderStatus(
                broker_order_id=order.broker_order_id or "",
                state=BrokerOrderState.ACCEPTED,
                updated_at=utcnow(),
                raw={"execution": PAPER_FILL_STATUS, "simulated": True,
                     "note": "no fresh observation; limit keeps resting"},
            )
        buy = order.side == "buy"
        adverse = (
            self.assumptions.adverse_buy_price(reference)
            if buy
            else self.assumptions.adverse_sell_price(reference)
        )
        # Tick-grid consistency for the resting path (same as submit).
        resting_spec = None
        meta_peek = dict(order.metadata_json or {})
        if meta_peek.get("instrument_spec"):
            resting_spec = InstrumentSpec.model_validate(meta_peek["instrument_spec"])
        adverse, _snapped = _snap_to_tick(
            adverse, resting_spec, side="buy" if buy else "sell"
        )
        limit = _as_decimal(order.limit_price or 0)
        crosses = adverse <= limit if buy else adverse >= limit
        if not crosses:
            return BrokerOrderStatus(
                broker_order_id=order.broker_order_id or "",
                state=BrokerOrderState.ACCEPTED,
                updated_at=utcnow(),
                raw={"execution": PAPER_FILL_STATUS, "simulated": True},
            )
        request = BrokerOrderRequest(
            order_id=order.id,
            idempotency_key=order.idempotency_key,
            instrument=order.instrument,
            side=order.side,
            order_type="limit",
            quantity=float(order.quantity),
            limit_price=float(order.limit_price) if order.limit_price else None,
            created_at=order.created_at,
        )
        self._create_fill(session, order, request, price=adverse,
                          quantity=_as_decimal(order.quantity), provenance=provenance,
                          broker_order_id=order.broker_order_id)
        return self.order_status(session, order.broker_order_id or "", {})


# --------------------------------------------------------------------------- #
# Account reconciliation (paper): recompute from persisted fills
# --------------------------------------------------------------------------- #


def paper_fill_view(row: PaperFillRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "order_id": row.order_id,
        "fill_seq": row.fill_seq,
        "side": row.side,
        "price": float(row.price),
        "quantity": float(row.quantity),
        "costs": row.costs or {},
        "assumptions": row.assumptions or {},
        "pricing_source": row.pricing_source or {},
        "fill_status": PAPER_FILL_STATUS,
        "simulated": True,
        "created_at": row.created_at.isoformat(),
    }
