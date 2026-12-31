"""Fibonacci retracement and extension levels with explicit anchor rules.

The ratios are derived from the golden ratio phi = (1 + sqrt(5)) / 2:
1/phi^2 = 0.382, 1/phi = 0.618, and the conventional set adds 0.236
(1/phi^3), 0.5 and 0.786 (sqrt(1/phi)). Extensions use 1.272 (sqrt(phi))
and 1.618 (phi). Anchors are ALWAYS stated in the output — levels without
anchors are meaningless. Auto-anchoring uses the most recent confirmed
swing high and swing low; when those cannot be established the result is
an honest error, not a guess.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...errors import InvalidInputError
from .ohlcv import Candle
from .structure import SwingPoint, find_swings

PHI = (1 + math.sqrt(5)) / 2

RETRACEMENT_RATIOS: dict[str, float] = {
    "23.6%": 1 / PHI**3,
    "38.2%": 1 / PHI**2,
    "50.0%": 0.5,
    "61.8%": 1 / PHI,
    "78.6%": math.sqrt(1 / PHI),
}
EXTENSION_RATIOS: dict[str, float] = {
    "127.2%": math.sqrt(PHI),
    "161.8%": PHI,
}


@dataclass(frozen=True)
class FibonacciAnchors:
    direction: str          # "up" | "down" — the direction of the anchored leg
    low_price: float
    high_price: float
    low_index: int
    high_index: int
    auto: bool


def auto_anchors(candles: list[Candle], *, strength: int = 2) -> FibonacciAnchors:
    """Most recent confirmed swing high + swing low define the active leg.

    If the swing low precedes the swing high the leg is UP (retracements
    measured down from the high); otherwise DOWN (measured up from the low).
    Fewer than one confirmed swing high AND low is an error — levels without
    anchors are meaningless, and guessing anchors is forbidden.
    """
    swings: list[SwingPoint] = find_swings(candles, strength=strength)
    highs = [s for s in swings if s.kind == "high"]
    lows = [s for s in swings if s.kind == "low"]
    if not highs or not lows:
        raise InvalidInputError(
            "cannot auto-anchor Fibonacci levels: need at least one confirmed "
            f"swing high and one swing low (found {len(highs)} highs / {len(lows)} lows)"
        )
    last_high = highs[-1]
    last_low = lows[-1]
    direction = "up" if last_low.index < last_high.index else "down"
    return FibonacciAnchors(
        direction=direction,
        low_price=last_low.price,
        high_price=last_high.price,
        low_index=last_low.index,
        high_index=last_high.index,
        auto=True,
    )


def fibonacci_levels(anchors: FibonacciAnchors) -> dict[str, object]:
    """Retracement + extension levels for the anchored leg.

    Up leg (low -> high): retracement price = high - range * ratio;
    extension price = high + range * (ratio - 1). Down leg mirrored.
    """
    low, high = anchors.low_price, anchors.high_price
    if high <= low:
        raise InvalidInputError(
            f"anchor high {high} must exceed anchor low {low} for a valid leg"
        )
    span = high - low
    direction = anchors.direction

    def level(price: float) -> float:
        return round(price, 10)

    retracements: dict[str, float] = {}
    for label, ratio in RETRACEMENT_RATIOS.items():
        retracements[label] = level(
            high - span * ratio if direction == "up" else low + span * ratio
        )
    extensions: dict[str, float] = {}
    for label, ratio in EXTENSION_RATIOS.items():
        extensions[label] = level(
            high + span * (ratio - 1) if direction == "up" else low - span * (ratio - 1)
        )
    return {
        "anchors": {
            "direction": direction,
            "low": low,
            "high": high,
            "low_index": anchors.low_index,
            "high_index": anchors.high_index,
            "auto_anchored": anchors.auto,
        },
        "retracement_levels": retracements,
        "extension_levels": extensions,
        "anchor_rule": (
            "most recent confirmed swing high and swing low; leg direction from "
            "their temporal order (auto anchor)" if anchors.auto else "caller-supplied anchors"
        ),
        "invalidation": (
            f"a close beyond the anchor {'high' if direction == 'up' else 'low'} "
            "invalidates the leg"
        ),
        "limitations": [
            "Fibonacci levels are hypothesis-generating reference prices, not "
            "measured supply/demand facts",
            "auto anchors lag by the swing confirmation window",
        ],
    }
