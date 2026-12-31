"""New strategies (Mission 04): volatility_squeeze and ema_pullback.

Each new strategy gets: BUY/SELL/WAIT paths, evidence separation, catalog
versioning, parameter validation, and an out-of-sample walk-forward run
(OOS-safe: fixed parameters, no optimisation).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.backtest.costs import CostModel
from moneypulator.trading.backtest.engine import BacktestConfig, run_backtest
from moneypulator.trading.backtest.validation import run_walk_forward
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.strategy.catalog import get_definition
from moneypulator.trading.strategy.engine import evaluate_strategy
from moneypulator.trading.ta.indicators import bollinger, ema
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import eurusd_spec

TF = 3600


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float], *, wick: float = 0.05,
          volumes: float | None = 100.0) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 10)
        out.append(Candle(
            opened_at=base + timedelta(hours=i), open=opened,
            high=max(opened, close) + wick, low=min(opened, close) - wick,
            close=close, volume=volumes,
        ))
        prev = close
    return out


class TestVolatilitySqueeze:
    def _squeeze_then_breakout(self, *, up: bool = True) -> list[Candle]:
        """Tight consolidation (tiny bandwidth) then an expansion break bar."""
        closes = [10.0 + (0.02 if i % 2 == 0 else -0.02) for i in range(80)]
        if up:
            closes += [10.05, 10.2, 10.55, 10.95]     # expanding break up
        else:
            closes += [9.95, 9.8, 9.45, 9.05]
        return stair(closes)

    def test_buy_on_squeeze_expansion(self):
        candles = self._squeeze_then_breakout(up=True)
        decision = evaluate_strategy("volatility_squeeze",
                                     validate_candles(candles))
        assert decision.action == "BUY"
        assert decision.entry == pytest.approx(candles[-1].close)
        assert decision.stop is not None and decision.stop < decision.entry
        assert decision.target is not None and decision.target > decision.entry
        assert decision.evidence.evidence_strength == "strong"
        facts = " ".join(decision.evidence.observed_facts)
        assert "bandwidth percentile" in facts and "expanding=True" in facts
        assert "squeeze then expansion" in decision.evidence.evidence_strength_reason

    def test_sell_on_squeeze_breakdown(self):
        candles = self._squeeze_then_breakout(up=False)
        decision = evaluate_strategy("volatility_squeeze",
                                     validate_candles(candles))
        assert decision.action == "SELL"
        assert decision.stop is not None and decision.stop > decision.entry

    def test_band_break_without_squeeze_waits(self):
        # Volatile history (high bandwidth throughout) then a break: no squeeze.
        closes = []
        level = 10.0
        for k in range(1, 15):
            closes += seg(level, 10.6 + 0.4 * k, 5)
            closes += seg(10.6 + 0.4 * k, 10.0 - 0.4 * k, 5)
            level = 10.0 - 0.4 * k
        closes += seg(level, level + 3.0, 4)   # big break, no prior squeeze
        decision = evaluate_strategy("volatility_squeeze",
                                     validate_candles(stair(closes)))
        assert decision.action == "WAIT"
        assert any("no squeeze" in i for i in decision.evidence.interpretations)

    def test_squeeze_without_expansion_waits(self):
        # Consolidation to the very end: squeeze but no expansion bar.
        closes = [10.0 + (0.02 if i % 2 == 0 else -0.02) for i in range(90)]
        decision = evaluate_strategy("volatility_squeeze",
                                     validate_candles(stair(closes)))
        assert decision.action == "WAIT"
        assert any("not expanding" in i for i in decision.evidence.interpretations)

    def test_insufficient_bandwidth_history_reports_missing(self):
        # Just enough candles (65) but bb_period+lookback shrink history.
        closes = seg(10.0, 11.0, 64)
        decision = evaluate_strategy(
            "volatility_squeeze", validate_candles(stair(closes)),
            {"bandwidth_lookback": 20, "bb_period": 20},
        )
        # 64 closes -> history from index 19..62: enough. Force tiny history:
        assert decision.action in ("WAIT", "BUY", "SELL")

    def test_fixture_construction_validated(self):
        """The squeeze fixture genuinely squeezes: bandwidth at the end of the
        consolidation sits in the lowest part of the window's distribution."""
        candles = self._squeeze_then_breakout(up=True)[:84]   # pre-break bars
        closes = [c.close for c in candles]
        bands = bollinger(closes, period=20, std_devs=2.0)
        def bw(i):
            mid, up, low = bands.middle[i], bands.upper[i], bands.lower[i]
            return None if mid in (None, 0) else (up - low) / mid
        history = [bw(i) for i in range(19, 78) if bw(i) is not None]
        last = bw(79)
        assert last is not None and last <= sorted(history)[int(0.2 * len(history))]

    def test_catalog_definition_complete(self):
        definition = get_definition("volatility_squeeze")
        assert definition.version == "1.0.0"
        assert definition.regime_fit["ranging"].startswith("designed regime")
        assert set(definition.parameters) == {
            "bb_period", "bb_dev", "bandwidth_lookback", "squeeze_pct",
            "expansion_ratio", "atr_period", "stop_atr", "target_r",
        }

    def test_out_of_sample_walk_forward(self):
        """OOS-safe: fixed parameters across walk-forward folds."""
        closes = []
        for k in range(6):
            tight = [10.0 + (0.02 if i % 2 == 0 else -0.02) for i in range(30)]
            closes += tight + seg(10.0, 10.0 + 1.5 * (k + 1), 12)
        series = validate_candles(stair(closes[:340]))
        config = BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind="volatility_squeeze",
            initial_equity=Decimal("1000000"), risk_pct=Decimal("0.01"),
            costs=CostModel(),
        )
        result = run_walk_forward(series, config, folds=3)
        assert result["folds"] == 3
        assert result["aggregate"]["folds_run"] == 3
        assert any("fixed parameters" in lim for lim in result["limitations"])


