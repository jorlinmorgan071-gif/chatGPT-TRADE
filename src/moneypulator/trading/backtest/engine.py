"""Time-ordered backtesting engine.

Execution model (binding, tested):
- the strategy is re-evaluated at every bar close over the CLOSED-candle
  prefix only - a decision at bar i cannot see candles beyond i;
- entries fill at the NEXT bar's open (never the decision bar's close);
- an opposite-direction decision exits the open position at the next open
  and reverses into the new position (stop-and-reverse);
- intrabar stop/target use the bar's high/low; when both are touched the
  STOP fills first (pessimistic); a bar that OPENS beyond a level fills
  at that open (gap honesty, both directions);
- sizing is fixed-fractional (risk_pct of current equity at decision time)
  on the instrument's volume grid; infeasible budgets become rejected
  orders, never silently skipped entries.

Complexity note: prefix re-evaluation is O(n^2) by design - correctness
over speed; candle counts are bounded by the tool input layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from ...errors import InvalidInputError
from ..instruments import InstrumentSpec
from ..risk.sizing import position_size
from ..stats import (
    expectancy,
    max_drawdown,
    payoff_ratio,
    profit_factor,
    sharpe_ratio,
    win_rate,
)
from ..strategy.engine import evaluate_strategy
from ..ta.indicators import atr as atr_series
from ..ta.ohlcv import CandleSeries
from ..ta.structure import precompute_structure
from ..units import D
from .costs import CostModel

Direction = str  # "long" | "short"


@dataclass(frozen=True)
class BacktestConfig:
    instrument: InstrumentSpec
    strategy_kind: str
    strategy_overrides: dict[str, Any] | None = None
    initial_equity: Decimal = Decimal("10000")
    risk_pct: Decimal = Decimal("0.01")
    costs: CostModel = field(default_factory=CostModel)
    #: no entries before this index (walk-forward folds restart flat).
    entry_from_index: int = 0
    data_source: str = "caller-supplied candles (no provider configured)"
    #: fast path: reuse full-series structure precompute (bit-identical to
    #: the reference path; parity-tested). Set False for the reference path.
    fast_path: bool = True


@dataclass(frozen=True)
class TradeRecord:
    direction: Direction
    volume: Decimal
    entry_index: int
    entry_opened_at: datetime
    entry_price: Decimal
    stop: Decimal
    target: Decimal | None
    exit_index: int
    exit_opened_at: datetime
    exit_price: Decimal
    exit_reason: str  # stop | target | signal | end_of_data
    bars_held: int
    gross_pnl: Decimal
    commission: Decimal
    swap: Decimal
    spread_slippage_cost: Decimal
    net_pnl: Decimal
    equity_at_entry: Decimal
    #: market-regime assessment captured at decision time (regime splits).
    regime_at_entry: str = "unknown"

    def as_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "volume": str(self.volume),
            "entry_index": self.entry_index,
            "entry_opened_at": self.entry_opened_at.isoformat(),
            "entry_price": str(self.entry_price),
            "stop": str(self.stop),
            "target": str(self.target) if self.target is not None else None,
            "exit_index": self.exit_index,
            "exit_opened_at": self.exit_opened_at.isoformat(),
            "exit_price": str(self.exit_price),
            "exit_reason": self.exit_reason,
            "bars_held": self.bars_held,
            "gross_pnl": str(self.gross_pnl),
            "commission": str(self.commission),
            "swap": str(self.swap),
            "spread_slippage_cost": str(self.spread_slippage_cost),
            "net_pnl": str(self.net_pnl),
            "regime_at_entry": self.regime_at_entry,
        }


@dataclass
class _Position:
    direction: Direction
    volume: Decimal
    entry_index: int
    entry_price: Decimal
    stop: Decimal
    target: Decimal | None
    equity_at_entry: Decimal
    regime_at_entry: str = "unknown"


@dataclass
class _Pending:
    """Action decided at bar i, executed at bar i+1's open."""
    direction: Direction
    stop: Decimal
    target: Decimal | None
    exit_first: bool = False
    regime_at_entry: str = "unknown"


def _series_prefix(series: CandleSeries, upto: int) -> CandleSeries:
    """Validated prefix view (a prefix of a validated series stays valid)."""
    candles = series.candles[:upto + 1]
    return CandleSeries(
        candles=candles,
        count=len(candles),
        first_opened_at=candles[0].opened_at,
        last_opened_at=candles[-1].opened_at,
        ascending=True,
        last_complete=True,
        volume_valid=series.volume_valid,
        volume_missing=series.volume_missing,
        all_volume_zero=series.all_volume_zero,
        regular_spacing=series.regular_spacing,
        median_spacing_seconds=series.median_spacing_seconds,
        issues=[issue for issue in series.issues if issue.code != "incomplete_last"],
    )


