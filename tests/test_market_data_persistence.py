"""Market-data persistence: idempotency, retention pruning, listing."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from moneypulator.common import utcnow
from moneypulator.db.base import Base
from moneypulator.market_data.contracts import (
    Candle,
    CandleSeries,
    DataQuality,
    Quote,
    Timeframe,
)
from moneypulator.market_data.persistence import (
    list_observations,
    observation_payload,
    persist_candles,
    persist_quote,
    prune_retention,
)


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def quote_at(ts, bid=100.0, ask=100.2) -> Quote:
    return Quote(
        instrument="BTCUSDT", bid=bid, ask=ask, timestamp=ts, provider="test-provider"
    )


def candle_at(ts, close=100.0, complete=True) -> Candle:
    return Candle(
        opened_at=ts, open=99.0, high=101.0, low=98.0, close=close,
        volume=10.0, complete=complete,
    )


class TestQuotePersistence:
    def test_insert_then_idempotent_skip(self, session):
        ts = utcnow()
        assert persist_quote(session, quote_at(ts)) is True
        assert persist_quote(session, quote_at(ts)) is False  # exact duplicate
        rows = list_observations(session, provider="test-provider")
        assert len(rows) == 1

    def test_different_timestamp_inserts(self, session):
        base = utcnow()
        assert persist_quote(session, quote_at(base)) is True
        assert persist_quote(session, quote_at(base + timedelta(seconds=1))) is True
        assert len(list_observations(session)) == 2

    def test_different_provider_not_merged(self, session):
        ts = utcnow()
        assert persist_quote(session, quote_at(ts)) is True
        other = quote_at(ts)
        other = other.model_copy(update={"provider": "other-provider"})
        assert persist_quote(session, other) is True
        assert len(list_observations(session)) == 2

    def test_payload_shape(self, session):
        ts = utcnow()
        persist_quote(session, quote_at(ts, bid=10.0, ask=10.4))
        payload = observation_payload(list_observations(session)[0])
        assert payload["kind"] == "quote"
        assert payload["bid"] == 10.0
        assert payload["mid"] == pytest.approx(10.2)
        assert payload["timeframe"] is None
        assert payload["observed_at"] == ts.isoformat()


class TestCandlePersistence:
    def test_bulk_insert_with_skips(self, session):
        base = utcnow() - timedelta(hours=5)
        candles = [candle_at(base + timedelta(hours=i)) for i in range(3)]
        series = CandleSeries(
            instrument="ETHUSDT", timeframe=Timeframe.H1,
            provider="test-provider", quality=DataQuality.HISTORICAL, candles=candles,
        )
        assert persist_candles(session, series) == (3, 0)
        assert persist_candles(session, series) == (0, 3)  # full replay is idempotent

    def test_partial_overlap(self, session):
        base = utcnow() - timedelta(hours=5)
        first = CandleSeries(
            instrument="ETHUSDT", timeframe=Timeframe.H1, provider="test-provider",
            candles=[candle_at(base), candle_at(base + timedelta(hours=1))],
        )
        second = CandleSeries(
            instrument="ETHUSDT", timeframe=Timeframe.H1, provider="test-provider",
            candles=[
                candle_at(base + timedelta(hours=1)),  # exists
                candle_at(base + timedelta(hours=2)),  # new
            ],
        )
        assert persist_candles(session, first) == (2, 0)
        assert persist_candles(session, second) == (1, 1)

    def test_quotes_and_candles_do_not_collide(self, session):
        ts = utcnow()
        persist_quote(session, quote_at(ts))
        series = CandleSeries(
            instrument="BTCUSDT", timeframe=Timeframe.M1, provider="test-provider",
            candles=[candle_at(ts)],
        )
        assert persist_candles(session, series) == (1, 0)

    def test_empty_series_is_noop(self, session):
        series = CandleSeries(
            instrument="ETHUSDT", timeframe=Timeframe.H1, provider="test-provider"
        )
        assert persist_candles(session, series) == (0, 0)


class TestRetention:
    def test_prune_keeps_newest_per_key(self, session):
        base = utcnow() - timedelta(minutes=10)
        for i in range(5):
            persist_quote(session, quote_at(base + timedelta(seconds=i)))
        # Candles in a different key are untouched.
        series = CandleSeries(
            instrument="ETHUSDT", timeframe=Timeframe.M1, provider="test-provider",
            candles=[candle_at(base + timedelta(minutes=5))],
        )
        persist_candles(session, series)
        deleted = prune_retention(session, keep_per_key=3)
        assert deleted == 2
        rows = list_observations(session)
        assert len(rows) == 4  # 3 newest quotes + 1 candle
        newest_first = [r for r in rows if r.timeframe == ""]
        assert newest_first[0].observed_at == base + timedelta(seconds=4)

    def test_prune_noop_when_under_limit(self, session):
        persist_quote(session, quote_at(utcnow()))
        assert prune_retention(session, keep_per_key=100) == 0


class TestListing:
    def test_filters(self, session):
        base = utcnow() - timedelta(hours=4)
        persist_quote(session, quote_at(base))
        series = CandleSeries(
            instrument="BTCUSDT", timeframe=Timeframe.H1, provider="test-provider",
            candles=[candle_at(base + timedelta(hours=1))],
        )
        persist_candles(session, series)
        all_rows = list_observations(session)
        assert len(all_rows) == 2
        quotes = list_observations(session, kind="quote")
        assert len(quotes) == 1 and quotes[0].payload["kind"] == "quote"
        candles = list_observations(session, kind="candle")
        assert len(candles) == 1 and candles[0].payload["kind"] == "candle"
        assert len(list_observations(session, instrument="ETHUSDT")) == 0
        assert len(list_observations(session, timeframe="1h")) == 1
        assert len(list_observations(session, limit=1)) == 1

    def test_newest_first_ordering(self, session):
        base = utcnow() - timedelta(hours=4)
        for i in range(4):
            persist_quote(session, quote_at(base + timedelta(seconds=i * 60)))
        rows = list_observations(session)
        timestamps = [r.observed_at for r in rows]
        assert timestamps == sorted(timestamps, reverse=True)
