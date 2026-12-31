"""Evaluation of pre-registered forward decisions against later observations.

Look-ahead prevention is structural:
- evaluation requires the full horizon to have elapsed (``horizon_end_at <= now``);
- only observations with ``decided_at < observed_at <= horizon_end_at`` are used;
- the decision row is never modified;
- the evaluation row is written once (unique constraint) - repeated ticks no-op.

Outcome semantics (frozen in ``evaluation_rules`` on each record):
- BUY/SELL scenarios walk post-decision closed candles bar by bar. Within a
  bar the invalidation (stop) is checked BEFORE the target - pessimistic,
  identical to the backtest engine. First terminal event wins; if no
  terminal event occurs inside the horizon the outcome is ``neither``.
- A scenario without a recorded invalidation level is ``unevaluable``;
  without a target, ``target_hit`` is simply impossible for it.
- WAIT is an abstention baseline: no outcome score, no phantom trade - the
  evaluation records the hypothetical long/short excursion baselines for
  context only, and stats keep WAIT separate from BUY/SELL counts.
- Excursions (MFE/MAE) are measured until the terminal event (or the horizon
  end when no terminal event occurs), in price units and percent of entry.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ...common import new_id, utcnow
from ...errors import InvalidInputError
from ..ta.ohlcv import Candle

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ...db.models import ForwardDecisionRow, ForwardEvaluationRow

#: Types
ObservationLoader = Callable[..., list[Candle]]


def default_observation_loader(
    session: Session, *, instrument: str, timeframe: str,
    after: datetime, until: datetime,
) -> list[Candle]:
    """Load CLOSED candle observations from the platform's market-data store.

    Uses Eurelia's persisted-observation API (normalized inputs - Zhimski
    never queries providers). Ascending, strictly after ``after``, at or
    before ``until``, incomplete candles excluded.
    """
    from ...market_data.persistence import list_observations

    rows = list_observations(
        session, instrument=instrument, timeframe=timeframe, kind="candle", limit=1000
    )
    candles: list[Candle] = []
    for row in rows:
        payload = row.payload or {}
        if payload.get("kind") != "candle":
            continue
        if not (after < row.observed_at <= until):
            continue
        if not payload.get("complete", True):
            continue
        candles.append(Candle(
            opened_at=row.observed_at,
            open=float(payload["open"]),
            high=float(payload["high"]),
            low=float(payload["low"]),
            close=float(payload["close"]),
            volume=float(payload.get("volume") or 0.0),
            complete=True,
        ))
    candles.sort(key=lambda c: c.opened_at)
    return candles


@dataclass(frozen=True)
class _Scenario:
    outcome: str
    terminal_price: float | None
    mfe_price: float | None
    mae_price: float | None
    elapsed_bars: int | None
    elapsed_seconds: float | None
    first_at: datetime | None
    last_at: datetime | None
    detail: dict[str, Any]


def _walk_long(entry: float, stop: float | None, target: float | None,
               candles: list[Candle]) -> _Scenario:
    """Long scenario walk: stop before target within a bar (pessimistic)."""
    peak = entry
    trough = entry
    for index, candle in enumerate(candles, start=1):
        peak = max(peak, candle.high)
        trough = min(trough, candle.low)
        if stop is not None and candle.low <= stop:
            return _Scenario(
                outcome="invalidated", terminal_price=stop,
                mfe_price=peak - entry, mae_price=entry - trough,
                elapsed_bars=index,
                elapsed_seconds=(candle.opened_at - candles[0].opened_at).total_seconds(),
                first_at=candles[0].opened_at, last_at=candle.opened_at,
                detail={"terminal_event": "invalidation", "terminal_bar": index},
            )
        if target is not None and candle.high >= target:
            return _Scenario(
                outcome="target_hit", terminal_price=target,
                mfe_price=peak - entry, mae_price=entry - trough,
                elapsed_bars=index,
                elapsed_seconds=(candle.opened_at - candles[0].opened_at).total_seconds(),
                first_at=candles[0].opened_at, last_at=candle.opened_at,
                detail={"terminal_event": "target", "terminal_bar": index},
            )
    last = candles[-1]
    return _Scenario(
        outcome="neither", terminal_price=last.close,
        mfe_price=peak - entry, mae_price=entry - trough,
        elapsed_bars=len(candles),
        elapsed_seconds=(last.opened_at - candles[0].opened_at).total_seconds(),
        first_at=candles[0].opened_at, last_at=last.opened_at,
        detail={"terminal_event": None},
    )


def _walk_short(entry: float, stop: float | None, target: float | None,
                candles: list[Candle]) -> _Scenario:
    """Short scenario walk: mirrored stop-first pessimism."""
    peak = entry
    trough = entry
    for index, candle in enumerate(candles, start=1):
        peak = max(peak, candle.high)
        trough = min(trough, candle.low)
        if stop is not None and candle.high >= stop:
            return _Scenario(
                outcome="invalidated", terminal_price=stop,
                mfe_price=entry - trough, mae_price=peak - entry,
                elapsed_bars=index,
                elapsed_seconds=(candle.opened_at - candles[0].opened_at).total_seconds(),
                first_at=candles[0].opened_at, last_at=candle.opened_at,
                detail={"terminal_event": "invalidation", "terminal_bar": index},
            )
        if target is not None and candle.low <= target:
            return _Scenario(
                outcome="target_hit", terminal_price=target,
                mfe_price=entry - trough, mae_price=peak - entry,
                elapsed_bars=index,
                elapsed_seconds=(candle.opened_at - candles[0].opened_at).total_seconds(),
                first_at=candles[0].opened_at, last_at=candle.opened_at,
                detail={"terminal_event": "target", "terminal_bar": index},
            )
    last = candles[-1]
    return _Scenario(
        outcome="neither", terminal_price=last.close,
        mfe_price=entry - trough, mae_price=peak - entry,
        elapsed_bars=len(candles),
        elapsed_seconds=(last.opened_at - candles[0].opened_at).total_seconds(),
        first_at=candles[0].opened_at, last_at=last.opened_at,
        detail={"terminal_event": None},
    )


def _abstention(reference: float, candles: list[Candle]) -> _Scenario:
    """WAIT baseline: hypothetical long/short excursions, no outcome score."""
    high = max(c.high for c in candles)
    low = min(c.low for c in candles)
    elapsed = (candles[-1].opened_at - candles[0].opened_at).total_seconds()
    return _Scenario(
        outcome="abstained", terminal_price=candles[-1].close,
        mfe_price=None, mae_price=None,
        elapsed_bars=len(candles), elapsed_seconds=elapsed,
        first_at=candles[0].opened_at, last_at=candles[-1].opened_at,
        detail={
            "hypothetical_long": {
                "mfe_price": high - reference, "mae_price": reference - low,
                "mfe_pct": (high - reference) / reference,
                "mae_pct": (reference - low) / reference,
            },
            "hypothetical_short": {
                "mfe_price": reference - low, "mae_price": high - reference,
                "mfe_pct": (reference - low) / reference,
                "mae_pct": (high - reference) / reference,
            },
            "terminal_event": None,
        },
    )


def evaluate_scenario(
    row: ForwardDecisionRow, candles: list[Candle],
    *, reference_price: float | None = None,
) -> dict[str, Any]:
    """Pure evaluation of one decision against post-decision candles.

    ``candles`` must be CLOSED, ascending, and strictly after the decision
    time; the caller (``evaluate_forward_decision``) guarantees that and the
    horizon guard. Returns a serializable result WITHOUT touching the DB -
    the deterministic replay test uses exactly this function.
    """
    if candles:
        timestamps = [c.opened_at for c in candles]
        if any(a >= b for a, b in zip(timestamps, timestamps[1:], strict=False)):
            raise InvalidInputError("evaluation candles must be strictly ascending")

    decided_at = row.decided_at
    invalid_after = row.horizon_end_at
    for candle in candles:
        if not (decided_at < candle.opened_at <= invalid_after):
            raise InvalidInputError(
                "evaluation candle outside the pre-registered window",
                details={"opened_at": candle.opened_at.isoformat(),
                         "window": f"({decided_at.isoformat()}, {invalid_after.isoformat()}]"},
            )

    if not candles:
        return {
            "outcome": "unevaluable",
            "reason": "no closed candle observations within the horizon "
                      "after the decision time",
            "observations_used": 0,
        }

    action = row.action
    if action == "WAIT":
        snapshot_close = (row.market_snapshot or {}).get("last_close")
        reference = reference_price if reference_price is not None \
            else (float(snapshot_close) if snapshot_close is not None else None)
        if reference is None:
            return {
                "outcome": "unevaluable",
                "reason": "WAIT record has no reference price in its snapshot",
                "observations_used": len(candles),
            }
        scenario = _abstention(reference, candles)
    else:
        entry = row.entry_price
        stop = row.stop_price
        target = row.target_price
        if entry is None:
            return {
                "outcome": "unevaluable",
                "reason": f"{action} record has no entry/reference level",
                "observations_used": len(candles),
            }
        entry = float(entry)
        if stop is None:
            return {
                "outcome": "unevaluable",
                "reason": f"{action} record has no invalidation level",
                "observations_used": len(candles),
            }
        scenario = (
            _walk_long(entry, None if stop is None else float(stop),
                       None if target is None else float(target), candles)
            if action == "BUY" else
            _walk_short(entry, None if stop is None else float(stop),
                        None if target is None else float(target), candles)
        )

    result: dict[str, Any] = {
        "outcome": scenario.outcome,
        "terminal_price": scenario.terminal_price,
        "mfe_price": scenario.mfe_price,
        "mae_price": scenario.mae_price,
        "elapsed_bars": scenario.elapsed_bars,
        "elapsed_seconds": scenario.elapsed_seconds,
        "first_observation_at": scenario.first_at.isoformat() if scenario.first_at else None,
        "last_observation_at": scenario.last_at.isoformat() if scenario.last_at else None,
        "observations_used": len(candles),
        "detail": scenario.detail,
    }
    if row.entry_price is not None and action in ("BUY", "SELL"):
        entry = float(row.entry_price)
        result["mfe_pct"] = (
            scenario.mfe_price / entry if scenario.mfe_price is not None else None
        )
        result["mae_pct"] = (
            scenario.mae_price / entry if scenario.mae_price is not None else None
        )
    return result


def _existing_evaluation(
    session: Session, decision_id: str
) -> ForwardEvaluationRow | None:
    from ...db.models import ForwardEvaluationRow

    return session.scalar(
        select(ForwardEvaluationRow).where(
            ForwardEvaluationRow.decision_id == decision_id
        )
    )


def evaluate_forward_decision(
    session: Session,
    *,
    user_id: str,
    decision_id: str | None = None,
    row: ForwardDecisionRow | None = None,
    now: datetime | None = None,
    loader: ObservationLoader = default_observation_loader,
) -> dict[str, Any]:
    """Evaluate one decision idempotently at (or after) its horizon.

    Re-evaluating an already-evaluated decision returns the existing row
    unchanged - a repeated worker tick cannot double-evaluate anything.
    """
    from ...db.models import ForwardEvaluationRow

    if row is None:
        if decision_id is None:
            raise InvalidInputError("decision_id or row is required")
        from .recording import get_forward_decision

        row = get_forward_decision(session, user_id=user_id, decision_id=decision_id)
    if row.user_id != user_id:
        raise InvalidInputError(f"forward decision not found: {row.id}")

    existing = _existing_evaluation(session, row.id)
    if existing is not None:
        return {
            "decision_id": row.id,
            "already_evaluated": True,
            "outcome": existing.outcome,
            "evaluation_id": existing.id,
            "evaluated_at": existing.evaluated_at.isoformat(),
        }

    now = now or utcnow()
    if row.horizon_end_at > now:
        raise InvalidInputError(
            "horizon has not elapsed yet: the decision cannot be evaluated "
            "before its pre-registered horizon end",
            details={
                "horizon_end_at": row.horizon_end_at.isoformat(),
                "now": now.isoformat(),
            },
        )

    candles = loader(
        session, instrument=row.instrument, timeframe=row.timeframe,
        after=row.decided_at, until=row.horizon_end_at,
    )
    result = evaluate_scenario(row, candles)
    evaluation = ForwardEvaluationRow(
        id=new_id("fev"),
        decision_id=row.id,
        user_id=user_id,
        outcome=result["outcome"],
        evaluated_at=now,
        terminal_price=result.get("terminal_price"),
        mfe_price=result.get("mfe_price"),
        mae_price=result.get("mae_price"),
        mfe_pct=result.get("mfe_pct"),
        mae_pct=result.get("mae_pct"),
        elapsed_bars=result.get("elapsed_bars"),
        elapsed_seconds=result.get("elapsed_seconds"),
        first_observation_at=(
            datetime.fromisoformat(result["first_observation_at"])
            if result.get("first_observation_at") else None
        ),
        last_observation_at=(
            datetime.fromisoformat(result["last_observation_at"])
            if result.get("last_observation_at") else None
        ),
        observations_used=result.get("observations_used", 0),
        detail={k: v for k, v in result.items()
                if k in ("reason", "detail", "outcome")},
    )
    session.add(evaluation)
    session.flush()
    return {
        "decision_id": row.id,
        "already_evaluated": False,
        "outcome": evaluation.outcome,
        "evaluation_id": evaluation.id,
        "evaluated_at": evaluation.evaluated_at.isoformat(),
        "observations_used": evaluation.observations_used,
        "detail": evaluation.detail,
    }


def evaluate_pending(
    session: Session,
    *,
    user_id: str,
    now: datetime | None = None,
    loader: ObservationLoader = default_observation_loader,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Evaluate every decision whose horizon has elapsed (idempotent).

    Decisions at their horizon that were already evaluated are reported as
    explicit ``already_evaluated`` entries so a repeated worker tick is a
    visible no-op, never a double evaluation.
    """
    from ...db.models import ForwardDecisionRow, ForwardEvaluationRow

    now = now or utcnow()
    existing = {
        row.decision_id: row
        for row in session.scalars(
            select(ForwardEvaluationRow).where(
                ForwardEvaluationRow.user_id == user_id
            )
        )
    }
    rows = list(
        session.scalars(
            select(ForwardDecisionRow)
            .where(
                ForwardDecisionRow.user_id == user_id,
                ForwardDecisionRow.horizon_end_at <= now,
            )
            .order_by(ForwardDecisionRow.decided_at.asc())
            .limit(max(1, min(limit, 500)))
        )
    )
    results = []
    for row in rows:
        evaluation = existing.get(row.id)
        if evaluation is not None:
            results.append({
                "decision_id": row.id,
                "already_evaluated": True,
                "outcome": evaluation.outcome,
                "evaluation_id": evaluation.id,
                "evaluated_at": evaluation.evaluated_at.isoformat(),
            })
            continue
        results.append(evaluate_forward_decision(
            session, user_id=user_id, row=row, now=now, loader=loader
        ))
    return results


