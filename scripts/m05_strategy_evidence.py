"""Mission 05 section 3: generate the strategy-review evidence table.

Runs all six catalog strategies across four crafted regime fixtures
(up-trend / down-trend / ranging / high-volatility) with full-sample
backtests and 3-fold out-of-sample walk-forward. Prints the numbers that
docs/strategy-review-m05.md cites. Deterministic: same fixtures, same
results. The fixtures state exactly what they represent (synthetic
candle paths, NOT live market data).

Usage: python scripts/m05_strategy_evidence.py
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal

from moneypulator.trading.backtest.engine import BacktestConfig, run_backtest
from moneypulator.trading.backtest.validation import run_walk_forward
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.strategy.catalog import CATALOG
from moneypulator.trading.ta.ohlcv import Candle, validate_candles
from moneypulator.trading.ta.structure import market_structure


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def _expanding_osc(
    cycles: int = 12, bars: int = 5, step: float = 0.05
) -> list[float]:
    """Expanding oscillation: each cycle's highs rise and lows fall."""
    out: list[float] = []
    level = 10.0
    for k in range(1, cycles + 1):
        high = 10.2 + step * k
        low = 10.0 - step * k
        out += seg(level, high, bars)
        out += seg(high, low, bars)
        level = low
    return out + [6.6, 7.4, 8.2, 9.0, 9.6]


_EXPANDING_OSC = _expanding_osc()


def candles_from(
    closes: list[float], volume_overrides: dict[int, float] | None = None
) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 10)
        volume = (volume_overrides or {}).get(i, 100.0)
        out.append(Candle(
            opened_at=base + timedelta(hours=i), open=opened,
            high=max(opened, close) + 0.05, low=min(opened, close) - 0.05,
            close=close, volume=volume,
        ))
        prev = close
    return out


#: Regime fixtures - synthetic, stated, deterministic. Each states what it
#: represents; none is live market data. Volumes: constant 100 except the
#: range_breakout fixture's short breakout spikes (see VOLUME_OVERRIDES).
REGIMES: dict[str, list[float]] = {
    "up_trend": (
        seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
        + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
        + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
        + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
        + seg(12.5, 11.0, 12) + seg(11.0, 11.8, 15)
        + seg(11.8, 11.2, 8) + seg(11.2, 12.8, 20)
        + seg(12.8, 12.2, 6) + seg(12.2, 13.6, 20)
        + seg(13.6, 13.0, 5) + seg(13.0, 14.2, 15)
    ),
    "down_trend": [
        16.0 - c for c in (
            seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
            + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
            + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
            + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
            + seg(12.5, 11.0, 12) + seg(11.0, 11.8, 15)
            + seg(11.8, 11.2, 8) + seg(11.2, 12.8, 20)
            + seg(12.8, 12.2, 6) + seg(12.2, 13.6, 20)
            + seg(13.6, 13.0, 5) + seg(13.0, 14.2, 15)
        )
    ],
    # mean_reversion designed regime: expanding oscillation pierces the
    # widening Bollinger bands; the tail closes back above the mean.
    "oscillating_range": _EXPANDING_OSC,
    # volatility_squeeze designed regime: tight squeeze, then expansion.
    "squeeze_then_break": (
        [10.0 + 0.02 * ((-1) ** i) for i in range(60)]
        + seg(10.0, 11.8, 12) + seg(11.8, 13.2, 16)
        + [13.2 + 0.03 * ((-1) ** i) for i in range(40)]
        + seg(13.2, 15.0, 12) + seg(15.0, 16.4, 16)
    ),
    # momentum_breakout designed regime: a range with clustered swing
    # highs (a real resistance zone), then a breakout after warmup with
    # short volume spikes (see VOLUME_OVERRIDES).
    "range_breakout": (
        (seg(10.0, 10.25, 4) + seg(10.25, 10.0, 4)) * 9 + [10.25]
        + seg(10.25, 12.8, 15) + seg(12.8, 13.4, 10) + seg(13.4, 15.2, 15)
    ),
    # whipsaw stress fixture.
    "high_volatility": (
        seg(10.0, 11.6, 6) + seg(11.6, 9.6, 6)
        + seg(9.6, 11.8, 6) + seg(11.8, 9.4, 6)
    ) * 7 + seg(10.0, 11.0, 8),
}

#: Volume overrides (index -> volume) for the range_breakout fixture: short
#: spikes on the first three breakout bars so the relative-volume gate
#: (vol_ratio_min 1.5 vs the 20-bar average) genuinely opens.
RANGE_BREAKOUT_SPIKE_START = 73   # bars before the breakout leg begins
VOLUME_OVERRIDES: dict[str, dict[int, float]] = {
    "range_breakout": {
        RANGE_BREAKOUT_SPIKE_START: 600.0,
        RANGE_BREAKOUT_SPIKE_START + 1: 500.0,
        RANGE_BREAKOUT_SPIKE_START + 2: 400.0,
    },
}

SPEC = InstrumentSpec.model_validate({
    "symbol": "EURUSD", "asset_class": "forex", "base": "EUR", "quote": "USD",
    "contract_size": "100000", "tick_size": "0.00001", "pip_size": "0.0001",
    "lot_step": "0.01", "min_volume": "0.01", "max_volume": "100",
    "price_precision": 5, "volume_precision": 2, "account_currency": "USD",
    "quote_to_account_rate": None,
})


def main() -> None:
    rows: dict[str, dict[str, dict[str, object]]] = {}
    for regime_name, closes in REGIMES.items():
        series = validate_candles(
            candles_from(closes, VOLUME_OVERRIDES.get(regime_name))
        )
        structure = market_structure(series)
        trend = structure.get("trend", {}).get("state")
        print(f"\n=== {regime_name} (bars={series.count}, trend={trend}) ===")
        rows[regime_name] = {"_trend": trend}
        for kind in sorted(CATALOG):
            config = BacktestConfig(
                instrument=SPEC, strategy_kind=kind,
                initial_equity=Decimal("1000000"),
            )
            full = run_backtest(series, config)
            walk = run_walk_forward(series, config, folds=3)
            oos_trades = sum(f["trade_count"] for f in walk["results"])
            oos_pnl = sum(float(f["net_pnl_sum"]) for f in walk["results"])
            metrics = full["metrics"]
            row = {
                "trades": full["trade_count"],
                "net_pnl": round(
                    float(full["final_equity"])
                    - float(full["initial_equity"]), 2
                ),
                "win_rate": metrics.get("win_rate"),
                "expectancy": metrics.get("expectancy"),
                "profit_factor": metrics.get("profit_factor"),
                "oos_trades": oos_trades,
                "oos_pnl": round(oos_pnl, 2),
                "dd_pct": metrics.get("max_drawdown_pct"),
                "exposure_pct": (
                    metrics.get("exposure", {}).get("exposure_pct")
                ),
            }
            rows[regime_name][kind] = row
            print(f"{kind:22s} trades={row['trades']:3d} "
                  f"net={row['net_pnl']:10.2f} oos={row['oos_pnl']:10.2f} "
                  f"(oos_trades={row['oos_trades']:2d}) "
                  f"pf={row['profit_factor']}")
    with open("docs/m05-strategy-evidence.json", "w") as handle:
        json.dump(rows, handle, indent=2, sort_keys=True)
    print("\nevidence written to docs/m05-strategy-evidence.json")


if __name__ == "__main__":
    main()
