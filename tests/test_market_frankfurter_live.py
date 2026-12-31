"""Live Frankfurter provider smoke tests (opt-in only).

Hit the REAL official API (api.frankfurter.dev) and never run in the
default gate. Verify genuine reference-rate data: latest, timeseries,
error mapping, honest capability metadata.
"""

from __future__ import annotations

import os
from datetime import date, timedelta

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.market_data.contracts import DataQuality, Timeframe
from moneypulator.market_data.frankfurter import FrankfurterProvider

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("MONEYPULATOR_LIVE_TESTS") != "1",
        reason="live tests opt-in via MONEYPULATOR_LIVE_TESTS=1",
    ),
]


@pytest.fixture()
def provider():
    return FrankfurterProvider()


def test_live_latest_reference_rate_is_real(provider):
    quote = provider.fetch_quote("EURUSD")
    assert quote.provider == "frankfurter"
    assert quote.reference_rate is True
    assert quote.quality is DataQuality.DELAYED
    assert 0.5 < quote.bid < 2.0
    assert quote.bid == quote.ask == quote.mid
    # Publication date within the last 7 calendar days (business-day lag).
    age = date.today() - date(
        quote.timestamp.year, quote.timestamp.month, quote.timestamp.day
    )
    assert timedelta(0) <= age <= timedelta(days=7)


def test_live_daily_timeseries_is_real(provider):
    end = date.today()
    start = end - timedelta(days=30)
    series = provider.fetch_candles("EURUSD", Timeframe.D1, 20)
    assert series.provider == "frankfurter"
    assert start <= series.candles[0].opened_at.date() <= end
    assert len(series.candles) >= 5  # business days over the window
    # Degenerate-but-truthful daily reference candles.
    for candle in series.candles:
        assert candle.open == candle.high == candle.low == candle.close
        assert candle.volume == 0.0
        assert candle.complete is True
    days = [c.opened_at for c in series.candles]
    assert days == sorted(days)


def test_live_unknown_currency_maps_to_422(provider):
    with pytest.raises(InvalidInputError):
        provider.fetch_quote("ZZZUSD")
