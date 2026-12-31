"""OHLCV candle model and series validation.

Candles are caller-supplied (the market-data seam is Eurelia's
``market.candles``; nothing here fetches or fabricates data). Validation is
strict about what breaks computation (ordering, duplicate timestamps,
impossible OHLC relations) and honest about what merely limits it
(incomplete last candle, missing volume, irregular spacing).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...errors import InvalidInputError


class Candle(BaseModel):
    """One OHLCV candle. ``complete=False`` marks a still-forming candle."""

    model_config = ConfigDict(extra="forbid")

    opened_at: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float | None = Field(default=None, ge=0)
    complete: bool = True

    @model_validator(mode="after")
    def _validate_ohlc(self) -> Candle:
        if self.high < self.low:
            raise ValueError(f"high {self.high} below low {self.low}")
        if self.high < max(self.open, self.close) or self.low > min(self.open, self.close):
            raise ValueError(
                f"OHLC relations violated: o={self.open} h={self.high} "
                f"l={self.low} c={self.close}"
            )
        return self


@dataclass(frozen=True)
class CandleIssue:
    code: str
    detail: str


@dataclass(frozen=True)
class CandleSeries:
    """Validated view over a candle list with quality metadata."""

    candles: list[Candle]
    count: int
    first_opened_at: datetime
    last_opened_at: datetime
    ascending: bool
    last_complete: bool
    volume_valid: bool
    volume_missing: int
    all_volume_zero: bool
    regular_spacing: bool
    median_spacing_seconds: float
    issues: list[CandleIssue] = field(default_factory=list)

    def closes(self) -> list[float]:
        return [c.close for c in self.candles]

    @property
    def usable_count(self) -> int:
        """Candles usable for indicator computation (excludes an incomplete last)."""
        return self.count - (0 if self.last_complete else 1)

    def summary(self) -> dict[str, object]:
        return {
            "count": self.count,
            "first_opened_at": self.first_opened_at.isoformat(),
            "last_opened_at": self.last_opened_at.isoformat(),
            "ascending": self.ascending,
            "last_candle_complete": self.last_complete,
            "volume_valid": self.volume_valid,
            "volume_missing": self.volume_missing,
            "regular_spacing": self.regular_spacing,
            "median_spacing_seconds": self.median_spacing_seconds,
            "issues": [{"code": i.code, "detail": i.detail} for i in self.issues],
        }


def validate_candles(candles: list[Candle], *, minimum: int = 2) -> CandleSeries:
    """Validate a candle list for computation readiness.

    Hard failures (raise ``InvalidInputError``): too few candles,
    non-ascending timestamps, duplicate timestamps, OHLC violations,
    incomplete candles that are not the last one, non-positive prices.
    Soft issues (reported, not fatal): incomplete last candle, missing or
    all-zero volume, irregular spacing.
    """
    if len(candles) < minimum:
        raise InvalidInputError(
            f"at least {minimum} candles required, got {len(candles)}"
        )
    issues: list[CandleIssue] = []

    for index, candle in enumerate(candles):
        if not candle.complete and index != len(candles) - 1:
            raise InvalidInputError(
                f"candle {index} ({candle.opened_at.isoformat()}) is marked "
                "incomplete but is not the last candle"
            )

    timestamps = [c.opened_at for c in candles]
    ascending = all(a < b for a, b in zip(timestamps, timestamps[1:], strict=False))
    if not ascending:
        raise InvalidInputError("candle timestamps must be strictly ascending")
    if len(set(timestamps)) != len(timestamps):
        raise InvalidInputError("duplicate candle timestamps")

    volume_missing = sum(1 for c in candles if c.volume is None)
    volumes = [c.volume for c in candles if c.volume is not None]
    all_volume_zero = bool(volumes) and all(v == 0 for v in volumes)
    volume_valid = volume_missing == 0 and not all_volume_zero and bool(volumes)
    if volume_missing:
        issues.append(CandleIssue(
            "volume_missing", f"{volume_missing} candles carry no volume; "
            "volume-based evidence is unavailable",
        ))
    if all_volume_zero:
        issues.append(CandleIssue(
            "volume_zero", "all candles report zero volume; the source provides "
            "no volume information",
        ))

    deltas = [(b - a).total_seconds() for a, b in zip(timestamps, timestamps[1:], strict=False)]
    median_spacing = sorted(deltas)[len(deltas) // 2] if deltas else 0.0
    regular_spacing = bool(deltas) and all(
        abs(d - median_spacing) <= max(1.0, median_spacing * 1e-6) for d in deltas
    )
    if not regular_spacing and deltas:
        spread = max(deltas) - min(deltas)
        issues.append(CandleIssue(
            "irregular_spacing",
            f"candle spacing varies (min {min(deltas):g}s, max {max(deltas):g}s, "
            f"spread {spread:g}s); session gaps or missing candles are possible",
        ))

    last = candles[-1]
    if not last.complete:
        issues.append(CandleIssue(
            "incomplete_last", "the last candle is marked incomplete; indicators "
            "exclude it from closed-candle computations"
        ))

    return CandleSeries(
        candles=candles,
        count=len(candles),
        first_opened_at=timestamps[0],
        last_opened_at=timestamps[-1],
        ascending=True,
        last_complete=last.complete,
        volume_valid=volume_valid,
        volume_missing=volume_missing,
        all_volume_zero=all_volume_zero,
        regular_spacing=regular_spacing,
        median_spacing_seconds=median_spacing,
        issues=issues,
    )