def run_backtest(series: CandleSeries, config: BacktestConfig) -> dict[str, Any]:
    """Run one strategy over a validated candle series. Deterministic."""
    if config.initial_equity <= 0:
        raise InvalidInputError("initial equity must be positive")
    if not 0 < config.risk_pct <= 1:
        raise InvalidInputError("risk_pct must be within (0, 1]")

    spec = config.instrument
    closed = series.candles if series.last_complete else series.candles[:-1]
    n = len(closed)
    if n < 2:
        raise InvalidInputError("backtest requires at least 2 closed candles")

    equity = config.initial_equity
    position: _Position | None = None
    pending: _Pending | None = None
    trades: list[TradeRecord] = []
    rejections: list[dict[str, Any]] = []
    equity_marks: list[Decimal] = [equity]
    bars_in_position = 0

    # Fast path: structure inputs computed once (bit-identical decisions per
    # prefix - parity-tested). ATR series feeds volatility-scaled costs either way.
    precomputed = precompute_structure(closed) if config.fast_path else None
    atr_values = atr_series(closed, _COST_ATR_PERIOD)

    def atr_at(bar_index: int) -> Decimal | None:
        value = atr_values[bar_index] if bar_index < len(atr_values) else None
        return D(value) if value is not None else None

    def factor(direction: Direction) -> Decimal:
        return Decimal(1) if direction == "long" else Decimal(-1)

    def mark_to_market(bar_index: int) -> Decimal:
        if position is None:
            return equity
        current = D(closed[bar_index].close)
        move = (current - position.entry_price) * factor(position.direction)
        gross = move * spec.contract_size * position.volume * spec.conversion_to_account()
        return equity + gross

    def close_position(bar_index: int, exit_price_raw: Decimal, reason: str) -> None:
        nonlocal equity, position
        assert position is not None
        adverse = config.costs.adverse_adjustment(atr_at(bar_index))
        exit_price = exit_price_raw - adverse if position.direction == "long" \
            else exit_price_raw + adverse
        move = (exit_price - position.entry_price) * factor(position.direction)
        gross = move * spec.contract_size * position.volume * spec.conversion_to_account()
        commission = config.costs.commission(position.volume)
        swap = config.costs.swap(position.volume, bar_index - position.entry_index)
        spread_slippage = (
            config.costs.spread_cost(spec, position.volume, atr_at(bar_index))
            + config.costs.slippage_cost(spec, position.volume, atr_at(bar_index))
        )
        net = gross - commission - swap - spread_slippage
        trades.append(TradeRecord(
            direction=position.direction,
            volume=position.volume,
            entry_index=position.entry_index,
            entry_opened_at=closed[position.entry_index].opened_at,
            entry_price=position.entry_price,
            stop=position.stop,
            target=position.target,
            exit_index=bar_index,
            exit_opened_at=closed[bar_index].opened_at,
            exit_price=exit_price,
            exit_reason=reason,
            bars_held=bar_index - position.entry_index,
            gross_pnl=gross,
            commission=commission,
            swap=swap,
            spread_slippage_cost=spread_slippage,
            net_pnl=net,
            equity_at_entry=position.equity_at_entry,
            regime_at_entry=position.regime_at_entry,
        ))
        equity += net
        position = None

    def intrabar_exit(bar_index: int) -> tuple[Decimal, str] | None:
        """Pessimistic intrabar stop/target resolution for the open position."""
        assert position is not None
        bar = closed[bar_index]
        if position.direction == "long":
            if bar.open <= position.stop:
                return D(bar.open), "stop"
            if bar.low <= position.stop:
                return position.stop, "stop"
            if position.target is not None:
                if bar.open >= position.target:
                    return D(bar.open), "target"
                if bar.high >= position.target:
                    return position.target, "target"
        else:
            if bar.open >= position.stop:
                return D(bar.open), "stop"
            if bar.high >= position.stop:
                return position.stop, "stop"
            if position.target is not None:
                if bar.open <= position.target:
                    return D(bar.open), "target"
                if bar.low <= position.target:
                    return position.target, "target"
        return None

    for j in range(n):
        # A. Manage the open position intrabar (stop first - pessimistic).
        if position is not None:
            exit_ = intrabar_exit(j)
            if exit_ is not None:
                close_position(j, exit_[0], exit_[1])

        # B. Execute the pending action at this bar's open.
        if pending is not None:
            if pending.exit_first and position is not None:
                close_position(j, D(closed[j].open), "signal")
            if position is None:
                fill = config.costs.fill_price(
                    closed[j].open, pending.direction, atr_at(j)
                )
                stop_distance = abs(fill - pending.stop)
                try:
                    if stop_distance <= 0:
                        raise InvalidInputError("zero stop distance at entry")
                    sizing = position_size(
                        spec, equity, config.risk_pct, stop_distance, reference_price=fill
                    )
                except InvalidInputError as exc:
                    if len(rejections) < 100:
                        rejections.append({
                            "bar_index": j,
                            "opened_at": closed[j].opened_at.isoformat(),
                            "direction": pending.direction,
                            "reason": str(exc),
                            "details": exc.details,
                        })
                else:
                    position = _Position(
                        direction=pending.direction,
                        volume=sizing.volume,
                        entry_index=j,
                        entry_price=fill,
                        stop=pending.stop,
                        target=pending.target,
                        equity_at_entry=equity,
                        regime_at_entry=pending.regime_at_entry,
                    )
                    # The entry bar itself may hit stop/target immediately.
                    exit_ = intrabar_exit(j)
                    if exit_ is not None:
                        close_position(j, exit_[0], exit_[1])
            pending = None

        # C. Decision at this bar's close, over the prefix only (no look-ahead).
        if j + 1 < n:
            decision = evaluate_strategy(
                config.strategy_kind, _series_prefix(series, j), config.strategy_overrides,
                _structure_precomputed=precomputed,
            )
            if decision.action in ("BUY", "SELL") and decision.entry is not None:
                direction = "long" if decision.action == "BUY" else "short"
                stop = D(decision.stop) if decision.stop is not None else D(decision.entry)
                target = D(decision.target) if decision.target is not None else None
                if position is None and j >= config.entry_from_index:
                    pending = _Pending(
                        direction=direction, stop=stop, target=target,
                        regime_at_entry=decision.regime_assessment,
                    )
                elif position is not None and direction != position.direction:
                    # Stop-and-reverse at the next open.
                    pending = _Pending(
                        direction=direction, stop=stop, target=target, exit_first=True,
                        regime_at_entry=decision.regime_assessment,
                    )

        if position is not None:
            bars_in_position += 1
        equity_marks.append(mark_to_market(j))

    # End of data: the open position is marked at the last close (unrealized).
    if position is not None:
        close_position(n - 1, D(closed[-1].close), "end_of_data")

    pnls = [float(t.net_pnl) for t in trades]
    trade_returns = [
        float(t.net_pnl) / float(t.equity_at_entry) for t in trades if t.equity_at_entry > 0
    ]
    return {
        "strategy": {
            "kind": config.strategy_kind,
            "overrides": config.strategy_overrides or {},
        },
        "data_source": config.data_source,
        "initial_equity": str(config.initial_equity),
        "final_equity": str(equity),
        "trades": [t.as_dict() for t in trades],
        "trade_count": len(trades),
        "rejected_orders": rejections,
        "equity_curve": [str(e) for e in equity_marks],
        "metrics": _metrics(
            pnls, trade_returns, [float(e) for e in equity_marks],
            position_bars=bars_in_position, total_bars=n,
        ),
        "regime_splits": _regime_splits(trades),
        "cost_model": config.costs.cost_detail(
            spec, Decimal(0) if not trades else max(t.volume for t in trades)
        ),
        "benchmark_buy_hold_pct": float(D(closed[-1].close) / D(closed[0].close)) - 1,
        "execution": {
            "fast_path": config.fast_path,
            "fast_path_note": (
                "structure inputs precomputed once per run; decisions are "
                "bit-identical to the reference path (parity-tested)"
                if config.fast_path else
                "reference path: structure recomputed per prefix (O(n^2))"
            ),
        },
        "assumptions": [
            "decisions at bar close use only that bar's prefix (no look-ahead)",
            "fills at the NEXT bar's open, adverse half-spread + slippage per side "
            f"(fixed {config.costs.spread}/2 + {config.costs.slippage}"
            + (
                f"; volatility-scaled spread {config.costs.spread_atr_fraction} ATR "
                f"+ slippage {config.costs.slippage_atr_fraction} ATR at the fill bar "
                f"(ATR period {_COST_ATR_PERIOD})"
                if (config.costs.spread_atr_fraction != 0
                    or config.costs.slippage_atr_fraction != 0) else ""
            ) + ")",
            "intrabar stop fills before target when both are touched (pessimistic)",
            "gap opens fill at the open, not at the stop/target level",
            f"financing {config.costs.swap_per_unit_per_bar} per volume unit per bar held",
            f"fixed-fractional sizing: {config.risk_pct} of current equity, volume "
            "snapped down to the instrument grid",
            "open positions marked to the bar close; end-of-data exits are unrealized marks",
        ],
        "limitations": [
            "no parameter optimisation (walk-forward measures fixed-parameter stability)",
            "no order-book depth or partial fills are modelled",
            "volatility-scaled costs use the fill-bar ATR as the only volatility proxy",
        ],
    }


