"""Paper performance reporting for demo missions.

Honesty contract:
- every metric comes from Zhimski's deterministic ``trading.stats`` module -
  nothing here recomputes win rate / profit factor / drawdown ad hoc;
- inputs are only CLOSED paper positions' realised P&L and persisted fill
  costs (both produced by the SIMULATED paper venue) plus the mission's
  journal for WAIT counts and pause/rejection reasons;
- every summary is labelled SIMULATED and states that it does not predict
  live returns; no calibrated probability or confidence is invented.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import (
    DemoMissionEventRow,
    DemoMissionRow,
    Order,
    PaperFillRow,
    PerformanceMetric,
)
from ..db.models import Position as PositionRow

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

from .instruments import InstrumentSpec
from .stats import expectancy, max_drawdown, profit_factor, win_rate

#: Metric provenance marker.
PERFORMANCE_SOURCE = "eurelia:paper"


def _spec_for(session: Session, account_id: str, instrument: str) -> InstrumentSpec | None:
    order = session.scalar(
        select(Order)
        .where(
            Order.demo_account_id == account_id,
            Order.instrument == instrument,
        )
        .order_by(Order.created_at.desc())
        .limit(1)
    )
    if order is None:
        return None
    spec_json = (order.metadata_json or {}).get("instrument_spec")
    if not spec_json:
        return None
    try:
        return InstrumentSpec.model_validate(spec_json)
    except Exception:  # noqa: BLE001 - honest degradation to per-unit basis
        return None


def _unrealized(session: Session, account_id: str, position: PositionRow) -> dict[str, Any]:
    """Unrealised P&L of an open position at the latest persisted close
    (SIMULATED mark; labelled with its basis)."""
    from ..market_data.persistence import latest_reference_price

    reference = latest_reference_price(session, position.instrument)
    if reference is None:
        return {"unrealized_pnl": None, "basis": "no fresh observation to mark"}
    price = Decimal(str(reference[0]))
    direction = Decimal(1) if position.side == "buy" else Decimal(-1)
    spec = _spec_for(session, account_id, position.instrument)
    quantity = Decimal(str(position.quantity))
    entry = Decimal(str(position.avg_price or 0))
    gross = (price - entry) * quantity * direction
    basis = "per-unit (no instrument spec on the orders)"
    if spec is not None:
        gross = gross * spec.contract_size * spec.conversion_to_account()
        basis = (
            f"spec: contract_size {spec.contract_size} "
            f"x conversion {spec.conversion_to_account()}"
        )
    return {
        "unrealized_pnl": float(gross),
        "mark_price": float(price),
        "mark_basis": reference[2],
        "pnl_basis": basis,
        "simulated": True,
    }


def mission_performance(session: Session, mission: DemoMissionRow) -> dict[str, Any]:
    """Compute + persist the mission's SIMULATED performance summary.

    Realised trades come from the mission account's CLOSED positions;
    metrics are Zhimski's deterministic stats; the summary is journalled
    (kind 'performance') and metrics land in performance_metrics rows with
    source eurelia:paper."""
    account_id = mission.demo_account_id
    positions = list(
        session.scalars(
            select(PositionRow).where(
                PositionRow.demo_account_id == account_id,
            )
        )
    )
    closed = [p for p in positions if p.status == "closed"]
    open_rows = [p for p in positions if p.status == "open"]
    pnls = [float(Decimal(str(p.realized_pnl or 0))) for p in closed]

    fills = list(
        session.scalars(
            select(PaperFillRow).where(PaperFillRow.demo_account_id == account_id)
        )
    )
    costs = sum(
        float((fill.costs or {}).get("commission", 0)) for fill in fills
    )

    journal = list(
        session.scalars(
            select(DemoMissionEventRow).where(
                DemoMissionEventRow.mission_id == mission.id
            )
        )
    )
    wait_count = sum(
        1
        for row in journal
        if row.kind == "decision"
        and ((row.payload or {}).get("decision", {}) or {}).get("action") == "WAIT"
    )
    rejection_reasons = [
        (row.payload or {}).get("skipped_reason") or (row.payload or {}).get("note")
        for row in journal
        if row.kind == "tick"
    ]
    rejection_reasons = [r for r in rejection_reasons if r]

    running_equity: list[float] = [0.0]
    for pnl in pnls:
        running_equity.append(running_equity[-1] + pnl)
    # Zhimski's max_drawdown requires >= 2 points: with no closed trades
    # there is no curve to measure yet.
    drawdown = (
        max_drawdown(running_equity) if len(running_equity) >= 2 else None
    )

    metrics: dict[str, float | None] = {
        "win_rate": win_rate(pnls) if pnls else None,
        "expectancy": expectancy(pnls) if pnls else None,
        "profit_factor": profit_factor(pnls) if pnls else None,
        "max_drawdown_pct": (
            drawdown.percentage / 100.0
            if drawdown is not None and drawdown.percentage else None
        ),
    }

    open_position_rows = [
        {
            "instrument": p.instrument,
            "side": p.side,
            "quantity": float(p.quantity),
            "avg_price": float(p.avg_price) if p.avg_price is not None else None,
            **_unrealized(session, account_id, p),
        }
        for p in open_rows
    ]
    unrealized_total = sum(
        item["unrealized_pnl"] or 0.0 for item in open_position_rows
    )

    summary: dict[str, Any] = {
        "mission_id": mission.id,
        "state": mission.state,
        "strategy": {
            "name": mission.strategy_name,
            "version": mission.strategy_version,
        },
        "simulated": True,
        "performance_disclaimer": (
            "SIMULATED paper performance; it does not predict live returns"
        ),
        "realized_trades": len(closed),
        "realized_pnl_total": float(sum(pnls)) if pnls else 0.0,
        "open_positions": open_position_rows,
        "unrealized_pnl_total": unrealized_total,
        "costs_total": costs,
        "equity_curve_realized": running_equity,
        "max_drawdown_pct": (
            float(drawdown.percentage) if drawdown is not None else 0.0
        ),
        "metrics": {key: (round(value, 6) if value is not None else None)
                    for key, value in metrics.items()},
        "wait_count": wait_count,
        "pause_or_rejection_reasons": rejection_reasons[-10:],
        "metrics_source": "zhimski:trading.stats (deterministic)",
    }

    # Persist deterministic metrics with provenance (Zhimski's formulas).
    written = []
    for name, metric_value in metrics.items():
        if metric_value is None:
            continue
        session.add(
            PerformanceMetric(
                id=new_id("pmx"),
                user_id=mission.user_id,
                metric_name=name,
                period_start=mission.started_at,
                period_end=utcnow(),
                value=metric_value,
                unit="ratio",
                source=PERFORMANCE_SOURCE,
                computed_at=utcnow(),
            )
        )
        written.append(name)
    summary["metrics_written"] = written

    session.add(
        DemoMissionEventRow(
            id=new_id("dme"),
            mission_id=mission.id,
            user_id=mission.user_id,
            kind="performance",
            payload={
                key: value
                for key, value in summary.items()
                if key != "equity_curve_realized"
            } | {"equity_curve_points": len(running_equity)},
            occurred_at=utcnow(),
        )
    )
    session.flush()
    return summary



