"""Backtest validation: IS/OOS split, walk-forward folds, sensitivity bounds."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.backtest.costs import CostModel
from moneypulator.trading.backtest.engine import BacktestConfig
from moneypulator.trading.backtest.validation import (
    run_sensitivity,
    run_split_validation,
    run_walk_forward,
    split_in_out_of_sample,
)
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import eurusd_spec

ZERO_COSTS = CostModel(spread=Decimal("0"), slippage=Decimal("0"),
                       commission_per_unit=Decimal("0"),
                       swap_per_unit_per_bar=Decimal("0"))


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float]) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = (prev + close) / 2
        out.append(Candle(opened_at=base + timedelta(hours=i),
                          open=round(opened, 10),
                          high=max(opened, close) + 0.05,
                          low=min(opened, close) - 0.05,
                          close=close, volume=100.0))
        prev = close
    return out


LONG_UP = (
    seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6) + seg(10.4, 11.5, 11)
    + seg(11.5, 11.0, 5) + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
    + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
    + seg(12.5, 13.5, 25) + seg(13.5, 13.2, 10) + seg(13.2, 14.2, 35)
)   # 141 candles


@pytest.fixture()
def eurusd() -> InstrumentSpec:
    return InstrumentSpec.model_validate(eurusd_spec())


@pytest.fixture()
def config(eurusd: InstrumentSpec) -> BacktestConfig:
    return BacktestConfig(
        instrument=eurusd,
        strategy_kind="trend_following",
        initial_equity=Decimal("1000000"),
        risk_pct=Decimal("0.01"),
        costs=ZERO_COSTS,
        data_source="unit-test candles",
    )


class TestSplit:
    def test_split_boundaries(self, eurusd):
        series = validate_candles(stair(LONG_UP))
        in_sample, oos = split_in_out_of_sample(series, in_sample_fraction=0.7)
        assert len(in_sample) + len(oos) == 141
        assert len(in_sample) == 98
        assert in_sample[-1].opened_at < oos[0].opened_at

    def test_fraction_bounds(self, eurusd):
        series = validate_candles(stair(LONG_UP))
        with pytest.raises(InvalidInputError):
            split_in_out_of_sample(series, in_sample_fraction=0.95)

    def test_split_validation_runs_both_segments(self, eurusd, config):
        series = validate_candles(stair(LONG_UP))
        result = run_split_validation(series, config, in_sample_fraction=0.7)
        assert result["in_sample"]["trade_count"] >= 1
        assert result["out_of_sample"]["trade_count"] == 0  # 43 bars < 65 min
        assert "no optimiser" in result["method"]
        assert result["overfit_warning"] is None or isinstance(
            result["overfit_warning"], str)
        assert result["segments"]["in_sample"]["closed_candles"] == 98


class TestWalkForward:
    def test_folds_cover_range_and_aggregate(self, eurusd, config):
        series = validate_candles(stair(LONG_UP))
        result = run_walk_forward(series, config, folds=3)
        assert result["folds"] == 3
        starts = [r["entry_from_index"] for r in result["results"]]
        assert starts == [65, 90, 115]
        for r in result["results"]:
            for trade in r["trades"]:
                assert r["entry_from_index"] <= int(trade["entry_index"]) \
                    <= r["entry_to_index"]
        aggregate = result["aggregate"]
        assert aggregate["folds_run"] == 3
        assert aggregate["expectancy_consistency"] in (None, "consistent", "mixed")
        assert any("starts flat" in lim for lim in result["limitations"])

    def test_fold_bounds_enforced(self, eurusd, config):
        series = validate_candles(stair(LONG_UP))
        with pytest.raises(InvalidInputError):
            run_walk_forward(series, config, folds=1)
        short = validate_candles(stair(LONG_UP[:60]))
        with pytest.raises(InvalidInputError):
            run_walk_forward(short, config, folds=3)


class TestSensitivity:
    def test_bounded_sweep(self, eurusd, config):
        series = validate_candles(stair(LONG_UP))
        result = run_sensitivity(series, config, [
            {"stop_atr": 1.5}, {"stop_atr": 3.0},
        ])
        assert len(result["runs"]) == 2
        assert result["runs"][0]["overrides"] == {"stop_atr": 1.5}
        for run in result["runs"]:
            assert "expectancy" in run and "final_equity" in run
        assert any("in-sample selection" in lim for lim in result["limitations"])

    def test_sweep_bounds(self, eurusd, config):
        series = validate_candles(stair(LONG_UP))
        with pytest.raises(InvalidInputError):
            run_sensitivity(series, config, [])
        with pytest.raises(InvalidInputError):
            run_sensitivity(series, config, [{"stop_atr": 1.0}] * 6)
