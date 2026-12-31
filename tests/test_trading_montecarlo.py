"""Monte Carlo bootstrap and Kelly criterion: reproducibility and honesty."""

from __future__ import annotations

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading import montecarlo

TRADES = [100.0, -50.0, 100.0, -50.0, 100.0, -50.0, 120.0, -30.0]


class TestBootstrap:
    def test_reproducible_with_same_seed(self):
        first = montecarlo.bootstrap_equity(10000, TRADES, iterations=500, seed=42)
        second = montecarlo.bootstrap_equity(10000, TRADES, iterations=500, seed=42)
        assert first == second

    def test_different_seed_differs(self):
        first = montecarlo.bootstrap_equity(10000, TRADES, iterations=500, seed=1)
        second = montecarlo.bootstrap_equity(10000, TRADES, iterations=500, seed=2)
        # Terminal equity is order-invariant under additive compounding;
        # the resampling order shows up in the drawdown distribution.
        assert first["max_drawdown_pct"]["p50"] != second["max_drawdown_pct"]["p50"]

    def test_output_shape_and_labels(self):
        result = montecarlo.bootstrap_equity(10000, TRADES, iterations=300, seed=7)
        assert result["iterations"] == 300
        assert result["trades_sampled"] == len(TRADES)
        assert set(result["terminal_equity"]) == {"p5", "p25", "p50", "p75", "p95"}
        assert "stationary" in result["assumptions"][0]
        assert result["method"].startswith("bootstrap")

    def test_percentiles_ordered(self):
        result = montecarlo.bootstrap_equity(10000, TRADES, iterations=300, seed=7)
        ladder = result["terminal_equity"]
        assert ladder["p5"] <= ladder["p25"] <= ladder["p50"] <= ladder["p95"]

    def test_too_few_trades_rejected(self):
        with pytest.raises(InvalidInputError):
            montecarlo.bootstrap_equity(10000, [1.0, 2.0], iterations=100, seed=1)

    def test_iteration_bounds_enforced(self):
        with pytest.raises(InvalidInputError):
            montecarlo.bootstrap_equity(10000, TRADES, iterations=10, seed=1)
        with pytest.raises(InvalidInputError):
            montecarlo.bootstrap_equity(10000, TRADES, iterations=99999, seed=1)

    def test_non_positive_equity_rejected(self):
        with pytest.raises(InvalidInputError):
            montecarlo.bootstrap_equity(0, TRADES, iterations=100, seed=1)


class TestKelly:
    def test_classic_kelly_value(self):
        result = montecarlo.kelly_fraction(0.55, 2.0)
        assert result["full_kelly"] == pytest.approx(0.325)
        assert result["positive_edge"] is True

    def test_cap_applied(self):
        result = montecarlo.kelly_fraction(0.55, 2.0, cap=0.25)
        assert result["capped_kelly"] == pytest.approx(0.25)
        assert result["fractions_of_capped"]["half"] == pytest.approx(0.125)

    def test_no_edge_reports_zero(self):
        result = montecarlo.kelly_fraction(0.30, 1.0)
        assert result["full_kelly"] == pytest.approx(-0.4)
        assert result["positive_edge"] is False
        assert result["capped_kelly"] == 0.0

    def test_warning_and_assumptions_present(self):
        result = montecarlo.kelly_fraction(0.55, 2.0)
        assert "never a default sizing instruction" in result["warning"]
        assert len(result["assumptions"]) >= 3

    def test_invalid_inputs_rejected(self):
        with pytest.raises(InvalidInputError):
            montecarlo.kelly_fraction(1.0, 2.0)   # win rate must be < 1
        with pytest.raises(InvalidInputError):
            montecarlo.kelly_fraction(0.5, 0.0)   # payoff must be > 0
        with pytest.raises(InvalidInputError):
            montecarlo.kelly_fraction(0.5, 2.0, cap=0.0)
