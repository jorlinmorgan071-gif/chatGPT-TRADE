"""Statistics: known values, minimum samples, undefined measures."""

from __future__ import annotations

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading import stats


class TestDescriptive:
    def test_mean_median(self):
        assert stats.mean([1.0, 2.0, 3.0]) == pytest.approx(2.0)
        assert stats.median([3.0, 1.0, 2.0]) == pytest.approx(2.0)
        assert stats.median([4.0, 1.0, 2.0, 3.0]) == pytest.approx(2.5)

    def test_variance_sample_ddof1(self):
        # Sample variance of [1,2,3] = 1.0.
        assert stats.variance([1.0, 2.0, 3.0]) == pytest.approx(1.0)

    def test_min_samples_enforced(self):
        for fn in (stats.variance,):
            with pytest.raises(InvalidInputError):
                fn([1.0])
        with pytest.raises(InvalidInputError):
            stats.mean([])
        with pytest.raises(InvalidInputError):
            stats.median([])

    def test_covariance_and_correlation(self):
        cov = stats.covariance([1.0, 2.0, 3.0], [2.0, 4.0, 6.0])
        assert cov == pytest.approx(2.0)
        assert stats.correlation([1.0, 2.0, 3.0], [2.0, 4.0, 6.0]) == pytest.approx(1.0)
        assert stats.correlation([1.0, 2.0, 3.0], [3.0, 2.0, 1.0]) == pytest.approx(-1.0)

    def test_correlation_length_mismatch(self):
        with pytest.raises(InvalidInputError):
            stats.correlation([1.0, 2.0], [1.0, 2.0, 3.0])

    def test_correlation_zero_variance_rejected(self):
        with pytest.raises(InvalidInputError):
            stats.correlation([1.0, 1.0, 1.0], [1.0, 2.0, 3.0])

    def test_regression(self):
        reg = stats.linear_regression([1.0, 3.0, 5.0])
        assert reg.slope == pytest.approx(2.0)
        assert reg.intercept == pytest.approx(1.0)
        assert reg.r_squared == pytest.approx(1.0)
        reg2 = stats.linear_regression([3.0, 1.0, 2.0])
        assert -0.01 <= reg2.r_squared <= 0.6  # noisy series, weak trend

    def test_non_finite_rejected(self):
        with pytest.raises(InvalidInputError):
            stats.mean([1.0, float("nan")])


class TestPerformance:
    def test_trade_statistics_known_values(self):
        pnls = [100.0, -50.0, 100.0, -50.0, 100.0]
        assert stats.win_rate(pnls) == pytest.approx(0.6)
        assert stats.avg_win(pnls) == pytest.approx(100.0)
        assert stats.avg_loss(pnls) == pytest.approx(-50.0)
        assert stats.payoff_ratio(pnls) == pytest.approx(2.0)
        assert stats.expectancy(pnls) == pytest.approx(40.0)
        assert stats.profit_factor(pnls) == pytest.approx(3.0)

    def test_profit_factor_without_losses_is_none(self):
        assert stats.profit_factor([10.0, 20.0]) is None
        assert stats.avg_loss([10.0, 20.0]) is None
        assert stats.avg_win([-5.0, -1.0]) is None

    def test_equity_curve_and_max_drawdown(self):
        curve = stats.equity_curve(1000.0, [100.0, -50.0, 100.0, -50.0, 100.0])
        assert curve == [1000.0, 1100.0, 1050.0, 1150.0, 1100.0, 1200.0]
        dd = stats.max_drawdown(curve)
        assert dd.absolute == pytest.approx(50.0)   # 50-unit dips (tie)
        # Max percentage DD uses the tighter peak: 1100 -> 1050 = 4.545%.
        assert dd.percentage == pytest.approx(50.0 / 1100.0)

    def test_max_drawdown_flat_curve(self):
        dd = stats.max_drawdown([100.0, 100.0, 100.0])
        assert dd.absolute == 0.0
        assert dd.percentage == 0.0

    def test_max_drawdown_ruinous_curve(self):
        dd = stats.max_drawdown([100.0, 40.0, 60.0, 20.0])
        assert dd.absolute == pytest.approx(80.0)
        assert dd.percentage == pytest.approx(0.8)

    def test_sharpe_per_period(self):
        returns = [0.10, 0.05, -0.02]
        expected = stats.mean(returns) / stats.std_dev(returns)
        assert stats.sharpe_ratio(returns) == pytest.approx(expected)

    def test_sharpe_annualisation(self):
        returns = [0.10, 0.05, -0.02]
        per_period = stats.sharpe_ratio(returns)
        annual = stats.sharpe_ratio(returns, periods_per_year=252)
        assert annual == pytest.approx(per_period * (252**0.5))

    def test_sharpe_zero_variance_is_none(self):
        assert stats.sharpe_ratio([0.01, 0.01, 0.01]) is None

    def test_sortino(self):
        returns = [0.10, 0.05, -0.02, -0.01]
        mean = stats.mean(returns)
        downside = [r for r in returns if r < 0]
        dd_dev = (sum(r * r for r in downside) / len(returns)) ** 0.5
        assert stats.sortino_ratio(returns) == pytest.approx(mean / dd_dev)

    def test_sortino_no_downside_is_none(self):
        assert stats.sortino_ratio([0.01, 0.02, 0.03]) is None

    def test_volatility_annualised(self):
        returns = [0.01, 0.02, -0.01]
        assert stats.volatility(returns, periods_per_year=252) == pytest.approx(
            stats.std_dev(returns) * (252**0.5)
        )

    def test_initial_equity_must_be_positive(self):
        with pytest.raises(InvalidInputError):
            stats.equity_curve(0.0, [1.0])
