"""Market-data spine: normalized provider-independent contracts.

Everything entering the platform as market data passes through these models,
so persistence, events and consumers share one validated shape. Provider
timestamps are preserved as-is; the platform stores naive UTC datetimes
(see ``common.utcnow``), so providers convert their native timestamps to
naive UTC at the adapter boundary and document the conversion.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ..common import utcnow


class Timeframe(StrEnum):
    """Canonical timeframes; providers map them to their native intervals."""

    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"
    W1 = "1w"

    @property
    def seconds(self) -> int:
        durations = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "30m": 1800,
            "1h": 3600,
            "4h": 14400,
            "1d": 86400,
            "1w": 604800,
        }
        return durations[self.value]


#: Every canonical timeframe a provider may be asked for. Providers declare
#: the subset they genuinely support; requests outside it are rejected.
ALL_TIMEFRAMES: frozenset[Timeframe] = frozenset(Timeframe)


class DataQuality(StrEnum):
    """How an observation was obtained. States are never silently mixed."""

    LIVE = "live"           # near-real-time from the provider
    DELAYED = "delayed"     # provider serves it late by design
    HISTORICAL = "historical"  # finalized past data
    REPLAY = "replay"       # recorded observations intentionally re-fed
    SIMULATED = "simulated" # synthetic; never presented as provider data
    UNAVAILABLE = "unavailable"


class Quote(BaseModel):
    """Normalized top-of-book quote.

    ``timestamp`` is the provider-truthful observation time (naive UTC).
    ``received_at`` is when the platform received it (default: now), used to
    measure staleness and provider lag.
    """

    model_config = ConfigDict(extra="forbid")

    instrument: str = Field(min_length=1, max_length=32)
    bid: float = Field(gt=0)
    ask: float = Field(gt=0)
    timestamp: datetime
    provider: str = Field(min_length=1, max_length=64)
    quality: DataQuality = DataQuality.LIVE
    #: True for single-price reference/middle rates (no two-sided book):
    #: bid == ask == the published rate. Declared, never hidden.
    reference_rate: bool = False
    received_at: datetime = Field(default_factory=utcnow)

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2.0


class Candle(BaseModel):
    """One OHLCV candle. ``complete=False`` marks a developing candle whose
    close is provisional; it is never treated as a final close."""

    model_config = ConfigDict(extra="forbid")

    opened_at: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(ge=0)
    complete: bool = True


class CandleSeries(BaseModel):
    """An ordered batch of candles for one instrument/timeframe."""

    model_config = ConfigDict(extra="forbid")

    instrument: str = Field(min_length=1, max_length=32)
    timeframe: Timeframe
    provider: str = Field(min_length=1, max_length=64)
    quality: DataQuality = DataQuality.HISTORICAL
    candles: list[Candle] = Field(default_factory=list)


class ObservationValidationError(ValueError):
    """Raised when an observation fails normalization validation.

    The reason string is stable and machine-readable enough for tests and
    logs (e.g. ``"crossed_market"``, ``"duplicate_opened_at"``).
    """


#: How far an observation timestamp may lie in the future before it is
#: rejected as a clock/consistency problem (providers have no future data).
MAX_FUTURE_SKEW_SECONDS = 5.0


def staleness_seconds(timestamp: datetime, now: datetime | None = None) -> float:
    """Age of ``timestamp`` in seconds (negative = in the future)."""
    now = now or utcnow()
    return (now - timestamp).total_seconds()


def validate_quote(
    quote: Quote, *, max_future_skew_seconds: float = MAX_FUTURE_SKEW_SECONDS
) -> None:
    """Reject malformed quotes: crossed/empty book, impossible timestamps."""
    if quote.ask < quote.bid:
        raise ObservationValidationError(
            f"crossed_market: ask {quote.ask!r} < bid {quote.bid!r}"
        )
    future_skew = -staleness_seconds(quote.timestamp, now=quote.received_at)
    if future_skew > max_future_skew_seconds:
        raise ObservationValidationError(
            f"future_timestamp: quote is {future_skew:.3f}s in the future "
            f"(tolerance {max_future_skew_seconds:g}s)"
        )


def validate_series(series: CandleSeries) -> None:
    """Reject malformed candle batches: out-of-order or duplicate opens,
    broken OHLC relations, developing candles outside the tail."""
    previous: datetime | None = None
    for index, candle in enumerate(series.candles):
        if previous is not None and candle.opened_at <= previous:
            if candle.opened_at == previous:
                raise ObservationValidationError("duplicate_opened_at")
            raise ObservationValidationError(
                f"out_of_order: candle {index} opens {candle.opened_at} <= previous {previous}"
            )
        previous = candle.opened_at
        if candle.high < max(candle.open, candle.close):
            raise ObservationValidationError(
                f"high_lt_body: candle {index} high {candle.high!r} < open/close"
            )
        if candle.low > min(candle.open, candle.close):
            raise ObservationValidationError(
                f"gt_body: candle {index} low {candle.low!r} > open/close"
            )
        if candle.high < candle.low:
            raise ObservationValidationError(
                f"high_lt_low: candle {index} high {candle.high!r} < low {candle.low!r}"
            )
        if not candle.complete and index != len(series.candles) - 1:
            raise ObservationValidationError(
                f"incomplete_candle_not_last: candle {index} is developing"
            )
