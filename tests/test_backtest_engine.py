"""Backtest engine: execution semantics, costs, honesty, no look-ahead."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.backtest.costs import CostModel
from moneypulator.trading.backtest.engine import BacktestConfig, run_backtest
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import eurusd_spec

ZERO_COSTS = CostModel(spread=Decimal("0"), slippage=Decimal("0"),
                       commission_per_unit=Decimal("0"),
                       swap_per_unit_per_bar=Decimal("0"))


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float], *, wick: float = 0.05,
          volumes: float | None = 100.0) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = (prev + close) / 2
        out.append(Candle(opened_at=base + timedelta(hours=i),
                          open=round(opened, 10),
                          high=max(opened, close) + wick,
                          low=min(opened, close) - wick,
                          close=close, volume=volumes))
        prev = close
    return out


def expanding_osc(cycles: int, bars: int = 5, step: float = 0.05) -> list[float]:
    out: list[float] = []
    level = 10.0
    for k in range(1, cycles + 1):
        high = 10.2 + step * k
        low = 10.0 - step * k
        out += seg(level, high, bars)
        out += seg(high, low, bars)
        level = low
    return out


UP_STAIRCASE = (
    seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
    + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
    + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
    + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
)


@pytest.fixture()
def eurusd() -> InstrumentSpec:
    return InstrumentSpec.model_validate(eurusd_spec())


def config(kind: str = "trend_following", *, instrument: InstrumentSpec,
           equity: str = "1000000", risk: str = "0.01",
           costs: CostModel = ZERO_COSTS, entry_from: int = 0,
           overrides: dict | None = None) -> BacktestConfig:
    return BacktestConfig(
        instrument=instrument,
        strategy_kind=kind,
        strategy_overrides=overrides,
        initial_equity=Decimal(equity),
        risk_pct=Decimal(risk),
        costs=costs,
        entry_from_index=entry_from,
        data_source="unit-test candles",
    )


class TestExecutionSemantics:
    def test_entry_fills_at_next_open_and_marks_end_of_data(self, eurusd):
        candles = stair(UP_STAIRCASE)
        result = run_backtest(validate_candles(candles), config(instrument=eurusd))
        assert result["trade_count"] >= 1
        trade = result["trades"][0]
        # First eligible decision is at bar 64 (65 closed candles required);
        # the fill must be at the NEXT bar's open - never the decision close.
        assert trade["entry_index"] >= 65
        assert float(trade["entry_price"]) == pytest.approx(
            candles[int(trade["entry_index"])].open
        )
        assert trade["exit_reason"] == "end_of_data"
        assert float(trade["exit_price"]) == pytest.approx(candles[-1].close)

    def test_decision_bar_close_is_not_the_fill(self, eurusd):
        candles = stair(UP_STAIRCASE)
        result = run_backtest(validate_candles(candles), config(instrument=eurusd))
        trade = result["trades"][0]
        decision_bar = int(trade["entry_index"]) - 1
        assert float(trade["entry_price"]) != pytest.approx(candles[decision_bar].close)

    def test_no_lookahead_future_mutation_leaves_closed_trades(self, eurusd):
        closes = UP_STAIRCASE + seg(12.5, 8.0, 10)   # crash stops the long out
        candles_a = stair(closes)
        result_a = run_backtest(validate_candles(candles_a), config(instrument=eurusd))
        early = [t for t in result_a["trades"] if int(t["exit_index"]) < 75]
        assert early, "construction must produce a trade closed before the mutation"

        candles_b = stair(closes)
        for c in candles_b[75:]:
            c.open *= 1.5
            c.high *= 1.5
            c.low *= 1.5
            c.close *= 1.5
        result_b = run_backtest(validate_candles(candles_b), config(instrument=eurusd))
        b_early = [t for t in result_b["trades"] if int(t["exit_index"]) < 75]
        assert b_early == early
        marks = 76
        assert result_a["equity_curve"][:marks] == result_b["equity_curve"][:marks]

    def test_deterministic(self, eurusd):
        series = validate_candles(stair(UP_STAIRCASE + seg(12.5, 8.0, 10)))
        first = run_backtest(series, config(instrument=eurusd))
        second = run_backtest(series, config(instrument=eurusd))
        assert first == second


class TestStopsTargetsGaps:
    def _mr_series(self, *, wide_candle_open: float) -> list[Candle]:
        closes = expanding_osc(8) + [6.8]
        candles = stair(closes)
        candles.append(Candle(
            opened_at=candles[-1].opened_at + timedelta(hours=1),
            open=wide_candle_open, high=10.5, low=3.0, close=9.5, volume=100.0,
        ))
        return candles

    def test_pessimistic_stop_before_target(self, eurusd):
        candles = self._mr_series(wide_candle_open=6.75)
        result = run_backtest(validate_candles(candles), config("mean_reversion",
                                                                instrument=eurusd))
        assert result["trade_count"] == 1
        trade = result["trades"][0]
        # The wide bar touches BOTH the stop and the target; stop fills first.
        assert trade["exit_reason"] == "stop"
        assert float(trade["exit_price"]) == pytest.approx(float(trade["stop"]))

    def test_gap_through_stop_fills_at_open(self, eurusd):
        candles = self._mr_series(wide_candle_open=5.0)   # opens below the stop
        result = run_backtest(validate_candles(candles), config("mean_reversion",
                                                                instrument=eurusd))
        trade = result["trades"][0]
        assert trade["exit_reason"] == "stop"
        assert float(trade["exit_price"]) == pytest.approx(5.0)

    def test_stop_exit_on_crash(self, eurusd):
        candles = stair(UP_STAIRCASE + seg(12.5, 8.0, 10))
        result = run_backtest(validate_candles(candles), config(instrument=eurusd))
        assert any(t["exit_reason"] == "stop" for t in result["trades"])

    def test_target_exit_mean_reversion(self, eurusd):
        # Oscillation, crash (BUY), then recovery through the middle band.
        closes = expanding_osc(8) + [6.8] + [7.6, 8.6, 9.6, 10.4]
        result = run_backtest(validate_candles(stair(closes)),
                              config("mean_reversion", instrument=eurusd))
        assert any(t["exit_reason"] == "target" for t in result["trades"])


class TestCostsAndSizing:
    def test_cost_decomposition_single_trade(self, eurusd):
        costs = CostModel(spread=Decimal("0.0002"), slippage=Decimal("0.00001"),
                          commission_per_unit=Decimal("0.7"),
                          swap_per_unit_per_bar=Decimal("0.05"))
        candles = stair(UP_STAIRCASE)
        result = run_backtest(validate_candles(candles),
                              config(instrument=eurusd, costs=costs))
        trade = result["trades"][0]
        entry_index = int(trade["entry_index"])
        expected_entry = Decimal(str(candles[entry_index].open)) \
            + Decimal("0.0001") + Decimal("0.00001")
        assert Decimal(trade["entry_price"]) == expected_entry
        volume = Decimal(trade["volume"])
        assert Decimal(trade["commission"]) == volume * Decimal("0.7") * 2
        assert Decimal(trade["swap"]) == volume * Decimal("0.05") * int(trade["bars_held"])
        expected_spread = Decimal("0.0002") * Decimal(100000) * volume
        expected_slip = Decimal("0.00001") * 2 * Decimal(100000) * volume
        assert Decimal(trade["spread_slippage_cost"]) == expected_spread + expected_slip
        gross = Decimal(trade["gross_pnl"])
        net = gross - Decimal(trade["commission"]) - Decimal(trade["swap"]) \
            - Decimal(trade["spread_slippage_cost"])
        assert Decimal(trade["net_pnl"]) == net
        assert Decimal(result["final_equity"]) == Decimal(result["initial_equity"]) + net

    def test_infeasible_risk_budget_rejects_orders(self, eurusd):
        candles = stair(UP_STAIRCASE)
        result = run_backtest(validate_candles(candles),
                              config(instrument=eurusd, equity="100"))
        assert result["trade_count"] == 0
        assert result["rejected_orders"], "expected at least one rejected order"
        # The audit fix changed the reason to the more precise form; both
        # honest rejections (zero-volume / below-minimum) are valid outcomes.
        assert any(
            "minimum" in r["reason"] or "positive" in r["reason"]
            for r in result["rejected_orders"]
        )

    def test_wait_series_produces_no_trades(self, eurusd):
        candles = stair(expanding_osc(8) + seg(9.65, 10.3, 5))
        result = run_backtest(validate_candles(candles), config(instrument=eurusd))
        assert result["trade_count"] == 0
        assert "no closed trades" in result["metrics"]["note"]
        assert result["benchmark_buy_hold_pct"] == pytest.approx(
            candles[-1].close / candles[0].close - 1
        )

    def test_signal_exit_and_reversal(self, eurusd):
        # Sustained decline: flips EMA/structure/momentum while the WIDE stop
        # (stop_atr=10) is never reached, so the exit reason is the signal.
        decline = (
            seg(12.5, 11.8, 15) + seg(11.8, 11.9, 5) + seg(11.9, 11.6, 10)
            + seg(11.6, 11.7, 5) + seg(11.7, 11.4, 10)
        )
        candles = stair(UP_STAIRCASE + decline)
        result = run_backtest(validate_candles(candles), config(
            instrument=eurusd, overrides={"stop_atr": 10.0}
        ))
        reasons = {t["exit_reason"] for t in result["trades"]}
        directions = {t["direction"] for t in result["trades"]}
        assert "signal" in reasons
        assert "short" in directions
        # The reversal short enters at the bar after the long exits.
        short = next(t for t in result["trades"] if t["direction"] == "short")
        exited = next(t for t in result["trades"] if t["exit_reason"] == "signal")
        assert int(short["entry_index"]) == int(exited["exit_index"])

    def test_equity_curve_length_and_config_echo(self, eurusd):
        candles = stair(UP_STAIRCASE)
        series = validate_candles(candles)
        result = run_backtest(series, config(instrument=eurusd))
        assert len(result["equity_curve"]) == len(candles) + 1
        assert result["strategy"]["kind"] == "trend_following"
        assert result["data_source"] == "unit-test candles"
        assert len(result["assumptions"]) >= 6
        assert len(result["limitations"]) >= 3

    def test_invalid_config_rejected(self, eurusd):
        series = validate_candles(stair(UP_STAIRCASE))
        with pytest.raises(InvalidInputError):
            run_backtest(series, config(instrument=eurusd, equity="0"))
        with pytest.raises(InvalidInputError):
            run_backtest(series, config(instrument=eurusd, risk="1.5"))


class TestMetrics:
    def test_metrics_present_for_trades(self, eurusd):
        closes = UP_STAIRCASE + seg(12.5, 8.0, 10) + seg(8.0, 9.5, 20)
        result = run_backtest(validate_candles(stair(closes)),
                              config(instrument=eurusd))
        metrics = result["metrics"]
        for key in ("win_rate", "expectancy", "profit_factor", "max_drawdown_pct"):
            assert key in metrics
        assert "sharpe_note" in metrics
