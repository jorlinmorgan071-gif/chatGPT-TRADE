"""Persistent autonomous demo missions - now wired to Zhimski's real engine.

Mission 03 honesty model:
- strategy decisions come ONLY from Zhimski's integrated ``evaluate_strategy``
  (deterministic, catalog-versioned). The old empty ``STRATEGY_ENGINES``
  seam is gone: the engine is real and importable in-process. A mission
  references a catalog kind; unknown kinds are rejected at CREATION (422).
- every tick records its full input snapshot (provider, data timestamps,
  completeness, freshness), the strategy version, the analysis result, the
  risk decision and the reason for any pause/skip - append-only, never
  mutated;
- ticks are IDEMPOTENT, keyed to the last CLOSED candle's open timestamp:
  a retry of the same tick returns the recorded outcome and never
  duplicates observations, decisions, orders or journal events;
- engine/import/evaluation failures pause the mission with the precise
  error - never a fake WAIT or an invented empty result;
- WAIT creates no order; BUY/SELL pass the server-side RiskGuardian and
  route to the internal PAPER venue (SIMULATED) only when permitted;
- skipped outcomes (risk refusal, sizing rejection, missing levels, venue
  gap) are honest TICK RESULTS, not failures: the mission keeps its
  cadence (Mission 04 hardening - it must never silently stall while
  still "running"); only state-changing problems (provider failure, data
  validation, engine error, missing account) pause the mission;
- missions advance ONLY when driven (tick tool or the mission worker's
  scheduled job); no background scheduler exists inside this module.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import DemoMissionEventRow, DemoMissionRow
from ..errors import InvalidInputError
from .instruments import InstrumentSpec
from .strategy.catalog import CATALOG, get_definition

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..events.bus import EventBus
    from ..market_data.service import MarketDataService

#: Mission lifecycle states.
MISSION_STATES = frozenset(
    {"paused", "running", "completed", "failed", "halted"}
)
#: Terminal states (no transitions out except informational events).
TERMINAL_MISSION_STATES = frozenset({"completed", "failed", "halted"})
#: Valid transitions between states.
MISSION_TRANSITIONS: dict[str, frozenset[str]] = {
    "paused": frozenset({"running", "completed", "failed", "halted"}),
    "running": frozenset({"paused", "completed", "failed", "halted"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "halted": frozenset(),
}


class MissionConfig(BaseModel):
    """Validated mission configuration (persisted as the mission's config JSON)."""

    model_config = ConfigDict(extra="forbid")

    instrument: str = Field(min_length=1, max_length=32)
    timeframe: str = Field(pattern=r"^(1m|5m|15m|30m|1h|4h|1d|1w)$")
    candles_limit: int = Field(default=120, ge=20, le=1000)
    strategy_params: dict[str, float | int] | None = None
    #: Fraction of equity risked per trade (0 < risk_pct <= 1).
    risk_pct: float = Field(gt=0, le=1)
    #: Zhimski's instrument contract: required for volume sizing and
    #: account-currency P&L conversion; never guessed.
    instrument_spec: InstrumentSpec
    #: Runner cadence override in seconds; None = data-driven (one tick per
    #: candle close of the mission's timeframe + slack).
    cadence_seconds: int | None = Field(default=None, ge=30, le=86_400)
    #: Allowed trading hours (UTC); None = always allowed (crypto 24/7).
    session_hours: list[int] | None = Field(default=None, max_length=24)
    #: ISO timestamp at which the mission completes (runner stop time).
    stop_at: str | None = Field(default=None, max_length=32)
    #: Maximum runtime in seconds before the mission completes.
    max_runtime_seconds: int | None = Field(default=None, ge=60, le=2_592_000)


class MissionError(Exception):
    """Mission state-machine violation (mapped by the tool layer)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


# --------------------------------------------------------------------------- #
# Persistence helpers
# --------------------------------------------------------------------------- #


def create_mission(
    session: Session,
    *,
    user_id: str,
    demo_account_id: str,
    name: str,
    strategy_name: str,
    strategy_version: str,
    config: dict[str, Any],
) -> DemoMissionRow:
    """Create a mission in state 'paused' (never auto-started).

    The strategy kind must exist in Zhimski's catalog and the config must
    validate - unknown kinds/invalid configs are refused at creation with
    the precise reason instead of creating a mission that can never run."""
    definition = get_definition(strategy_name)  # raises 422 for unknown kind
    try:
        config_model = MissionConfig.model_validate(config)
    except Exception as exc:  # noqa: BLE001 - mapped to a typed platform error
        raise InvalidInputError(
            f"invalid mission config: {exc}",
            details={"fields": list(MissionConfig.model_fields)},
        ) from exc
    row = DemoMissionRow(
        id=new_id("dmi"),
        user_id=user_id,
        demo_account_id=demo_account_id,
        name=name[:128],
        strategy_name=strategy_name[:128],
        strategy_version=strategy_version[:32] or definition.version,
        config=config_model.model_dump(mode="json"),
        state="paused",
        state_reason="created paused; advance via demo.mission.tick or the worker",
        started_at=None,
        ended_at=None,
        last_tick_at=None,
    )
    session.add(row)
    session.flush()
    _append_event(
        session, mission=row, user_id=user_id, kind="state_change",
        payload={"from": None, "to": "paused", "reason": "created"},
    )
    return row


def get_mission(session: Session, user_id: str, mission_id: str) -> DemoMissionRow | None:
    row = session.get(DemoMissionRow, mission_id)
    if row is None or row.user_id != user_id:
        return None
    return row


def list_missions(session: Session, user_id: str, *, limit: int = 100) -> list[DemoMissionRow]:
    return list(
        session.scalars(
            select(DemoMissionRow)
            .where(DemoMissionRow.user_id == user_id)
            .order_by(DemoMissionRow.created_at.desc())
            .limit(max(1, limit))
        )
    )


def transition(
    session: Session,
    mission: DemoMissionRow,
    to_state: str,
    *,
    reason: str = "",
) -> DemoMissionRow:
    """Validated state transition + journal entry."""
    if to_state not in MISSION_STATES:
        raise MissionError(f"unknown mission state {to_state!r}")
    if to_state == mission.state:
        raise MissionError(f"mission is already {to_state!r}")
    allowed = MISSION_TRANSITIONS.get(mission.state, frozenset())
    if to_state not in allowed:
        raise MissionError(
            f"invalid transition {mission.state!r} -> {to_state!r}"
        )
    previous_state = mission.state
    mission.state = to_state
    mission.state_reason = reason[:255]
    if to_state == "running" and mission.started_at is None:
        mission.started_at = utcnow()
    if to_state in TERMINAL_MISSION_STATES:
        mission.ended_at = utcnow()
    _append_event(
        session, mission=mission, user_id=mission.user_id, kind="state_change",
        payload={"from": previous_state, "to": to_state, "reason": reason},
    )
    return mission


def append_checkpoint(
    session: Session, mission: DemoMissionRow, note: str,
    payload: dict[str, Any] | None = None,
) -> None:
    _append_event(
        session, mission=mission, user_id=mission.user_id, kind="checkpoint",
        payload={"note": note, **(payload or {})},
    )
    mission.last_tick_at = utcnow()


def mission_events(
    session: Session, mission_id: str, *, limit: int = 100
) -> list[DemoMissionEventRow]:
    return list(
        session.scalars(
            select(DemoMissionEventRow)
            .where(DemoMissionEventRow.mission_id == mission_id)
            .order_by(DemoMissionEventRow.occurred_at.desc())
            .limit(max(1, limit))
        )
    )


def _append_event(
    session: Session, *, mission: DemoMissionRow, user_id: str,
    kind: str, payload: dict[str, Any],
) -> None:
    session.add(
        DemoMissionEventRow(
            id=new_id("dme"),
            mission_id=mission.id,
            user_id=user_id,
            kind=kind,
            payload=payload,
            occurred_at=utcnow(),
        )
    )
    session.flush()


def mission_view(
    row: DemoMissionRow,
    *,
    broker_detail: str,
) -> dict[str, Any]:
    definition = CATALOG.get(row.strategy_name)
    return {
        "id": row.id,
        "name": row.name,
        "demo_account_id": row.demo_account_id,
        "strategy": {
            "name": row.strategy_name,
            "version": row.strategy_version,
            "catalog_version": definition.version if definition else None,
            "engine_available": definition is not None,
        },
        "config": row.config or {},
        "state": row.state,
        "state_reason": row.state_reason,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "ended_at": row.ended_at.isoformat() if row.ended_at else None,
        "last_tick_at": row.last_tick_at.isoformat() if row.last_tick_at else None,
        "execution_gate": {
            "broker": broker_detail,
            "scheduler": (
                "manual ticks or the mission worker's scheduled jobs; "
                "no in-process background scheduler exists"
            ),
        },
        "created_at": row.created_at.isoformat(),
    }


def reconciliation_needed(mission: DemoMissionRow, *, broker_operational: bool) -> bool:
    """After downtime a resuming mission must reconcile venue state first."""
    return bool(broker_operational and mission.last_tick_at is not None)


# --------------------------------------------------------------------------- #
# The advance pipeline (one mission tick, end to end and idempotent)
# --------------------------------------------------------------------------- #


def _candles_for_engine(candles: list[Any]) -> list[Any]:
    """Convert Eurelia market-data candles to Zhimski's ta.ohlcv.Candle."""
    from .ta.ohlcv import Candle

    converted = []
    for candle in candles:
        converted.append(
            Candle(
                opened_at=candle.opened_at,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
                complete=candle.complete,
            )
        )
    return converted


def advance_mission(
    session: Session,
    mission: DemoMissionRow,
    *,
    settings: Any,
    market: MarketDataService,
    bus: EventBus,
    trace_id: str,
    user_id: str,
) -> dict[str, Any]:
    """One honest mission tick:
    fresh provider candles -> Zhimski evaluation -> sizing -> RiskGuardian ->
    (only if permitted) paper order -> fill reconciliation -> journal.

    Idempotent per last-closed-candle: retries return the recorded outcome
    and never duplicate observations, decisions, orders or journal events.
    Failures pause the mission with the precise error - never a fake WAIT.
    """
    from ..tools.types import ToolStatus
    from . import orders as orders_service
    from .paper import PaperBroker
    from .risk.sizing import position_size
    from .risk_guardian import RiskGuardian
    from .strategy.engine import evaluate_strategy
    from .ta.ohlcv import validate_candles

    config = MissionConfig.model_validate(mission.config or {})
    instrument = config.instrument

    # Only RUNNING missions execute ticks: a paused/cancelled mission's tick
    # is a no-op with the precise reason recorded (never side effects).
    if mission.state != "running":
        _append_event(
            session, mission=mission, user_id=user_id, kind="runner",
            payload={
                "note": f"tick skipped: mission is {mission.state!r}",
            },
        )
        return {"mission_id": mission.id, "state": mission.state,
                "skipped_reason": f"mission is {mission.state}"}

    # Allowed market-session gate (UTC hours; None = always).
    if config.session_hours is not None and utcnow().hour not in config.session_hours:
        note = (
            f"tick skipped: hour {utcnow().hour} outside allowed session hours "
            f"{config.session_hours}"
        )
        _append_event(
            session, mission=mission, user_id=user_id, kind="runner",
            payload={"note": note},
        )
        return {"mission_id": mission.id, "state": mission.state,
                "skipped_reason": note}

    # ---- 1. Fresh real market data ------------------------------------- #
    market_status = market.tool_status()
    if market_status is not ToolStatus.OPERATIONAL:
        reason = (
            f"market data is {market_status.value}: {market.status_detail()}"
        )
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": None}

    try:
        series = market.fetch_candles(
            instrument, _timeframe(config.timeframe), config.candles_limit
        )
    except Exception as exc:  # noqa: BLE001 - pause with the precise error
        reason = f"market data fetch failed: {exc}"
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": None}

    # Persist the observations this tick fetched (idempotent inserts,
    # bounded retention) - the same discipline as the market.candles tool:
    # fetched provider data lands in market_observations exactly once.
    from ..market_data.persistence import persist_candles

    persist_candles(session, series)
    market.enforce_retention(session)

    engine_candles = _candles_for_engine(series.candles)
    try:
        validated = validate_candles(engine_candles, minimum=2)
    except InvalidInputError as exc:
        reason = f"provider candles failed strategy validation: {exc}"
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": None}

    closed = validated.candles if validated.last_complete else validated.candles[:-1]
    if not closed:
        reason = "no closed candles in the provider window"
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": None}
    # Clock drift guard: a candle OPENING in the future is bad provider
    # data (providers have no future data); the mission pauses with the
    # precise skew instead of risk-assessing on it.
    from ..market_data.contracts import MAX_FUTURE_SKEW_SECONDS

    future_skew = (closed[-1].opened_at - utcnow()).total_seconds()
    if future_skew > MAX_FUTURE_SKEW_SECONDS:
        reason = (
            f"provider clock drift: last closed candle opens "
            f"{future_skew:.0f}s in the future (tolerance "
            f"{MAX_FUTURE_SKEW_SECONDS:g}s)"
        )
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": None}
    tick_id = closed[-1].opened_at.isoformat()

    # ---- 2. Tick idempotency ------------------------------------------- #
    previous = _find_tick(session, mission.id, tick_id)
    if previous is not None:
        return {
            "mission_id": mission.id,
            "tick_id": tick_id,
            "duplicate": True,
            "recorded_outcome": (previous.payload or {}).get("outcome"),
        }

    input_snapshot = {
        "tick_id": tick_id,
        "provider": series.provider,
        "instrument": instrument,
        "timeframe": config.timeframe,
        "candles_fetched": len(series.candles),
        "closed_candles": len(closed),
        "first_opened_at": closed[0].opened_at.isoformat(),
        "last_closed_opened_at": tick_id,
        "incomplete_last_excluded": not validated.last_complete,
        "latest_candle_age_seconds": round(
            (utcnow() - closed[-1].opened_at).total_seconds(), 1
        ),
        "catalog_version": get_definition(mission.strategy_name).version,
        "source": "provider observations via the Eurelia market service",
    }
    # Partial-data honesty (Mission 05): count intervals MISSING inside the
    # observed window (gaps are real for FX weekends and provider outages;
    # they are RECORDED, never backfilled silently by the tick itself).
    if len(closed) >= 2:
        from ..market_data.contracts import Timeframe as _TF

        window_seconds = (
            closed[-1].opened_at - closed[0].opened_at
        ).total_seconds()
        expected = int(window_seconds // _TF(config.timeframe).seconds) + 1
        input_snapshot["window_gaps"] = max(0, expected - len(closed))

    # ---- 3. Strategy evaluation (real engine, real data) --------------- #
    try:
        decision = evaluate_strategy(
            mission.strategy_name, validated, config.strategy_params
        )
    except Exception as exc:  # noqa: BLE001 - pause with the precise error
        reason = f"strategy engine failed: {exc}"
        _append_event(session, mission=mission, user_id=user_id, kind="error",
                      payload={"tick_id": tick_id, "reason": reason})
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": tick_id}

    _append_event(
        session, mission=mission, user_id=user_id, kind="observation",
        payload=input_snapshot,
    )
    _append_event(
        session, mission=mission, user_id=user_id, kind="decision",
        payload={
            "tick_id": tick_id,
            "engine": "zhimski.evaluate_strategy",
            "strategy_kind": mission.strategy_name,
            "strategy_version": decision.strategy_version,
            "deterministic": decision.deterministic,
            "decision": decision.model_dump(mode="json"),
        },
    )

    # ---- 4. WAIT: honest no-op ----------------------------------------- #
    if decision.action == "WAIT":
        outcome: dict[str, Any] = {
            "action": "WAIT",
            "order_id": None,
            "note": "strategy signalled WAIT: no order created",
        }
        _record_tick(session, mission, tick_id, outcome)
        _schedule_continuation(session, mission, tick_id)
        return {"mission_id": mission.id, "tick_id": tick_id,
                "duplicate": False, **outcome}

    # ---- 5. Sizing + RiskGuardian before any submission ------------------ #
    from ..db.models import DemoAccount

    account = session.get(DemoAccount, mission.demo_account_id)
    if account is None:
        reason = f"mission account {mission.demo_account_id} not found"
        _pause_with_reason(session, mission, reason)
        return {"mission_id": mission.id, "state": mission.state,
                "paused_reason": reason, "tick_id": tick_id}

    spec = InstrumentSpec.model_validate(config.instrument_spec)
    if decision.entry is None or decision.stop is None:
        # An actionable signal without levels cannot be sized safely.
        outcome = {
            "action": decision.action,
            "order_id": None,
            "skipped_reason": (
                "decision carried no entry/stop levels; sizing impossible"
            ),
        }
        _record_tick(session, mission, tick_id, outcome)
        # A skipped outcome is not a halt: the mission keeps its cadence.
        _schedule_continuation(session, mission, tick_id)
        return {"mission_id": mission.id, "tick_id": tick_id,
                "duplicate": False, **outcome}
    stop_distance = abs(Decimal(str(decision.entry)) - Decimal(str(decision.stop)))
    try:
        sizing = position_size(
            spec,
            Decimal(str(account.current_balance)),
            Decimal(str(config.risk_pct)),
            stop_distance,
            reference_price=Decimal(str(decision.entry)),
        )
    except InvalidInputError as exc:
        outcome = {
            "action": decision.action, "order_id": None,
            "skipped_reason": f"position sizing rejected: {exc}",
        }
        _record_tick(session, mission, tick_id, outcome)
        # A skipped outcome is not a halt: the mission keeps its cadence.
        _schedule_continuation(session, mission, tick_id)
        return {"mission_id": mission.id, "tick_id": tick_id,
                "duplicate": False, **outcome}

    reference_price, reference_age, reference_provider = _latest_reference(
        session, instrument
    )
    guardian = RiskGuardian()
    # Freshness threshold scaled to the mission's timeframe: the last
    # CLOSED candle is the honest reference for a market order between
    # closes (a 1h candle stays usable for up to its full interval).
    from ..market_data.contracts import Timeframe as _TF

    timeframe_window = _TF(config.timeframe).seconds + 120.0
    risk_decision = guardian.check_order(
        session,
        user_id=user_id,
        account=account,
        instrument=instrument,
        order_type="market",
        quantity=float(sizing.volume),
        reference_price=reference_price,
        reference_price_age_seconds=reference_age,
        market_data_operational=True,
        max_reference_age_seconds=timeframe_window,
        stop_distance=float(stop_distance),
        reference_provider=reference_provider,
    )
    _append_event(
        session, mission=mission, user_id=user_id, kind="risk_check",
        payload={
            "tick_id": tick_id,
            "requested_volume": float(sizing.volume),
            "risk_pct": config.risk_pct,
            "allowed": risk_decision.allowed,
            "limit": risk_decision.limit,
            "reason": risk_decision.reason,
            "observed": risk_decision.observed,
        },
    )
    if not risk_decision.allowed:
        from ..events.contracts import EventName

        bus.publish_new(
            EventName.RISK_LIMIT_REACHED,
            producer="mission-runner",
            correlation_id=trace_id,
            causation_id=mission.id,
            actor_user_id=user_id,
            payload={
                "limit": risk_decision.limit,
                "reason": risk_decision.reason,
                "observed": risk_decision.observed,
                "instrument": instrument,
                "mission_id": mission.id,
                "tick_id": tick_id,
            },
        )
        outcome = {
            "action": decision.action,
            "order_id": None,
            "skipped_reason": (
                f"risk limit {risk_decision.limit}: {risk_decision.reason}"
            ),
        }
        _record_tick(session, mission, tick_id, outcome)
        # A refused order is an honest outcome, not a mission failure:
        # the mission keeps its cadence (the next tick is scheduled).
        _schedule_continuation(session, mission, tick_id)
        return {"mission_id": mission.id, "tick_id": tick_id,
                "duplicate": False, **outcome}

    # ---- 6. Submission to the internal PAPER venue ---------------------- #
    from .broker import resolve_broker

    resolution = resolve_broker(settings)
    if not isinstance(resolution.driver, PaperBroker):
        outcome = {
            "action": decision.action,
            "order_id": None,
            "skipped_reason": (
                f"execution unavailable: {resolution.detail}"
            ),
        }
        _record_tick(session, mission, tick_id, outcome)
        # Same honesty: the mission keeps ticking (each tick re-reports
        # the venue gap) instead of silently stalling.
        _schedule_continuation(session, mission, tick_id)
        return {"mission_id": mission.id, "tick_id": tick_id,
                "duplicate": False, **outcome}

    idempotency_key = f"mtn:{mission.id}:{tick_id}"
    existing = orders_service.find_by_idempotency_key(session, user_id, idempotency_key)
    if existing is not None:
        outcome = {
            "action": decision.action,
            "order_id": existing.id,
            "note": "order already recorded for this tick (idempotent)",
        }
        _record_tick(session, mission, tick_id, outcome)
        return {"mission_id": mission.id, "tick_id": tick_id,
                "duplicate": False, **outcome}

    side = "buy" if decision.action == "BUY" else "sell"
    order = orders_service.create_requested_order(
        session,
        account_id=account.id,
        user_id=user_id,
        instrument=instrument,
        side=side,
        order_type="market",
        quantity=float(sizing.volume),
        limit_price=None,
        idempotency_key=idempotency_key,
    )
    meta = dict(order.metadata_json or {})
    meta["instrument_spec"] = config.instrument_spec.model_dump(mode="json")
    meta["mission_id"] = mission.id
    meta["tick_id"] = tick_id
    order.metadata_json = meta
    submission = resolution.driver.submit_order(
        session,
        _request_for(order, idempotency_key, config),
        resolution.credentials,
    )
    orders_service.apply_submission(order, submission)
    resolution.driver.apply_fills_to_positions(session, order)
    # Journal the execution record: fills, costs and the resulting position
    # state (append-only; corrections would be new records, never mutations).
    from sqlalchemy import select as _select

    from ..db.models import PaperFillRow
    from ..db.models import Position as _Position
    from .performance import _spec_for  # noqa: F401 - documented import for parity

    fills = list(
        session.scalars(
            _select(PaperFillRow).where(PaperFillRow.order_id == order.id)
        )
    )
    position = session.scalar(
        _select(_Position).where(
            _Position.demo_account_id == order.demo_account_id,
            _Position.instrument == order.instrument,
            _Position.status == "open",
        )
    )
    _append_event(
        session, mission=mission, user_id=user_id, kind="execution",
        payload={
            "tick_id": tick_id,
            "order_id": order.id,
            "execution": "paper_simulated",
            "fill_status": "paper_simulated_fill",
            "fills": [
                {
                    "seq": fill.fill_seq,
                    "price": float(fill.price),
                    "quantity": float(fill.quantity),
                    "costs": fill.costs or {},
                    "assumptions": (fill.assumptions or {}).get(
                        "fill_model_version"
                    ),
                    "pricing_source": (fill.pricing_source or {}).get("kind"),
                }
                for fill in fills
            ],
            "position_after": {
                "side": position.side if position else None,
                "quantity": float(position.quantity) if position else 0.0,
                "avg_price": (
                    float(position.avg_price) if position and position.avg_price
                    else None
                ),
                "realized_pnl": (
                    float(position.realized_pnl)
                    if position and position.realized_pnl is not None else None
                ),
            },
        },
    )
    from ..events.contracts import EventName

    bus.publish_new(
        EventName.DEMO_ORDER_SUBMITTED,
        producer="mission-runner",
        correlation_id=trace_id,
        causation_id=mission.id,
        actor_user_id=user_id,
        payload={
            "order_id": order.id,
            "broker_order_id": order.broker_order_id,
            "instrument": instrument,
            "side": side,
            "quantity": float(order.quantity),
            "order_type": "market",
            "state": order.status,
            "execution": "paper_simulated",
            "mission_id": mission.id,
            "tick_id": tick_id,
        },
    )
    _append_event(
        session, mission=mission, user_id=user_id, kind="order_submitted",
        payload={
            "tick_id": tick_id,
            "order_id": order.id,
            "side": side,
            "quantity": float(order.quantity),
            "state": order.status,
            "execution": "paper_simulated",
            "fill_status": "paper_simulated_fill",
        },
    )
    outcome = {
        "action": decision.action,
        "order_id": order.id,
        "order_state": order.status,
        "simulated": True,
    }
    _record_tick(session, mission, tick_id, outcome)
    _schedule_continuation(session, mission, tick_id)
    return {"mission_id": mission.id, "tick_id": tick_id,
            "duplicate": False, **outcome}


def _request_for(order: Any, idempotency_key: str, config: MissionConfig) -> Any:
    from .broker import BrokerOrderRequest

    return BrokerOrderRequest(
        order_id=order.id,
        idempotency_key=idempotency_key,
        instrument=order.instrument,
        side=order.side,
        order_type=order.order_type,
        quantity=float(order.quantity),
        limit_price=order.limit_price,
        created_at=order.created_at,
        instrument_spec=config.instrument_spec.model_dump(mode="json"),
    )


def _timeframe(value: str) -> Any:
    from ..market_data.contracts import Timeframe

    return Timeframe(value)


def _latest_reference(
    session: Session, instrument: str
) -> tuple[float | None, float | None, str | None]:
    """(price, age_seconds, provider) of the latest usable reference; the
    provider is passed to the guardian so non-executable reference-rate
    providers are refused as execution pricing."""
    from ..market_data.persistence import latest_reference_price

    reference = latest_reference_price(session, instrument)
    if reference is None:
        return None, None, None
    from ..common import utcnow as _now

    return reference[0], (_now() - reference[1]).total_seconds(), reference.provider


def _find_tick(session: Session, mission_id: str, tick_id: str) -> DemoMissionEventRow | None:
    """The journal record of a previous tick with this tick_id, if any."""
    rows = list(
        session.scalars(
            select(DemoMissionEventRow)
            .where(
                DemoMissionEventRow.mission_id == mission_id,
                DemoMissionEventRow.kind == "tick",
            )
            .order_by(DemoMissionEventRow.occurred_at.desc())
            .limit(200)
        )
    )
    for row in rows:
        if (row.payload or {}).get("tick_id") == tick_id:
            return row
    return None


def _record_tick(
    session: Session, mission: DemoMissionRow, tick_id: str, outcome: dict[str, Any]
) -> None:
    _append_event(
        session, mission=mission, user_id=mission.user_id, kind="tick",
        payload={"tick_id": tick_id, "outcome": outcome},
    )
    mission.last_tick_at = utcnow()


def _schedule_continuation(session: Session, mission: DemoMissionRow, tick_id: str) -> None:
    """After a completed tick, schedule the next one on the worker queue
    (skipped automatically when the mission stopped or the guardian halted)."""
    from . import runner as _runner

    _runner.schedule_next_tick(session, mission, last_tick_id=tick_id)


def _pause_with_reason(
    session: Session, mission: DemoMissionRow, reason: str
) -> None:
    """Pause a mission with a precise reason (never silently, never faked)."""
    if mission.state == "running":
        transition(session, mission, "paused", reason=reason)
    else:
        mission.state_reason = reason[:255]
        _append_event(
            session, mission=mission, user_id=mission.user_id, kind="error",
            payload={"reason": reason},
        )