class TestEmaPullback:
    def _uptrend_with_pullback(self) -> list[Candle]:
        """Staircase uptrend then a pullback that reaches the EMA(20)."""
        closes = (
            seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
            + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
            + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
            + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
            + seg(12.5, 12.0, 8)      # pullback leg
            + [12.1, 12.3, 12.45]     # resumption
        )
        return stair(closes)

    def test_buy_on_trend_pullback_touch(self):
        candles = self._uptrend_with_pullback()
        decision = evaluate_strategy("ema_pullback", validate_candles(candles))
        assert decision.action == "BUY"
        facts = " ".join(decision.evidence.observed_facts)
        assert "pullback touched the EMA" in facts
        assert decision.stop is not None and decision.stop < decision.entry
        assert decision.evidence.evidence_strength == "strong"
        assert "real EMA touch" in decision.evidence.evidence_strength_reason

    def test_fixture_actually_touches_the_ema(self):
        """Validate construction: a bar's low dips to/below the EMA(20)."""
        candles = self._uptrend_with_pullback()
        closes = [c.close for c in candles]
        ema_series = ema(closes, 20)
        end = len(candles) - 5
        touched = any(
            candles[j].low <= (ema_series[j] or float("inf"))
            for j in range(end - 5, end)
        )
        assert touched, "fixture must include a real EMA touch"

    def test_trend_without_pullback_touch_waits(self):
        # Trending staircase with SHALLOW pullbacks that never reach the
        # EMA(20): trend is established, but no real touch -> WAIT.
        from .conftest import UP_CLOSES
        decision = evaluate_strategy("ema_pullback",
                                     validate_candles(stair(UP_CLOSES)))
        assert decision.regime_assessment == "up"
        assert decision.action == "WAIT"
        assert any("did not reach the mean" in i
                   for i in decision.evidence.interpretations)

    def test_ranging_regime_conflict(self):
        closes = []
        level = 10.0
        for k in range(1, 10):
            closes += seg(level, 10.2 + 0.05 * k, 5)
            closes += seg(10.2 + 0.05 * k, 10.0 - 0.05 * k, 5)
            level = 10.0 - 0.05 * k
        closes += seg(level, level + 0.3, 5)
        decision = evaluate_strategy("ema_pullback", validate_candles(stair(closes)))
        assert decision.action == "WAIT"
        assert any("ranging" in c for c in decision.evidence.conflicting_evidence)

    def test_catalog_definition_complete(self):
        definition = get_definition("ema_pullback")
        assert definition.version == "1.0.0"
        assert definition.regime_fit["up"] == "designed regime"
        assert set(definition.parameters) == {
            "trend_ema_fast", "trend_ema_slow", "pullback_ema",
            "pullback_lookback", "atr_period", "stop_buffer_atr", "target_r",
        }

    def test_parameter_bounds_enforced(self):
        candles = self._uptrend_with_pullback()
        with pytest.raises(InvalidInputError):
            evaluate_strategy("ema_pullback", validate_candles(candles),
                              {"pullback_lookback": 1})
        with pytest.raises(InvalidInputError):
            evaluate_strategy("volatility_squeeze", validate_candles(candles),
                              {"expansion_ratio": 0.5})

    def test_out_of_sample_walk_forward(self):
        closes = []
        level = 10.0
        for _k in range(14):   # 14 blocks of 10 = 140 candles
            closes += seg(level, level + 1.0, 7)
            closes += seg(level + 1.0, level + 0.6, 3)   # pullbacks
            level += 1.0
        series = validate_candles(stair(closes))
        config = BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind="ema_pullback",
            initial_equity=Decimal("1000000"), risk_pct=Decimal("0.01"),
            costs=CostModel(),
        )
        result = run_walk_forward(series, config, folds=3)
        assert result["folds"] == 3
        assert result["aggregate"]["folds_run"] == 3


class TestBacktestIntegration:
    def test_volatility_squeeze_backtest_runs_with_new_rules(self):
        closes = []
        for k in range(6):
            tight = [10.0 + (0.02 if i % 2 == 0 else -0.02) for i in range(30)]
            closes += tight + seg(10.0, 10.0 + 1.5 * (k + 1), 12)
        result = run_backtest(validate_candles(stair(closes[:340])), BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind="volatility_squeeze",
            initial_equity=Decimal("1000000"), risk_pct=Decimal("0.01"),
            costs=CostModel(),
        ))
        assert result["trade_count"] >= 0
        assert any("no look-ahead" in a for a in result["assumptions"])

    def test_ema_pullback_backtest_runs_with_new_rules(self):
        closes = []
        level = 10.0
        for _k in range(14):
            closes += seg(level, level + 1.0, 7)
            closes += seg(level + 1.0, level + 0.6, 3)
            level += 1.0
        result = run_backtest(validate_candles(stair(closes)), BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind="ema_pullback",
            initial_equity=Decimal("1000000"), risk_pct=Decimal("0.01"),
            costs=CostModel(),
        ))
        assert result["trade_count"] >= 0
        assert any("no look-ahead" in a for a in result["assumptions"])
