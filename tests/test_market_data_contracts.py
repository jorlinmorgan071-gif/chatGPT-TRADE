"""Market-data contract validation: malformed/duplicate/out-of-order/future."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.common import utcnow
from moneypulator.market_data.contracts import (
    ALL_TIMEFRAMES,
    Candle,
    CandleSeries,
    DataQuality,
    ObservationValidationError,
    Quote,
    Timeframe,
    staleness_seconds,
    validate_quote,
    validate_series,
)


def make_quote(**overrides) -> Quote:
    base = dict(
        instrument="BTCUSDT", bid=100.0, ask=100.2, timestamp=utcnow(),
        provider="test-provider",
    )
    base.update(overrides)
    return Quote(**base)


def make_candle(opened_at: datetime, *, close=100.0, complete=True) -> Candle:
    return Candle(
        opened_at=opened_at, open=99.0, high=101.0, low=98.0,
        close=close, volume=12.5, complete=complete,
    )


def make_series(candles: list[Candle], timeframe: Timeframe = Timeframe.H1) -> CandleSeries:
    return CandleSeries(
        instrument="BTCUSDT", timeframe=timeframe, provider="test-provider",
        quality=DataQuality.HISTORICAL, candles=candles,
    )


class TestQuoteValidation:
    def test_valid_quote_passes(self):
        validate_quote(make_quote())

    def test_crossed_market_rejected(self):
        quote = make_quote(bid=101.0, ask=100.5)
        with pytest.raises(ObservationValidationError, match="crossed_market"):
            validate_quote(quote)

    def test_future_timestamp_rejected(self):
        quote = make_quote(timestamp=utcnow() + timedelta(seconds=30))
        with pytest.raises(ObservationValidationError, match="future_timestamp"):
            validate_quote(quote)

    def test_small_future_skew_tolerated(self):
        quote = make_quote(timestamp=utcnow() + timedelta(seconds=1))
        validate_quote(quote)

    @pytest.mark.parametrize("field", ["bid", "ask"])
    def test_non_positive_prices_rejected_by_schema(self, field):
        with pytest.raises(ValueError):  # pydantic gt=0
            make_quote(**{field: 0.0})

    def test_mid_is_between_bid_and_ask(self):
        quote = make_quote(bid=10.0, ask=10.4)
        assert quote.mid == pytest.approx(10.2)
        assert quote.bid <= quote.mid <= quote.ask


class TestSeriesValidation:
    def test_valid_series_passes(self):
        base = utcnow() - timedelta(hours=3)
        candles = [make_candle(base + timedelta(hours=i)) for i in range(3)]
        validate_series(make_series(candles))

    def test_duplicate_open_rejected(self):
        base = utcnow() - timedelta(hours=3)
        candles = [make_candle(base), make_candle(base)]
        with pytest.raises(ObservationValidationError, match="duplicate_opened_at"):
            validate_series(make_series(candles))

    def test_out_of_order_rejected(self):
        base = utcnow() - timedelta(hours=3)
        candles = [
            make_candle(base + timedelta(hours=1)),
            make_candle(base + timedelta(hours=0)),
        ]
        with pytest.raises(ObservationValidationError, match="out_of_order"):
            validate_series(make_series(candles))

    def test_high_below_body_rejected(self):
        base = utcnow() - timedelta(hours=2)
        broken = Candle(
            opened_at=base, open=100.0, high=100.5, low=99.0, close=101.0,
            volume=1.0,
        )
        with pytest.raises(ObservationValidationError, match="high_lt_body"):
            validate_series(make_series([broken]))

    def test_low_above_body_rejected(self):
        base = utcnow() - timedelta(hours=2)
        broken = Candle(
            opened_at=base, open=100.0, high=101.0, low=100.5, close=99.0,
            volume=1.0,
        )
        with pytest.raises(ObservationValidationError, match="gt_body"):
            validate_series(make_series([broken]))

    def test_incomplete_candle_only_at_tail(self):
        base = utcnow() - timedelta(hours=2)
        candles = [make_candle(base, complete=False), make_candle(base + timedelta(hours=1))]
        with pytest.raises(ObservationValidationError, match="incomplete_candle_not_last"):
            validate_series(make_series(candles))

    def test_incomplete_candle_allowed_as_last(self):
        base = utcnow() - timedelta(hours=2)
        candles = [make_candle(base), make_candle(base + timedelta(hours=1), complete=False)]
        validate_series(make_series(candles))

    def test_empty_series_allowed(self):
        validate_series(make_series([]))


class TestUtilities:
    def test_staleness_seconds_positive_for_past(self):
        now = utcnow()
        assert staleness_seconds(now - timedelta(seconds=10), now=now) == pytest.approx(10)

    def test_staleness_negative_for_future(self):
        now = utcnow()
        assert staleness_seconds(now + timedelta(seconds=5), now=now) == pytest.approx(-5)

    def test_timeframe_seconds_mapping(self):
        assert Timeframe.M1.seconds == 60
        assert Timeframe.H1.seconds == 3600
        assert Timeframe.D1.seconds == 86400
        assert frozenset(Timeframe) == ALL_TIMEFRAMES

    def test_data_quality_states_distinct(self):
        values = {q.value for q in DataQuality}
        assert values == {
            "live", "delayed", "historical", "replay", "simulated", "unavailable"
        }
