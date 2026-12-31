"""Live provider smoke tests (opt-in only).

These tests hit the REAL Binance public API and are skipped unless
``MONEYPULATOR_LIVE_TESTS=1`` is set. They are never part of the default
green gate: CI must stay deterministic and independent of an external
service. They exist to verify genuine connectivity on demand.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.market_data.contracts import validate_quote, validate_series

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("MONEYPULATOR_LIVE_TESTS") != "1",
        reason="live tests opt-in via MONEYPULATOR_LIVE_TESTS=1",
    ),
]


@pytest.fixture()
def live_settings(tmp_path):
    return Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/live.db",
        secret_key="live-secret-key-0123456789abcdef",
        run_migrations=True,
        market_data_provider="binance",
        bootstrap_admin_token="live-boot-token",
    )


@pytest.fixture()
def live_client(live_settings):
    app = create_app(live_settings)
    with TestClient(app) as client:
        yield client


def _auth() -> dict[str, str]:
    return {"Authorization": "Bearer live-boot-token"}


def test_live_quote_is_real_and_valid(live_client):
    response = live_client.post(
        "/api/v1/tools/market.quote/invoke",
        headers=_auth(),
        json={"input": {"instrument": "BTCUSDT"}},
    )
    assert response.status_code == 200, response.text
    output = response.json()["output"]
    assert output["provider"] == "binance"
    assert 0 < output["bid"] < 10_000_000
    assert output["bid"] <= output["ask"]
    from datetime import datetime

    from moneypulator.market_data.contracts import Quote

    validate_quote(
        Quote(
            instrument=output["instrument"],
            bid=output["bid"],
            ask=output["ask"],
            timestamp=datetime.fromisoformat(output["timestamp"]),
            provider=output["provider"],
            received_at=datetime.fromisoformat(output["timestamp"]),
        )
    )


def test_live_candles_are_real_and_ordered(live_client):
    response = live_client.post(
        "/api/v1/tools/market.candles/invoke",
        headers=_auth(),
        json={"input": {"instrument": "BTCUSDT", "timeframe": "1h", "limit": 24}},
    )
    assert response.status_code == 200, response.text
    output = response.json()["output"]
    assert len(output["candles"]) == 24
    assert output["candles"][-1]["complete"] is False  # current hour develops
    from moneypulator.market_data.contracts import CandleSeries, Timeframe

    series = CandleSeries(
        instrument=output["instrument"],
        timeframe=Timeframe(output["timeframe"]),
        provider=output["provider"],
        candles=[
            {
                "opened_at": c["opened_at"],
                "open": c["open"],
                "high": c["high"],
                "low": c["low"],
                "close": c["close"],
                "volume": c["volume"],
                "complete": c["complete"],
            }
            for c in output["candles"]
        ],
    )
    validate_series(series)


def test_live_unknown_symbol_is_422(live_client):
    response = live_client.post(
        "/api/v1/tools/market.quote/invoke",
        headers=_auth(),
        json={"input": {"instrument": "ZZZZXYZ"}},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_failed"