def _regime_splits(trades: list[TradeRecord]) -> dict[str, Any]:
    """Per-regime trade counts and P&L (robustness view, not optimisation)."""
    splits: dict[str, dict[str, Any]] = {}
    for trade in trades:
        bucket = splits.setdefault(
            trade.regime_at_entry,
            {"trades": 0, "wins": 0, "net_pnl_sum": 0.0, "sample_warning": None},
        )
        bucket["trades"] += 1
        bucket["wins"] += 1 if trade.net_pnl > 0 else 0
        bucket["net_pnl_sum"] += float(trade.net_pnl)
    for regime, bucket in splits.items():
        if bucket["trades"] < _MIN_REGIME_SAMPLES:
            bucket["sample_warning"] = (
                f"only {bucket['trades']} trades in regime {regime!r}: "
                "too few for stable per-regime estimates"
            )
    return splits


def _drawdown_duration(equity: list[float]) -> dict[str, Any]:
    """Time spent in drawdown: bars strictly below the running peak.

    Longest consecutive drawdown stretch + recovery-free bars since the
    current peak. In bar units (one mark per bar); the period length in
    wall-clock time is the caller's timeframe multiplied by the bar count.
    """
    if len(equity) < 2:
        return {"longest_bars": 0, "currently_in_drawdown": False, "note": None}
    peak = equity[0]
    longest = 0
    current = 0
    for value in equity[1:]:
        if value < peak:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
        peak = max(peak, value)
    return {
        "longest_bars": longest,
        "currently_in_drawdown": current > 0,
        "current_bars": current,
        "note": (
            "duration in bars; multiply by the timeframe for wall-clock duration"
        ),
    }


