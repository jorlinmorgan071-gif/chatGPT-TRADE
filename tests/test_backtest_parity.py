"""Fast-path parity: bit-identical decisions and backtest results.

The cached path must reproduce the reference engine exactly on deterministic
fixtures - per-prefix decision equality and full-run result equality.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from moneypulator.trading.backtest.costs import CostModel
from moneypulator.trading.backtest.engine import BacktestConfig, run_backtest
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.strategy.engine import evaluate_strategy
from moneypulator.trading.ta.ohlcv import Candle, validate_candles
from moneypulator.trading.ta.structure import precompute_structure

from .conftest import eurusd_spec

KINDS = ["trend_following", "mean_reversion", "momentum_breakout", "breakout_retest"]


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float]) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 10)
        out.append(Candle(
            opened_at=base + timedelta(hours=i),
            open=opened, high=max(opened, close) + 0.05,
            low=min(opened, close) - 0.05, close=close, volume=100.0,
        ))
        prev = close
    return out


UP = (seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6) + seg(10.4, 11.5, 11)
      + seg(11.5, 11.0, 5) + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
      + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5))
DOWN = [22.0 - c for c in UP]
RANGE = []
level = 10.0
for k in range(1, 9):
    RANGE += seg(level, 10.2 + 0.05 * k, 5)
    RANGE += seg(10.2 + 0.05 * k, 10.0 - 0.05 * k, 5)
    level = 10.0 - 0.05 * k
RANGE += seg(level, level + 0.3, 5)
CRASH = UP + seg(12.5, 8.0, 10)

FIXTURES = {"uptrend": UP, "downtrend": DOWN, "ranging": RANGE, "crash": CRASH}


class TestPerPrefixDecisionParity:
    """The strongest guarantee: every prefix decision is bit-identical."""

    @pytest.mark.parametrize("name,fixture", sorted(FIXTURES.items()))
    @pytest.mark.parametrize("kind", KINDS)
    def test_every_prefix_decision_identical(self, name, fixture, kind):
        candles = stair(fixture)
        closed = candles
        precomputed = precompute_structure(closed)
        for j in range(64, len(closed)):
            series = validate_candles(candles[: j + 1])
            reference = evaluate_strategy(kind, series)
            fast = evaluate_strategy(kind, series, _structure_precomputed=precomputed)
            assert fast.model_dump() == reference.model_dump(), (
                f"fast-path divergence at prefix {j} for {kind} on {name}"
            )


class TestFullRunParity:
    def _config(self, kind: str, **overrides) -> BacktestConfig:
        return BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind=kind,
            initial_equity=Decimal("1000000"),
            risk_pct=Decimal("0.01"),
            costs=CostModel(),
            **overrides,
        )

    @pytest.mark.parametrize("name,fixture", sorted(FIXTURES.items()))
    @pytest.mark.parametrize("kind", KINDS)
    def test_backtest_results_identical(self, name, fixture, kind):
        series = validate_candles(stair(fixture))
        reference = run_backtest(series, self._config(kind, fast_path=False))
        fast = run_backtest(series, self._config(kind, fast_path=True))
        # The execution section is the only intentional difference.
        reference.pop("execution")
        fast.pop("execution")
        assert fast == reference, f"full-run divergence for {kind} on {name}"

    def test_parity_with_costs_and_overrides(self):
        series = validate_candles(stair(CRASH))
        costs = CostModel(
            spread=Decimal("0.0002"), slippage=Decimal("0.00001"),
            commission_per_unit=Decimal("0.7"), swap_per_unit_per_bar=Decimal("0.05"),
            spread_atr_fraction=Decimal("0.01"), slippage_atr_fraction=Decimal("0.005"),
        )
        base = {
            "instrument": InstrumentSpec.model_validate(eurusd_spec()),
            "initial_equity": Decimal("1000000"),
            "risk_pct": Decimal("0.01"),
            "costs": costs,
            "strategy_overrides": {"stop_atr": 3.0},
        }
        reference = run_backtest(series, BacktestConfig(
            strategy_kind="trend_following", fast_path=False, **base))
        fast = run_backtest(series, BacktestConfig(
            strategy_kind="trend_following", fast_path=True, **base))
        reference.pop("execution")
        fast.pop("execution")
        assert fast == reference

    def test_fast_path_execution_metadata_honest(self):
        series = validate_candles(stair(UP))
        fast = run_backtest(series, self._config("trend_following", fast_path=True))
        assert fast["execution"]["fast_path"] is True
        assert "parity-tested" in fast["execution"]["fast_path_note"]
        reference = run_backtest(series, self._config("trend_following", fast_path=False))
        assert reference["execution"]["fast_path"] is False
        assert "O(n^2)" in reference["execution"]["fast_path_note"]


class TestRegimeSplits:
    def _config(self, kind: str) -> BacktestConfig:
        return BacktestConfig(
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            strategy_kind=kind,
            initial_equity=Decimal("1000000"),
            risk_pct=Decimal("0.01"),
            costs=CostModel(),
        )

    def test_regime_splits_present_with_warnings(self):
        series = validate_candles(stair(UP))
        result = run_backtest(series, self._config("trend_following"))
        splits = result["regime_splits"]
        assert isinstance(splits, dict)
        assert all("sample_warning" in bucket for bucket in splits.values())
        for bucket in splits.values():
            assert bucket["trades"] >= 1
            assert bucket["sample_warning"] is not None  # few trades -> warning
        for trade in result["trades"]:
            assert trade["regime_at_entry"] in splits

    def test_cost_model_visible(self):
        series = validate_candles(stair(UP))
        result = run_backtest(series, self._config("trend_following"))
        detail = result["cost_model"]
        assert detail["spread_fixed"] == "0"
        assert "fixed costs only" in detail["atr_used"]
        assert "commission_per_unit" in detail
