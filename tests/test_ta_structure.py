"""Market structure: swings, trend, zones, breakout/retest, regimes, MTF."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.ta.indicators import atr
from moneypulator.trading.ta.ohlcv import Candle, validate_candles
from moneypulator.trading.ta.structure import (
    classify_trend,
    find_swings,
    market_structure,
)


def seg(a: float, b: float, steps: int) -> list[float]:
    """Linear close path from a to b (exclusive of a, inclusive of b)."""
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair_candles(closes: list[float], *, wick: float = 0.05,
                  volumes: float | None = 100.0) -> list[Candle]:
    """Candles with open at the midpoint of the previous and current close.

    Midpoint opens keep reversal candles strictly below the prior extreme,
    so swing detection is exercised without degenerate ties.
    """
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
            volume=volumes,
        ))
        prev = close
    return out


UP_CLOSES = (
    seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
    + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
    + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
)


class TestSwings:
    def test_swing_indices_exact(self):
        swings = find_swings(stair_candles(UP_CLOSES), strength=2)
        highs = [(s.index, round(s.price, 2)) for s in swings if s.kind == "high"]
        lows = [(s.index, round(s.price, 2)) for s in swings if s.kind == "low"]
        # peaks at candles 9 (11.05), 26 (11.55), 41 (12.05) with wick.
        assert highs == [(9, 11.05), (26, 11.55), (41, 12.05)]
        # troughs at 15 (10.35) and 31 (10.95); start/end cannot confirm.
        assert lows == [(15, 10.35), (31, 10.95)]

    def test_tie_disqualifies_swing(self):
        base = datetime(2024, 1, 1)
        raw = [
            (10.0, 10.1, 9.9, 10.0),
            (10.0, 11.0, 9.95, 10.5),
            (10.5, 11.0, 10.4, 10.8),   # high ties with the previous candle
            (10.8, 10.9, 10.3, 10.4),
            (10.4, 10.5, 10.0, 10.1),
            (10.1, 10.2, 9.9, 10.0),
        ]
        candles = [
            Candle(opened_at=base + timedelta(hours=i), open=o, high=h, low=lo, close=c)
            for i, (o, h, lo, c) in enumerate(raw)
        ]
        swings = find_swings(candles, strength=2)
        assert [s for s in swings if s.kind == "high"] == []

    def test_min_candles_enforced(self):
        with pytest.raises(InvalidInputError):
            find_swings(stair_candles([10.0, 10.1, 10.2, 10.3, 10.4]), strength=3)


class TestTrend:
    def test_uptrend(self):
        trend = classify_trend(find_swings(stair_candles(UP_CLOSES), strength=2))
        assert trend["state"] == "up"
        # swing prices are wick-inclusive candle extremes (+/- 0.05).
        assert trend["last_highs"] == pytest.approx([11.55, 12.05])
        assert trend["last_lows"] == pytest.approx([10.35, 10.95])

    def test_downtrend_mirror(self):
        closes = [22.0 - c for c in UP_CLOSES]
        trend = classify_trend(find_swings(stair_candles(closes), strength=2))
        assert trend["state"] == "down"

    def test_ranging_on_equal_highs_and_lows(self):
        closes = (
            seg(10.0, 11.0, 10) + seg(11.0, 10.0, 10) + seg(10.0, 11.0, 10)
            + seg(11.0, 10.0, 10) + seg(10.0, 10.5, 5)
        )
        trend = classify_trend(find_swings(stair_candles(closes), strength=2))
        assert trend["state"] == "ranging"

    def test_insufficient(self):
        trend = classify_trend([])
        assert trend["state"] == "insufficient"


class TestMarketStructure:
    def test_full_reading_uptrend(self):
        series = validate_candles(stair_candles(UP_CLOSES))
        result = market_structure(series)
        assert result["trend"]["state"] == "up"
        assert result["window"]["closed_candles"] == len(UP_CLOSES)
        assert result["parameters"]["swing_strength"] == 2
        kinds = {z["kind"] for z in result["support_resistance_zones"]}
        assert kinds == {"support", "resistance"}
        assert result["momentum"]["direction"] == "rising"
        assert result["volatility_regime"]["regime"] in ("low", "normal", "high")
        assert len(result["limitations"]) >= 3
        assert result["invalidation"].startswith("a close beyond the last swing")

    def test_resistance_zone_bounds(self):
        candles = stair_candles(UP_CLOSES)
        result = market_structure(validate_candles(candles))
        latest_atr = atr(candles, 14)[-1]
        assert latest_atr is not None
        tol = 0.25 * latest_atr
        resistance = [z for z in result["support_resistance_zones"]
                      if z["kind"] == "resistance"]
        assert resistance
        top_zone = min(resistance, key=lambda z: abs(z["upper"] - 11.05))
        assert top_zone["upper"] - top_zone["lower"] == pytest.approx(2 * tol, abs=1e-9)
        assert top_zone["origin_index"] == 9

    def test_incomplete_last_excluded(self):
        candles = stair_candles(UP_CLOSES)
        candles[-1].complete = False
        result = market_structure(validate_candles(candles))
        assert result["window"]["incomplete_last_excluded"] is True
        assert result["window"]["closed_candles"] == len(UP_CLOSES) - 1

    def test_minimum_candles_enforced(self):
        with pytest.raises(InvalidInputError):
            market_structure(validate_candles(stair_candles(seg(10.0, 11.0, 20))))

    def test_volatility_regime_low_after_quietening(self):
        closes = [12.0 + (2.0 if i % 2 == 0 else -2.0) for i in range(30)]
        closes += [12.0 + (0.2 if i % 2 == 0 else -0.2) for i in range(30)]
        result = market_structure(validate_candles(stair_candles(closes)))
        assert result["volatility_regime"]["regime"] == "low"

    def test_volatility_regime_high_after_wildening(self):
        closes = [12.0 + (0.2 if i % 2 == 0 else -0.2) for i in range(30)]
        closes += [12.0 + (3.0 if i % 2 == 0 else -3.0) for i in range(30)]
        result = market_structure(validate_candles(stair_candles(closes)))
        assert result["volatility_regime"]["regime"] == "high"

    def test_momentum_flat(self):
        result = market_structure(validate_candles(stair_candles([10.0] * 40)))
        assert result["momentum"]["direction"] == "flat"
        assert result["trend"]["state"] == "insufficient"

    def test_multi_timeframe_alignment_and_divergence(self):
        current = stair_candles(UP_CLOSES)
        htf_up = stair_candles(UP_CLOSES)
        htf_down = stair_candles([22.0 - c for c in UP_CLOSES])
        aligned = market_structure(validate_candles(current), higher_timeframe=htf_up)
        assert aligned["multi_timeframe"]["agreement_with_current_timeframe"] == "aligned"
        assert aligned["multi_timeframe"]["trend"]["state"] == "up"
        divergent = market_structure(validate_candles(current), higher_timeframe=htf_down)
        assert divergent["multi_timeframe"]["agreement_with_current_timeframe"] == "divergent"

    def test_breakout_with_retest(self):
        closes = seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6) + seg(10.4, 12.5, 21)
        candles = stair_candles(closes)
        # Hammer retest candle: dips into the ~11.01-11.09 zone, closes above it.
        candles.append(Candle(
            opened_at=candles[-1].opened_at + timedelta(hours=1),
            open=12.4, high=12.45, low=11.0, close=12.0, volume=100.0,
        ))
        result = market_structure(validate_candles(candles))
        events = [e for e in result["breakouts"] if 11.0 <= e["zone"]["upper"] <= 11.2]
        assert len(events) == 1
        event = events[0]
        assert event["direction"] == "up"
        # The hammer candle widens ATR, so the zone tolerance uses it.
        assert event["breakout_close"] == pytest.approx(11.2)
        assert event["breakout_index"] == 23
        assert event["retest_index"] == len(candles) - 1
        assert event["failed"] is False