def evaluation_view(evaluation: ForwardEvaluationRow) -> dict[str, Any]:
    """Exportable view of one evaluation row."""
    return {
        "id": evaluation.id,
        "decision_id": evaluation.decision_id,
        "outcome": evaluation.outcome,
        "evaluated_at": evaluation.evaluated_at.isoformat(),
        "terminal_price": (
            None if evaluation.terminal_price is None else float(evaluation.terminal_price)
        ),
        "mfe_price": None if evaluation.mfe_price is None else float(evaluation.mfe_price),
        "mae_price": None if evaluation.mae_price is None else float(evaluation.mae_price),
        "mfe_pct": None if evaluation.mfe_pct is None else float(evaluation.mfe_pct),
        "mae_pct": None if evaluation.mae_pct is None else float(evaluation.mae_pct),
        "elapsed_bars": evaluation.elapsed_bars,
        "elapsed_seconds": (
            None if evaluation.elapsed_seconds is None else float(evaluation.elapsed_seconds)
        ),
        "first_observation_at": (
            evaluation.first_observation_at.isoformat()
            if evaluation.first_observation_at else None
        ),
        "last_observation_at": (
            evaluation.last_observation_at.isoformat()
            if evaluation.last_observation_at else None
        ),
        "observations_used": evaluation.observations_used,
        "detail": evaluation.detail or {},
    }


def horizon_of(row: ForwardDecisionRow) -> timedelta:
    return row.horizon_end_at - row.decided_at
