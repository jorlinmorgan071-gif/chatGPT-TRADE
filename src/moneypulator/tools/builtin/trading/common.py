"""Shared helpers for the trading-intelligence tools.

Decimal values are converted to floats at the JSON boundary (money-critical
exactness lives inside the engines; the boundary rounds are documented in
docs/trading-intelligence.md). Backtest trade records keep exact Decimal
strings.
"""

from __future__ import annotations

from decimal import Decimal

from ....common import utcnow
from ....errors import InvalidInputError
from ....trading.ta.ohlcv import Candle, CandleSeries, validate_candles


def series_from(candles: list[Candle], *, minimum: int = 2) -> CandleSeries:
    """Validate a caller-supplied candle list for computation."""
    return validate_candles(candles, minimum=minimum)


def closed_candles(series: CandleSeries) -> list[Candle]:
    return series.candles if series.last_complete else series.candles[:-1]


def window_payload(series: CandleSeries) -> dict[str, object]:
    candles = closed_candles(series)
    return {
        "closed_candles": len(candles),
        "first_opened_at": candles[0].opened_at.isoformat(),
        "last_opened_at": candles[-1].opened_at.isoformat(),
        "excluded_incomplete_last": not series.last_complete,
    }


def evaluated_at() -> str:
    return utcnow().isoformat(timespec="seconds")


def require_non_empty(values: list[float], label: str) -> None:
    if not values:
        raise InvalidInputError(f"{label} must not be empty")


def to_float(value: Decimal | float) -> float:
    return float(value)