def _trade_distribution(pnls: list[float]) -> dict[str, Any]:
    """Distribution summary of trade net P&L (descriptive, not optimised)."""
    ordered = sorted(pnls)
    n = len(ordered)
    def q(p: float) -> float:
        index = min(n - 1, max(0, int(round(p * (n - 1)))))
        return ordered[index]
    return {
        "count": n,
        "wins": sum(1 for v in pnls if v > 0),
        "losses": sum(1 for v in pnls if v < 0),
        "breakeven": sum(1 for v in pnls if v == 0),
        "min": ordered[0],
        "q25": q(0.25),
        "median": q(0.5),
        "q75": q(0.75),
        "max": ordered[-1],
    }


#: ATR period used for volatility-scaled costs (documented proxy, fixed).
_COST_ATR_PERIOD = 14
#: Below this many trades per regime, split statistics carry a warning.
_MIN_REGIME_SAMPLES = 30


def _metrics(pnls: list[float], trade_returns: list[float],
             equity: list[float], *, position_bars: int = 0,
             total_bars: int = 0) -> dict[str, Any]:
    result: dict[str, Any] = {
        "exposure": {
            "position_bars": position_bars,
            "total_bars": total_bars,
            "exposure_pct": (position_bars / total_bars) if total_bars else 0.0,
            "note": "fraction of bars with an open position (time in market)",
        },
        "drawdown_duration": _drawdown_duration(equity),
    }
    if not pnls:
        result["trade_count"] = 0
        result["note"] = "no closed trades - statistics undefined"
        return result
    drawdown = max_drawdown(equity)
    result |= {
        "trade_count": len(pnls),
        "win_rate": win_rate(pnls),
        "expectancy": expectancy(pnls),
        "profit_factor": profit_factor(pnls),
        "payoff_ratio": payoff_ratio(pnls),
        "max_drawdown_absolute": drawdown.absolute,
        "max_drawdown_pct": drawdown.percentage,
        "trade_distribution": _trade_distribution(pnls),
        "sharpe_per_trade": sharpe_ratio(trade_returns) if len(trade_returns) >= 2 else None,
        "sharpe_note": "per-trade Sharpe (not annualised); no periodicity assumed",
    }
    return result
