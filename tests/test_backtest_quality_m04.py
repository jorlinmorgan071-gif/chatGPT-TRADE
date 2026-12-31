"""Backtest quality extensions (Mission 04): duration, exposure,
distribution, cost stress, per-fold benchmarks."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.backtest.costs import CostModel
from moneypulator.trading.backtest.engine import (
    BacktestConfig,
    _drawdown_duration,
    _trade_distribution,
    run_backtest,
)
from moneypulator.trading.backtest.validation import run_cost_stress, run_walk_forward
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import UP_CLOSES, eurusd_spec


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float]) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 10)
        out.append(Candle(
            opened_at=base + timedelta(hours=i), open=opened,
            high=max(opened, close) + 0.05, low=min(opened, close) - 0.05,
            close=close, volume=100.0,
        ))
        prev = close
    return out


def config(kind: str = "trend_following", **overrides) -> BacktestConfig:
    defaults = dict(
        instrument=InstrumentSpec.model_validate(eurusd_spec()),
        strategy_kind=kind,
        initial_equity=Decimal("1000000"),
        risk_pct=Decimal("0.01"),
        costs=CostModel(),
    )
    defaults.update(overrides)
    return BacktestConfig(**defaults)


class TestDrawdownDuration:
    def test_flat_curve_zero_duration(self):
        assert _drawdown_duration([100.0, 100.0, 100.0])["longest_bars"] == 0

    def test_longest_consecutive_stretch(self):
        # Peak 100; 2 bars down; recover; 4 bars down (longest).
        curve = [100.0, 99.0, 98.0, 100.0, 99.5, 99.0, 98.5, 98.0, 100.0]
        result = _drawdown_duration(curve)
        assert result["longest_bars"] == 4
        assert result["currently_in_drawdown"] is False
        assert result["current_bars"] == 0

    def test_currently_in_drawdown(self):
        result = _drawdown_duration([100.0, 110.0, 105.0, 103.0])
        assert result["currently_in_drawdown"] is True
        assert result["current_bars"] == 2

    def test_note_mentions_timeframe_conversion(self):
        assert "timeframe" in _drawdown_duration([1.0, 2.0])["note"] or \
            _drawdown_duration([1.0, 2.0])["note"] is None


class TestTradeDistribution:
    def test_quartiles_and_counts(self):
        pnls = [10.0, -5.0, 20.0, -10.0, 0.0, 15.0]
        dist = _trade_distribution(pnls)
        assert dist["count"] == 6
        assert dist["wins"] == 3
        assert dist["losses"] == 2
        assert dist["breakeven"] == 1
        assert dist["min"] == -10.0
        assert dist["max"] == 20.0
        ordered = sorted(pnls)
        assert dist["median"] == ordered[2]  # -5.0


class TestExposureAndMetricsInResults:
    def test_exposure_present_and_bounded(self):
        series = validate_candles(stair(UP_CLOSES + seg(12.5, 8.0, 10)))
        result = run_backtest(series, config())
        metrics = result["metrics"]
        exposure = metrics["exposure"]
        assert 0.0 <= exposure["exposure_pct"] <= 1.0
        assert exposure["position_bars"] <= exposure["total_bars"]
        assert exposure["note"].startswith("fraction of bars")
        assert "longest_bars" in metrics["drawdown_duration"]
        assert "trade_distribution" in metrics
        assert metrics["trade_distribution"]["count"] == metrics["trade_count"]

    def test_no_trades_metrics_exposure_zero(self):
        closes = []
        level = 10.0
        for k in range(1, 9):
            closes += seg(level, 10.2 + 0.05 * k, 5)
            closes += seg(10.2 + 0.05 * k, 10.0 - 0.05 * k, 5)
            level = 10.0 - 0.05 * k
        result = run_backtest(validate_candles(stair(closes)), config())
        assert result["metrics"]["exposure"]["position_bars"] == 0
        assert result["metrics"]["exposure"]["exposure_pct"] == 0.0
        assert "statistics undefined" in result["metrics"]["note"]
        # Duration still defined over the (flat) equity curve.
        assert result["metrics"]["drawdown_duration"]["longest_bars"] == 0


class TestCostStress:
    def _series(self):
        return validate_candles(stair(UP_CLOSES + seg(12.5, 8.0, 10)))

    def test_stress_runs_and_method_label(self):
        result = run_cost_stress(self._series(), config(), [
            {"spread": "0.0002"},
            {"spread": "0.0004", "slippage": "0.0002"},
        ])
        assert len(result["runs"]) == 2
        assert result["runs"][0]["costs"]["spread"] == "0.0002"
        assert "not optimisation" in result["method"]
        assert any("hypothetical" in lim for lim in result["limitations"])
        for run in result["runs"]:
            assert run["trade_count"] >= 1
            assert "expectancy" in run

    def test_higher_costs_reduce_net_pnl(self):
        result = run_cost_stress(self._series(), config(), [
            {"spread": "0"}, {"spread": "0.001"},
        ])
        cheap = result["runs"][0]["net_pnl_total"]
        expensive = result["runs"][1]["net_pnl_total"]
        assert expensive <= cheap

    def test_unknown_cost_field_rejected(self):
        with pytest.raises(InvalidInputError) as err:
            run_cost_stress(self._series(), config(), [{"spread": "0", "bogus": 1}])
        assert "valid_fields" in str(err.value.details)

    def test_scenario_bounds(self):
        with pytest.raises(InvalidInputError):
            run_cost_stress(self._series(), config(), [])
        with pytest.raises(InvalidInputError):
            run_cost_stress(self._series(), config(), [{"spread": "0"}] * 6)

    def test_base_costs_reported(self):
        base = CostModel(spread=Decimal("0.0001"))
        result = run_cost_stress(self._series(), config(costs=base), [{"spread": "0.0003"}])
        assert result["base_costs"]["spread"] == "0.0001"


class TestFoldBenchmarks:
    def test_each_fold_carries_buy_hold_benchmark(self):
        closes = UP_CLOSES + UP_CLOSES[:40] + UP_CLOSES[:30]
        series = validate_candles(stair(closes))
        result = run_walk_forward(series, config(), folds=3)
        closed = series.candles if series.last_complete else series.candles[:-1]
        for fold in result["results"]:
            start, end = fold["entry_from_index"], fold["entry_to_index"]
            expected = closed[end].close / closed[start].close - 1
            assert fold["benchmark_buy_hold_pct"] == pytest.approx(expected)
