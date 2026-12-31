"""Standard technical indicators: causal, lookback-enforced, documented.

All indicators are computed strictly from PAST data (values at index i use
inputs up to and including i); appending future candles can never change
past values. Warmup positions are ``None`` so partial results are explicit,
never zero-filled. Definitions follow the common conventions (Wilder
smoothing for RSI/ATR, SMA-seeded EMA, population standard deviation for
Bollinger) and are pinned by tests.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...errors import InvalidInputError
from .ohlcv import Candle


def _require_period(period: int, minimum: int = 1) -> None:
    if period < minimum:
        raise InvalidInputError(f"period must be >= {minimum}, got {period}")


def sma(closes: list[float], period: int) -> list[float | None]:
    """Simple moving average; defined from index ``period - 1``."""
    _require_period(period, 1)
    if len(closes) < period:
        raise InvalidInputError(
            f"SMA({period}) requires at least {period} closes, got {len(closes)}"
        )
    out: list[float | None] = [None] * (period - 1)
    running = sum(closes[:period])
    out.append(running / period)
    for i in range(period, len(closes)):
        running += closes[i] - closes[i - period]
        out.append(running / period)
    return out


def ema(closes: list[float], period: int) -> list[float | None]:
    """Exponential moving average, seeded with the SMA of the first window."""
    _require_period(period, 1)
    if len(closes) < period:
        raise InvalidInputError(
            f"EMA({period}) requires at least {period} closes, got {len(closes)}"
        )
    out: list[float | None] = [None] * (period - 1)
    alpha = 2.0 / (period + 1)
    seed = sum(closes[:period]) / period
    out.append(seed)
    value = seed
    for price in closes[period:]:
        value = price * alpha + value * (1 - alpha)
        out.append(value)
    return out


def rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """Relative Strength Index with Wilder smoothing.

    Requires ``period + 1`` closes; defined from index ``period``. A fully
    flat window (no average gain, no average loss) reports 50 by convention —
    documented rather than hidden.
    """
    _require_period(period, 1)
    if len(closes) < period + 1:
        raise InvalidInputError(
            f"RSI({period}) requires at least {period + 1} closes, got {len(closes)}"
        )
    deltas = [b - a for a, b in zip(closes, closes[1:], strict=False)]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    out: list[float | None] = [None] * period
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out.append(_rsi_value(avg_gain, avg_loss))
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out.append(_rsi_value(avg_gain, avg_loss))
    return out


def _rsi_value(avg_gain: float, avg_loss: float) -> float:
    if avg_loss == 0 and avg_gain == 0:
        return 50.0
    if avg_loss == 0:
        return 100.0
    if avg_gain == 0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


@dataclass(frozen=True)
class MacdResult:
    macd: list[float | None]
    signal: list[float | None]
    histogram: list[float | None]


def macd(closes: list[float], *, fast: int = 12, slow: int = 26,
         signal_period: int = 9) -> MacdResult:
    """MACD = EMA(fast) - EMA(slow); signal = EMA(signal) of the MACD line.

    The MACD line is defined from index ``slow - 1`` (EMA seeds), the signal
    line from ``slow + signal_period - 2``.
    """
    if not 1 <= fast < slow:
        raise InvalidInputError(f"require 1 <= fast < slow, got fast={fast} slow={slow}")
    _require_period(signal_period, 1)
    required = slow + signal_period - 1
    if len(closes) < required:
        raise InvalidInputError(
            f"MACD({fast},{slow},{signal_period}) requires at least {required} "
            f"closes, got {len(closes)}"
        )
    ema_fast = ema(closes, fast)
    ema_slow = ema(closes, slow)
    macd_line: list[float | None] = [
        (f - s) if f is not None and s is not None else None
        for f, s in zip(ema_fast, ema_slow, strict=True)
    ]
    defined = [v for v in macd_line if v is not None]
    signal_line: list[float | None] = [None] * len(closes)
    if len(defined) >= signal_period:
        seeded = ema(defined, signal_period)
        offset = slow - 1
        for i, value in enumerate(seeded):
            if value is not None:
                signal_line[offset + i] = value
    histogram = [
        (m - s) if m is not None and s is not None else None
        for m, s in zip(macd_line, signal_line, strict=True)
    ]
    return MacdResult(macd=macd_line, signal=signal_line, histogram=histogram)


@dataclass(frozen=True)
class BollingerResult:
    middle: list[float | None]
    upper: list[float | None]
    lower: list[float | None]


def bollinger(closes: list[float], *, period: int = 20,
              std_devs: float = 2.0) -> BollingerResult:
    """Bollinger bands over a population standard deviation (ddof=0)."""
    _require_period(period, 1)
    if std_devs <= 0:
        raise InvalidInputError(f"std_devs must be positive, got {std_devs}")
    if len(closes) < period:
        raise InvalidInputError(
            f"Bollinger({period}) requires at least {period} closes, got {len(closes)}"
        )
    middle = sma(closes, period)
    upper: list[float | None] = [None] * len(closes)
    lower: list[float | None] = [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1 : i + 1]
        m = middle[i]
        assert m is not None  # defined from period-1 onward
        variance = sum((p - m) ** 2 for p in window) / period
        dev = math.sqrt(variance)
        upper[i] = m + std_devs * dev
        lower[i] = m - std_devs * dev
    return BollingerResult(middle=middle, upper=upper, lower=lower)


def true_ranges(candles: list[Candle]) -> list[float]:
    """True range series; ``TR[0] = high - low`` of the first candle."""
    if not candles:
        raise InvalidInputError("true range requires at least one candle")
    out = [candles[0].high - candles[0].low]
    for prev, cur in zip(candles, candles[1:], strict=False):
        tr = max(
            cur.high - cur.low,
            abs(cur.high - prev.close),
            abs(cur.low - prev.close),
        )
        out.append(tr)
    return out


def atr(candles: list[Candle], period: int = 14) -> list[float | None]:
    """Average True Range with Wilder smoothing.

    Seeded with the arithmetic mean of the first ``period`` true ranges
    (defined from index ``period - 1``).
    """
    _require_period(period, 1)
    if len(candles) < period:
        raise InvalidInputError(
            f"ATR({period}) requires at least {period} candles, got {len(candles)}"
        )
    trs = true_ranges(candles)
    out: list[float | None] = [None] * (period - 1)
    value = sum(trs[:period]) / period
    out.append(value)
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
        out.append(value)
    return out


def volume_measures(candles: list[Candle], period: int = 20) -> dict[str, float | str | None]:
    """Rolling volume statistics; ``None`` when the series lacks valid volume."""
    _require_period(period, 1)
    volumes: list[float] = []
    for candle in candles:
        if candle.volume is None:
            return {"sum": None, "mean": None, "rolling_mean": None, "relative_volume": None,
                    "reason": "volume missing on one or more candles"}
        volumes.append(candle.volume)
    if all(v == 0 for v in volumes):
        return {"sum": None, "mean": None, "rolling_mean": None, "relative_volume": None,
                "reason": "volume is reported as zero throughout"}
    if len(candles) < period:
        raise InvalidInputError(
            f"volume window {period} requires at least {period} candles, "
            f"got {len(candles)}"
        )
    rolling = sum(volumes[-period:]) / period
    last = volumes[-1]
    return {
        "sum": sum(volumes),
        "mean": sum(volumes) / len(volumes),
        "rolling_mean": rolling,
        "relative_volume": last / rolling if rolling > 0 else None,
        "reason": None,
    }
