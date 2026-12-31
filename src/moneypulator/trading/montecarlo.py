"""Reproducible Monte Carlo analysis and Kelly criterion.

Both tools are assumption-sensitive projections, NOT measurements: bootstrap
resampling assumes the observed trade distribution is stationary and
representative; Kelly assumes known, constant win rate and payoff. Outputs
are labelled accordingly and are never used as default sizing inputs (see
``risk.sizing`` — percentage-of-equity sizing with hard caps).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal
from random import Random

from ..errors import InvalidInputError
from .units import D

_MIN_SAMPLES = 5
_MIN_ITERATIONS = 100
_MAX_ITERATIONS = 20_000


def bootstrap_equity(initial_equity: Decimal | float, pnls: Sequence[Decimal | float],
                      *, iterations: int = 2000, seed: int = 7,
                      percentiles: tuple[int, ...] = (5, 25, 50, 75, 95)) -> dict[str, object]:
    """Bootstrap-resample the observed trade sequence and compound each draw.

    Deterministic: the same ``seed`` and inputs always produce the same
    output. Returns percentile ladders of terminal equity and max drawdown
    plus the explicit assumptions the projection rests on.
    """
    if initial_equity <= 0:
        raise InvalidInputError(f"initial equity must be positive, got {initial_equity}")
    if len(pnls) < _MIN_SAMPLES:
        raise InvalidInputError(
            f"Monte Carlo bootstrap requires at least {_MIN_SAMPLES} trades, got {len(pnls)}"
        )
    if not _MIN_ITERATIONS <= iterations <= _MAX_ITERATIONS:
        raise InvalidInputError(
            f"iterations must be within {_MIN_ITERATIONS}..{_MAX_ITERATIONS}, got {iterations}"
        )
    if not 0 <= seed < 2**32:
        raise InvalidInputError(f"seed must be a 32-bit integer, got {seed}")

    trades = [D(p) for p in pnls]
    initial = D(initial_equity)
    rng = Random(seed)

    terminals: list[Decimal] = []
    drawdowns: list[float] = []
    ruined = 0
    for _ in range(iterations):
        equity = initial
        peak = initial
        max_dd = 0.0
        for pnl in rng.choices(trades, k=len(trades)):
            equity += pnl
            if equity <= 0:
                ruined += 1
                equity = Decimal(0)
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, float((peak - equity) / peak))
        terminals.append(equity)
        drawdowns.append(max_dd)

    def ladder(values: list[float]) -> dict[str, float]:
        ordered = sorted(values)
        out: dict[str, float] = {}
        for pct in percentiles:
            idx = min(len(ordered) - 1, max(0, int(math.ceil(pct / 100 * len(ordered))) - 1))
            key = f"p{pct}"
            out[key] = ordered[idx]
        return out

    return {
        "method": "bootstrap resampling with replacement, additive compounding",
        "iterations": iterations,
        "seed": seed,
        "trades_sampled": len(trades),
        "initial_equity": float(initial),
        "terminal_equity": ladder([float(v) for v in terminals]),
        "max_drawdown_pct": ladder(drawdowns),
        "median_terminal_equity": float(sorted(terminals)[len(terminals) // 2]),
        "ruin_iterations": ruined,
        "assumptions": [
            "observed trade P&L distribution is stationary and representative",
            "trades are independent (resampling with replacement)",
            "no costs beyond those already embedded in the supplied P&L series",
            "percentiles are order statistics of the resampled distribution",
        ],
    }


def kelly_fraction(win_rate: float, payoff_ratio: float, *,
                   cap: float = 0.25) -> dict[str, object]:
    """Full Kelly fraction f* = W - (1 - W)/R, capped and fractioned.

    The output is explicitly labelled assumption-sensitive and is NOT a
    default sizing instruction. ``cap`` bounds any recommended fraction
    (estimation error in W and R makes full Kelly aggressive).
    """
    if not 0.0 < win_rate < 1.0:
        raise InvalidInputError(f"win_rate must be within (0, 1), got {win_rate}")
    if payoff_ratio <= 0:
        raise InvalidInputError(f"payoff_ratio must be positive, got {payoff_ratio}")
    if not 0.0 < cap <= 1.0:
        raise InvalidInputError(f"cap must be within (0, 1], got {cap}")

    raw = win_rate - (1 - win_rate) / payoff_ratio
    positive_edge = raw > 0
    capped = min(raw, cap) if positive_edge else 0.0
    return {
        "full_kelly": raw,
        "positive_edge": positive_edge,
        "capped_kelly": capped,
        "fractions_of_capped": {
            "half": capped / 2,
            "third": capped / 3,
            "quarter": capped / 4,
        },
        "cap": cap,
        "assumptions": [
            "win_rate and payoff_ratio are known and constant (estimated in practice)",
            "trade outcomes are independent Bernoulli with fixed payoff ratio",
            "repeated fractional sizing compounds without ruin constraints",
        ],
        "warning": (
            "assumption-sensitive projection, not a measurement; never a default "
            "sizing instruction - use capped fractional values at most"
        ),
    }
