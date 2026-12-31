"""Indicators: hand-computed values, lookback enforcement, causality."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.ta.indicators import (
    atr,
    bollinger,
    ema,
    macd,
    rsi,
    sma,
    volume_measures,
)
from moneypulator.trading.ta.ohlcv import Candle


def candles(ohlc: list[tuple[float, float, float, float]], *,
            volumes: list[float | None] | None = None) -> list[Candle]:
    base = datetime(2024, 1, 1)
    out = []
    for i, (o, h, lo, c) in enumerate(ohlc):
        volume = None if volumes is None else volumes[i]
        out.append(Candle(opened_at=base + timedelta(hours=i),
                          open=o, high=h, low=lo, close=c, volume=volume))
    return out


class TestMovingAverages:
    def test_sma_known_values(self):
        values = sma([1, 2, 3, 4, 5], 3)
        assert values == [None, None, 2.0, 3.0, 4.0]

    def test_ema_of_linear_ramp(self):
        # EMA(3) over 1..10: seed 2 at index 2, then exactly index-tracked.
        values = ema([float(i) for i in range(1, 11)], 3)
        assert values[:2] == [None, None]
        assert values[2] == pytest.approx(2.0)
        for i in range(3, 10):
            assert values[i] == pytest.approx(float(i)), f"index {i}"

    def test_lookback_enforced(self):
        with pytest.raises(InvalidInputError):
            sma([1.0, 2.0], 3)
        with pytest.raises(InvalidInputError):
            ema([1.0, 2.0], 3)


class TestRsi:
    def test_hand_computed_wilder(self):
        # deltas +1, -0.5, +1, +0.5 with period 3.
        values = rsi([10.0, 11.0, 10.5, 11.5, 12.0], 3)
        assert values[:3] == [None, None, None]
        assert values[3] == pytest.approx(80.0)
        assert values[4] == pytest.approx(100 - 100 / 6.5)  # 84.6153...

    def test_all_gains_rsi_100(self):
        values = rsi([float(i) for i in range(1, 17)], 14)
        assert values[-1] == pytest.approx(100.0)

    def test_all_losses_rsi_0(self):
        values = rsi([float(20 - i) for i in range(16)], 14)
        assert values[-1] == pytest.approx(0.0)

    def test_flat_series_reports_50(self):
        values = rsi([5.0] * 16, 14)
        assert values[-1] == pytest.approx(50.0)

    def test_lookback_enforced(self):
        with pytest.raises(InvalidInputError):
            rsi([1.0, 2.0, 3.0], 14)


class TestMacd:
    def test_constant_spread_on_linear_ramp(self):
        # MACD(2,4,2) over 1..12: macd == 1.0 everywhere, signal == 1.0, hist == 0.
        closes = [float(i) for i in range(1, 13)]
        result = macd(closes, fast=2, slow=4, signal_period=2)
        for i in range(3, 12):
            assert result.macd[i] == pytest.approx(1.0), f"macd at {i}"
        assert result.macd[:3] == [None, None, None]
        for i in range(4, 12):
            assert result.signal[i] == pytest.approx(1.0), f"signal at {i}"
            assert result.histogram[i] == pytest.approx(0.0), f"hist at {i}"

    def test_parameter_validation(self):
        with pytest.raises(InvalidInputError):
            macd(list(range(20)), fast=5, slow=5, signal_period=9)
        with pytest.raises(InvalidInputError):
            macd([1.0] * 8, fast=2, slow=4, signal_period=9)  # too short


class TestBollinger:
    def test_hand_computed_band(self):
        result = bollinger([1.0, 2.0, 3.0, 4.0, 5.0, 6.0], period=4, std_devs=2.0)
        assert result.middle[3] == pytest.approx(2.5)
        dev = (1.25 ** 0.5) * 2  # population std of [1,2,3,4] is sqrt(1.25)
        assert result.upper[3] == pytest.approx(2.5 + dev)
        assert result.lower[3] == pytest.approx(2.5 - dev)
        assert result.middle[:3] == [None, None, None]

    def test_lookback_enforced(self):
        with pytest.raises(InvalidInputError):
            bollinger([1.0, 2.0, 3.0], period=4)


class TestAtr:
    def test_hand_computed_wilder(self):
        data = candles([
            (10.0, 11.0, 9.0, 10.0),
            (10.0, 12.0, 9.5, 11.0),
            (11.0, 12.0, 10.0, 11.0),
        ])
        values = atr(data, 2)
        # TR: 2.0, max(2.5, 2, 0.5)=2.5, max(2,1,1)=2.0
        assert values[0] is None
        assert values[1] == pytest.approx(2.25)
        assert values[2] == pytest.approx((2.25 * 1 + 2.0) / 2)

    def test_lookback_enforced(self):
        with pytest.raises(InvalidInputError):
            atr(candles([(10.0, 11.0, 9.0, 10.0)]), 14)


class TestVolume:
    def test_valid_volume(self):
        data = candles([(10, 11, 9, 10)] * 5, volumes=[100.0, 200.0, 100.0, 100.0, 500.0])
        measures = volume_measures(data, period=5)
        assert measures["sum"] == pytest.approx(1000.0)
        assert measures["mean"] == pytest.approx(200.0)
        assert measures["rolling_mean"] == pytest.approx(200.0)
        assert measures["relative_volume"] == pytest.approx(2.5)

    def test_missing_volume_reports_reason(self):
        data = candles([(10, 11, 9, 10)] * 5, volumes=[100.0, None, 100.0, 100.0, 500.0])
        measures = volume_measures(data, period=5)
        assert measures["sum"] is None
        assert "volume missing" in str(measures["reason"])

    def test_zero_volume_reports_reason(self):
        data = candles([(10, 11, 9, 10)] * 5, volumes=[0.0] * 5)
        measures = volume_measures(data, period=5)
        assert measures["sum"] is None
        assert "zero" in str(measures["reason"])


class TestCausality:
    """Appending future candles can never change past indicator values."""

    def _prefix_stability(self, compute, closes, prefix_len):
        full = compute(closes)
        part = compute(closes[:prefix_len])
        for i in range(prefix_len):
            assert full[i] == part[i], f"future data changed value at {i}"

    def test_sma_causal(self):
        closes = [10.0, 11.0, 10.5, 12.0, 11.0, 13.0, 12.5, 14.0]
        self._prefix_stability(lambda cs: sma(cs, 3), closes, 6)

    def test_ema_causal(self):
        closes = [10.0, 11.0, 10.5, 12.0, 11.0, 13.0, 12.5, 14.0]
        self._prefix_stability(lambda cs: ema(cs, 3), closes, 6)

    def test_rsi_causal(self):
        closes = [10.0, 11.0, 10.5, 12.0, 11.0, 13.0, 12.5, 14.0, 13.5, 15.0]
        self._prefix_stability(lambda cs: rsi(cs, 3), closes, 8)

    def test_bollinger_causal(self):
        closes = [10.0, 11.0, 10.5, 12.0, 11.0, 13.0, 12.5, 14.0]
        result_full = bollinger(closes, period=3)
        result_part = bollinger(closes[:6], period=3)
        for key in ("middle", "upper", "lower"):
            assert getattr(result_full, key)[:6] == getattr(result_part, key)

    def test_atr_causal(self):
        data = candles([
            (10.0, 11.0, 9.0, 10.5), (10.5, 12.0, 10.0, 11.5),
            (11.5, 12.5, 11.0, 12.0), (12.0, 13.0, 11.5, 12.5),
            (12.5, 13.5, 12.0, 13.0), (13.0, 14.0, 12.5, 13.5),
        ])
        full = atr(data, 2)
        part = atr(data[:4], 2)
        assert full[:4] == part
