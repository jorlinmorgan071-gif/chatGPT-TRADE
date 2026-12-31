"""OHLCV validation: hard failures, honest issues, quality metadata."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from moneypulator.errors import InvalidInputError
from moneypulator.trading.ta.ohlcv import Candle, validate_candles


def make_candles(ohlc: list[tuple[float, float, float, float]], *,
                  volumes: list[float | None] | None = None,
                  complete_last: bool = True) -> list[Candle]:
    base = datetime(2024, 1, 1)
    candles = []
    for i, (o, h, lo, c) in enumerate(ohlc):
        volume = None if volumes is None else volumes[i]
        candles.append(Candle(
            opened_at=base + timedelta(hours=i),
            open=o, high=h, low=lo, close=c,
            volume=volume,
            complete=complete_last or i < len(ohlc) - 1,
        ))
    return candles


class TestCandleModel:
    def test_ohlc_relations_enforced(self):
        with pytest.raises(ValidationError):
            Candle(opened_at=datetime(2024, 1, 1), open=10, high=9.5, low=9, close=10)

    def test_high_below_low_rejected(self):
        with pytest.raises(ValidationError):
            Candle(opened_at=datetime(2024, 1, 1), open=10, high=9, low=10.5, close=10)

    def test_non_positive_price_rejected(self):
        with pytest.raises(ValidationError):
            Candle(opened_at=datetime(2024, 1, 1), open=0, high=1, low=-1, close=0.5)


class TestSeriesValidation:
    def test_valid_series(self):
        series = validate_candles(make_candles([(10, 11, 9, 10.5), (10.5, 11.5, 10, 11)]))
        assert series.count == 2
        assert series.ascending
        assert series.last_complete
        assert series.volume_valid is False  # no volume supplied
        assert series.usable_count == 2

    def test_too_few_candles(self):
        with pytest.raises(InvalidInputError):
            validate_candles(make_candles([(10, 11, 9, 10.5)]))

    def test_non_ascending_rejected(self):
        candles = make_candles([(10, 11, 9, 10.5), (10.5, 11.5, 10, 11)])
        with pytest.raises(InvalidInputError):
            validate_candles([candles[1], candles[0]])

    def test_duplicate_timestamps_rejected(self):
        base = datetime(2024, 1, 1)
        dup = [
            Candle(opened_at=base, open=10, high=11, low=9, close=10.5),
            Candle(opened_at=base, open=10, high=11, low=9, close=10.5),
        ]
        with pytest.raises(InvalidInputError):
            validate_candles(dup)

    def test_incomplete_non_last_rejected(self):
        candles = make_candles(
            [(10, 11, 9, 10.5), (10.5, 11.5, 10, 11), (11, 12, 10.5, 11.5)],
            complete_last=True,
        )
        candles[0].complete = False
        with pytest.raises(InvalidInputError):
            validate_candles(candles)

    def test_incomplete_last_reported_not_fatal(self):
        series = validate_candles(
            make_candles([(10, 11, 9, 10.5), (10.5, 11.5, 10, 11), (11, 12, 10.5, 11.5)],
                          complete_last=False)
        )
        assert series.last_complete is False
        assert series.usable_count == 2
        codes = [i.code for i in series.issues]
        assert "incomplete_last" in codes

    def test_missing_volume_reported(self):
        series = validate_candles(make_candles([(10, 11, 9, 10.5), (10.5, 11.5, 10, 11)],
                                                volumes=[100.0, None]))
        assert series.volume_valid is False
        assert series.volume_missing == 1
        assert any(i.code == "volume_missing" for i in series.issues)

    def test_all_zero_volume_reported(self):
        series = validate_candles(make_candles([(10, 11, 9, 10.5), (10.5, 11.5, 10, 11)],
                                                volumes=[0.0, 0.0]))
        assert series.volume_valid is False
        assert any(i.code == "volume_zero" for i in series.issues)

    def test_regular_spacing_detected(self):
        series = validate_candles(make_candles([(10.0, 10.5, 9.5, 10.2)] * 5))
        assert series.regular_spacing
        assert series.median_spacing_seconds == 3600.0

    def test_irregular_spacing_flagged(self):
        base = datetime(2024, 1, 1)
        candles = [
            Candle(opened_at=base, open=10, high=11, low=9, close=10),
            Candle(opened_at=base + timedelta(hours=1), open=10, high=11, low=9, close=10),
            Candle(opened_at=base + timedelta(hours=7), open=10, high=11, low=9, close=10),
        ]
        series = validate_candles(candles)
        assert not series.regular_spacing
        assert any(i.code == "irregular_spacing" for i in series.issues)
