"""Recording of forward decisions: pre-registration before future data exists.

A record is created from a strategy Decision computed over a candle window
whose last candle closed at ``decided_at``. Everything needed to evaluate the
scenario later is frozen into the row: entry/reference, invalidation (stop),
target, horizon (bars + end time) and the evaluation rules. Immutability is
structural: the record module exposes no update path, and the model has no
mutable status column.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ...common import new_id, utcnow
from ...errors import InvalidInputError
from ..strategy.models import Decision
from ..ta.ohlcv import CandleSeries, validate_candles

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ...db.models import ForwardDecisionRow

#: Allowed actions on a forward record (strategy decision vocabulary).
_ACTIONS = ("BUY", "SELL", "WAIT")

#: Default evaluation rules, frozen into every record and echoed in exports.
DEFAULT_EVALUATION_RULES: dict[str, Any] = {
    "terminal_events": ["invalidation", "target"],
    "first_touch": True,
    "stop_before_target_in_same_bar": True,   # pessimistic, matches backtests
    "excursion_window": "until_terminal_event_or_horizon",
    "touch_semantics": "bar_extremes",        # low/high, not closes
}

_MIN_HORIZON_BARS = 1
_MAX_HORIZON_BARS = 500


def record_forward_decision(
    session: Session,
    *,
    user_id: str,
    decision: Decision,
    series: CandleSeries,
    instrument: str,
    timeframe: str,
    timeframe_seconds: int,
    horizon_bars: int,
    data_source: str,
    decided_at: datetime | None = None,
    evaluation_rules: dict[str, Any] | None = None,
) -> ForwardDecisionRow:
    """Persist one immutable forward decision.

    ``decided_at`` defaults to the close time of the last CLOSED candle
    (last open + timeframe seconds); supplying it explicitly is for tests
    with synthetic clocks. The horizon end is ``decided_at + horizon_bars *
    timeframe_seconds``. A record whose decision time is not at/before now
    is rejected - a forward record must never reference future data.
    """
    from ...db.models import ForwardDecisionRow

    if decision.action not in _ACTIONS:
        raise InvalidInputError(
            f"decision action must be one of {_ACTIONS}, got {decision.action!r}"
        )
    if not _MIN_HORIZON_BARS <= horizon_bars <= _MAX_HORIZON_BARS:
        raise InvalidInputError(
            f"horizon_bars must be within [{_MIN_HORIZON_BARS}, "
            f"{_MAX_HORIZON_BARS}], got {horizon_bars}"
        )
    if timeframe_seconds <= 0:
        raise InvalidInputError("timeframe_seconds must be positive")
    if not data_source or len(data_source) > 255:
        raise InvalidInputError("data_source must be a non-empty string (<= 255)")

    closed = series.candles if series.last_complete else series.candles[:-1]
    if not closed:
        raise InvalidInputError("decision must be computed over at least one closed candle")
    if decided_at is None:
        last_open = closed[-1].opened_at
        decided_at = last_open + timedelta(seconds=timeframe_seconds)
    decided_at = decided_at.replace(tzinfo=None)
    if decided_at > utcnow():
        raise InvalidInputError(
            "decision time lies in the future: a forward record must be "
            "pre-registered before future candles are known",
            details={"decided_at": decided_at.isoformat(), "now": utcnow().isoformat()},
        )

    snapshot = {
        "closed_candles": len(closed),
        "first_opened_at": closed[0].opened_at.isoformat(),
        "last_opened_at": closed[-1].opened_at.isoformat(),
        "last_close": closed[-1].close,
        "incomplete_last_excluded": not series.last_complete,
        "volume_valid": series.volume_valid,
        "regime": decision.regime_assessment,
        "window": decision.window.model_dump(),
        "parameters": decision.parameters,
    }

    row = ForwardDecisionRow(
        id=new_id("fwd"),
        user_id=user_id,
        instrument=instrument[:32],
        timeframe=timeframe[:16],
        strategy_kind=decision.strategy_kind[:64],
        strategy_version=decision.strategy_version[:32],
        action=decision.action,
        decided_at=decided_at,
        market_snapshot=snapshot,
        data_source=data_source[:255],
        entry_price=(
            float(decision.entry) if decision.entry is not None else None
        ) if decision.action in ("BUY", "SELL") else None,
        stop_price=(
            float(decision.stop) if decision.stop is not None else None
        ) if decision.action in ("BUY", "SELL") else None,
        target_price=(
            float(decision.target) if decision.target is not None else None
        ) if decision.action in ("BUY", "SELL") else None,
        horizon_bars=horizon_bars,
        horizon_end_at=decided_at + timedelta(seconds=horizon_bars * timeframe_seconds),
        evaluation_rules=evaluation_rules or dict(DEFAULT_EVALUATION_RULES),
        evidence=decision.evidence.model_dump(),
    )
    session.add(row)
    session.flush()
    return row


def get_forward_decision(
    session: Session, *, user_id: str, decision_id: str
) -> ForwardDecisionRow:
    """Load one decision owned by ``user_id`` (isolation: 404-style miss)."""
    from ...db.models import ForwardDecisionRow

    row = session.get(ForwardDecisionRow, decision_id)
    if row is None or row.user_id != user_id:
        raise InvalidInputError(f"forward decision not found: {decision_id}")
    return row


def list_forward_decisions(
    session: Session,
    *,
    user_id: str,
    instrument: str | None = None,
    timeframe: str | None = None,
    strategy_kind: str | None = None,
    limit: int = 100,
) -> list[ForwardDecisionRow]:
    """Newest-first listing of the caller's forward decisions."""
    from sqlalchemy import select

    from ...db.models import ForwardDecisionRow

    stmt = (
        select(ForwardDecisionRow)
        .where(ForwardDecisionRow.user_id == user_id)
        .order_by(ForwardDecisionRow.decided_at.desc())
        .limit(max(1, min(limit, 500)))
    )
    if instrument:
        stmt = stmt.where(ForwardDecisionRow.instrument == instrument[:32])
    if timeframe:
        stmt = stmt.where(ForwardDecisionRow.timeframe == timeframe[:16])
    if strategy_kind:
        stmt = stmt.where(ForwardDecisionRow.strategy_kind == strategy_kind[:64])
    return list(session.scalars(stmt))


def decision_view(row: ForwardDecisionRow, *, evaluated: bool) -> dict[str, Any]:
    """Exportable view of an immutable decision record."""
    return {
        "id": row.id,
        "instrument": row.instrument,
        "timeframe": row.timeframe,
        "strategy": {"kind": row.strategy_kind, "version": row.strategy_version},
        "action": row.action,
        "decided_at": row.decided_at.isoformat(),
        "horizon": {"bars": row.horizon_bars, "end_at": row.horizon_end_at.isoformat()},
        "levels": {
            "entry": None if row.entry_price is None else float(row.entry_price),
            "stop": None if row.stop_price is None else float(row.stop_price),
            "target": None if row.target_price is None else float(row.target_price),
        },
        "market_snapshot": row.market_snapshot or {},
        "data_source": row.data_source,
        "evaluation_rules": row.evaluation_rules or DEFAULT_EVALUATION_RULES,
        "evidence": row.evidence or {},
        "evaluated": evaluated,
        "created_at": row.created_at.isoformat(),
    }


def validate_series_for_recording(candles: list[Any]) -> CandleSeries:
    """Validate caller-supplied candles before a decision is recorded."""
    return validate_candles(candles, minimum=2)
