"""Descriptive and performance statistics over trade/equity series.

Float-based by design (documented precision policy): these are statistical
aggregates, not boundary money values. Every function states its minimum
sample requirement and raises ``InvalidInputError`` on series that cannot
support the measure — no silent NaN, no fabricated averages.

Annualisation: Sharpe/Sortino accept ``periods_per_year`` (e.g. 12 for
monthly, 252 for daily equity, or an estimated trades-per-year for
trade-level series). Without it the ratio is per-period and reported as
such — the caller must not present a per-period ratio as annualised.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..errors import InvalidInputError


def _require(values: list[float], minimum: int, label: str) -> None:
    if len(values) < minimum:
        raise InvalidInputError(
            f"{label} requires at least {minimum} observation(s), got {len(values)}"
        )
    if not all(math.isfinite(v) for v in values):
        raise InvalidInputError(f"{label}: series contains non-finite values")


# --------------------------------------------------------------------------- #
# Descriptive statistics
# --------------------------------------------------------------------------- #


def mean(values: list[float]) -> float:
    _require(values, 1, "mean")
    return sum(values) / len(values)


def median(values: list[float]) -> float:
    _require(values, 1, "median")
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def variance(values: list[float]) -> float:
    """Sample variance (ddof=1)."""
    _require(values, 2, "variance")
    m = mean(values)
    return sum((v - m) ** 2 for v in values) / (len(values) - 1)


def std_dev(values: list[float]) -> float:
    return math.sqrt(variance(values))


def covariance(xs: list[float], ys: list[float]) -> float:
    """Sample covariance (ddof=1); series must be equally long."""
    _require(xs, 2, "covariance")
    if len(xs) != len(ys):
        raise InvalidInputError(
            f"covariance series must be equal length, got {len(xs)} and {len(ys)}"
        )
    mx, my = mean(xs), mean(ys)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / (len(xs) - 1)


def correlation(xs: list[float], ys: list[float]) -> float:
    """Pearson correlation in [-1, 1]; undefined (rejected) for zero variance."""
    _require(xs, 2, "correlation")
    if len(xs) != len(ys):
        raise InvalidInputError(
            f"correlation series must be equal length, got {len(xs)} and {len(ys)}"
        )
    sx, sy = std_dev(xs), std_dev(ys)
    if sx == 0 or sy == 0:
        raise InvalidInputError("correlation undefined: one series has zero variance")
    return covariance(xs, ys) / (sx * sy)


@dataclass(frozen=True)
class RegressionResult:
    slope: float
    intercept: float
    r_squared: float


def linear_regression(ys: list[float]) -> RegressionResult:
    """Ordinary least squares of ys on x = 0..n-1 (trend of a series)."""
    _require(ys, 2, "linear regression")
    n = len(ys)
    xs = list(range(n))
    mx = (n - 1) / 2
    my = mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    if sxx == 0:
        raise InvalidInputError("linear regression requires at least two x positions")
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys, strict=True))
    r_squared = 0.0 if ss_tot == 0 else 1 - ss_res / ss_tot
    return RegressionResult(slope=slope, intercept=intercept, r_squared=r_squared)


# --------------------------------------------------------------------------- #
# Performance statistics (trade-level)
# --------------------------------------------------------------------------- #


def win_rate(pnls: list[float]) -> float:
    _require(pnls, 1, "win rate")
    wins = sum(1 for p in pnls if p > 0)
    return wins / len(pnls)


def avg_win(pnls: list[float]) -> float | None:
    """Mean of winning trades; ``None`` when there are no winners."""
    wins = [p for p in pnls if p > 0]
    return sum(wins) / len(wins) if wins else None


def avg_loss(pnls: list[float]) -> float | None:
    """Mean of losing trades (negative); ``None`` when there are no losers."""
    losses = [p for p in pnls if p < 0]
    return sum(losses) / len(losses) if losses else None


def payoff_ratio(pnls: list[float]) -> float | None:
    """|avg win| / |avg loss|; ``None`` unless both sides exist."""
    win, loss = avg_win(pnls), avg_loss(pnls)
    if win is None or loss is None or loss == 0:
        return None
    return abs(win) / abs(loss)


def expectancy(pnls: list[float]) -> float:
    """Mean P&L per trade (arithmetic edge)."""
    return mean(pnls)


def profit_factor(pnls: list[float]) -> float | None:
    """Gross profit / gross loss; ``None`` when there are no losing trades
    (infinity is not reportable as a number — callers surface the reason)."""
    _require(pnls, 1, "profit factor")
    gross_win = sum(p for p in pnls if p > 0)
    gross_loss = sum(-p for p in pnls if p < 0)
    if gross_loss == 0:
        return None
    return gross_win / gross_loss


def equity_curve(initial: float, pnls: list[float]) -> list[float]:
    """Additive equity path: ``len(pnls) + 1`` points including initial."""
    if initial <= 0:
        raise InvalidInputError(f"initial equity must be positive, got {initial}")
    path = [initial]
    equity = initial
    for p in pnls:
        equity += p
        path.append(equity)
    return path


@dataclass(frozen=True)
class DrawdownResult:
    absolute: float
    percentage: float


def max_drawdown(equity: list[float]) -> DrawdownResult:
    """Largest peak-to-trough decline of an equity curve (money and %).

    Requires at least two points; a curve that never declines reports 0/0%.
    """
    _require(equity, 2, "max drawdown")
    peak = equity[0]
    peak_abs_dd = 0.0
    peak_pct_dd = 0.0
    for value in equity[1:]:
        peak = max(peak, value)
        drop = peak - value
        if drop > peak_abs_dd:
            peak_abs_dd = drop
            peak_pct_dd = drop / peak if peak > 0 else 0.0
    return DrawdownResult(absolute=peak_abs_dd, percentage=peak_pct_dd)


def sharpe_ratio(returns: list[float], risk_free: float = 0.0,
                 periods_per_year: int | None = None) -> float | None:
    """(mean - rf) / std of returns.

    ``None`` when the standard deviation is zero (ratio undefined).
    ``periods_per_year`` > 0 annualises via sqrt(N); omitted = per-period.
    """
    _require(returns, 2, "Sharpe ratio")
    excess = [r - risk_free for r in returns]
    sd = std_dev(excess)
    if sd == 0:
        return None
    ratio = mean(excess) / sd
    if periods_per_year is not None and periods_per_year > 0:
        ratio *= math.sqrt(periods_per_year)
    return ratio


def sortino_ratio(returns: list[float], target: float = 0.0,
                 periods_per_year: int | None = None) -> float | None:
    """(mean - target) / downside deviation (below-target semi-deviation).

    ``None`` when there is no downside deviation (no losses below target —
    the denominator is zero) or the mean is below target with no observations
    to measure it.
    """
    _require(returns, 2, "Sortino ratio")
    downside = [r - target for r in returns if r < target]
    if not downside:
        return None
    downside_dev = math.sqrt(sum(d * d for d in downside) / len(returns))
    if downside_dev == 0:
        return None
    ratio = (mean(returns) - target) / downside_dev
    if periods_per_year is not None and periods_per_year > 0:
        ratio *= math.sqrt(periods_per_year)
    return ratio


def volatility(returns: list[float], periods_per_year: int | None = None) -> float:
    """Standard deviation of returns, optionally annualised by sqrt(N)."""
    sd = std_dev(returns)
    if periods_per_year is not None and periods_per_year > 0:
        return sd * math.sqrt(periods_per_year)
    return sd
