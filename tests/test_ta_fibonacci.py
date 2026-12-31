"""Fibonacci levels: golden-ratio math, anchors, auto-anchoring, honesty."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.ta.fibonacci import (
    FibonacciAnchors,
    auto_anchors,
    fibonacci_levels,
)
from moneypulator.trading.ta.ohlcv import Candle


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair_candles(closes: list[float], *, wick: float = 0.05) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = (prev + close) / 2
        out.append(Candle(
            opened_at=base + timedelta(hours=i),
            open=round(opened, 10),
            high=max(opened, close) + wick,
            low=min(opened, close) - wick,
            close=close,
        ))
        prev = close
    return out


UP_CLOSES = (
    seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
    + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
    + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
)


class TestFibonacciLevels:
    def test_up_leg_levels(self):
        anchors = FibonacciAnchors(direction="up", low_price=100.0, high_price=200.0,
                                   low_index=0, high_index=20, auto=False)
        result = fibonacci_levels(anchors)
        retr = result["retracement_levels"]
        assert retr["23.6%"] == pytest.approx(176.3932, abs=1e-3)
        assert retr["38.2%"] == pytest.approx(161.8034, abs=1e-3)
        assert retr["50.0%"] == pytest.approx(150.0)
        assert retr["61.8%"] == pytest.approx(138.1966, abs=1e-3)
        assert retr["78.6%"] == pytest.approx(121.3849, abs=1e-3)
        ext = result["extension_levels"]
        assert ext["127.2%"] == pytest.approx(227.2020, abs=1e-3)
        assert ext["161.8%"] == pytest.approx(261.8034, abs=1e-3)
        assert result["anchors"]["direction"] == "up"

    def test_down_leg_levels(self):
        anchors = FibonacciAnchors(direction="down", low_price=100.0, high_price=200.0,
                                   low_index=0, high_index=20, auto=False)
        result = fibonacci_levels(anchors)
        retr = result["retracement_levels"]
        assert retr["23.6%"] == pytest.approx(123.6068, abs=1e-3)
        assert retr["38.2%"] == pytest.approx(138.1966, abs=1e-3)
        assert retr["61.8%"] == pytest.approx(161.8034, abs=1e-3)
        ext = result["extension_levels"]
        assert ext["127.2%"] == pytest.approx(72.7980, abs=1e-3)
        assert ext["161.8%"] == pytest.approx(38.1966, abs=1e-3)

    def test_invalid_anchors_rejected(self):
        anchors = FibonacciAnchors(direction="up", low_price=200.0, high_price=200.0,
                                   low_index=0, high_index=5, auto=False)
        with pytest.raises(InvalidInputError):
            fibonacci_levels(anchors)


class TestAutoAnchors:
    def test_auto_anchor_on_uptrend(self):
        anchors = auto_anchors(stair_candles(UP_CLOSES), strength=2)
        assert anchors.direction == "up"
        # Most recent confirmed swing low (wick-inclusive) and swing high.
        assert anchors.low_price == pytest.approx(10.95)
        assert anchors.high_price == pytest.approx(12.05)

    def test_auto_anchor_down_leg(self):
        candles = stair_candles([22.0 - c for c in UP_CLOSES])
        anchors = auto_anchors(candles, strength=2)
        assert anchors.direction == "down"

    def test_auto_anchor_levels_use_leg(self):
        anchors = auto_anchors(stair_candles(UP_CLOSES), strength=2)
        result = fibonacci_levels(anchors)
        span = anchors.high_price - anchors.low_price
        assert result["retracement_levels"]["50.0%"] == pytest.approx(
            anchors.high_price - span * 0.5
        )
        assert result["anchors"]["auto_anchored"] is True
        assert "auto anchor" in result["anchor_rule"]

    def test_insufficient_swings_is_an_error(self):
        # Monotone series: no interior swings at all.
        with pytest.raises(InvalidInputError):
            auto_anchors(stair_candles(seg(10.0, 13.0, 30)), strength=2)
