"""OANDA practice live verification (opt-in; NEVER part of the default gate).

These tests hit the REAL OANDA practice REST-v20 endpoints and are
skipped unless BOTH:

- ``MONEYPULATOR_LIVE_TESTS=1`` is set (the same opt-in as the Binance
  live smoke tests), AND
- a practice credential is actually present in the environment
  (``MONEYPULATOR_MARKET_DATA_PROVIDER=oanda`` +
  ``MONEYPULATOR_MARKET_DATA_API_KEY`` + ``MONEYPULATOR_OANDA_ACCOUNT_ID``).

With no credentials the suite reports the EXACT UNVERIFIED PATHS and
skips — it never fakes a successful connection (the directive's honesty
rule). Read-only: instruments, pricing and candles only; NO order
submission exists anywhere in this codebase.

Run example (practice credentials supplied via the environment, never in
source):

    MONEYPULATOR_LIVE_TESTS=1 \
    MONEYPULATOR_MARKET_DATA_PROVIDER=oanda \
    MONEYPULATOR_MARKET_DATA_API_KEY=<practice token> \
    MONEYPULATOR_OANDA_ACCOUNT_ID=<practice account id> \
    .venv/bin/python -m pytest tests/test_market_oanda_live.py -q
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.market_data.contracts import validate_quote, validate_series

_LIVE = os.environ.get("MONEYPULATOR_LIVE_TESTS") == "1"
_PROVIDER = os.environ.get("MONEYPULATOR_MARKET_DATA_PROVIDER", "").strip().lower()
_KEY = os.environ.get("MONEYPULATOR_MARKET_DATA_API_KEY", "")
_ACCOUNT = os.environ.get("MONEYPULATOR_OANDA_ACCOUNT_ID", "")

#: The credential gate: opt-in AND a genuinely configured oanda practice
#: provider. Anything else => an honest skip with the exact prerequisite.
_CREDENTIALS_PRESENT = _LIVE and _PROVIDER == "oanda" and bool(_KEY) and bool(_ACCOUNT)

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not _CREDENTIALS_PRESENT,
        reason=(
            "oanda practice live checks opt-in via MONEYPULATOR_LIVE_TESTS=1 "
            "with MONEYPULATOR_MARKET_DATA_PROVIDER=oanda, "
            "MONEYPULATOR_MARKET_DATA_API_KEY (practice token) and "
            "MONEYPULATOR_OANDA_ACCOUNT_ID; no practice credentials are "
            "present in this environment, so the paths below remain UNVERIFIED "
            "live: GET /v3/instruments/{instrument} (metadata), "
            "GET /v3/accounts/{accountID}/pricing (two-sided book), "
            "GET /v3/instruments/{instrument}/candles (midpoint candles). "
            "Nothing is faked instead."
        ),
    ),
]


@pytest.fixture(scope="module")
def oanda_live_client(tmp_path_factory):
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path_factory.mktemp('oanda-live')}/live.db",
        secret_key="live-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=15.0,
        market_data_provider="oanda",
        market_data_api_key=_KEY,
        oanda_account_id=_ACCOUNT,
        bootstrap_admin_token="oanda-live-boot",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _auth() -> dict[str, str]:
    return {"Authorization": "Bearer oanda-live-boot"}


def _invoke(client: TestClient, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke",
        headers=_auth(),
        json={"input": payload},
    )


def test_live_instrument_metadata(oanda_live_client):
    # Read-only instrument metadata check (pipLocation/displayPrecision).
    provider = oanda_live_client.app.state.tools  # registry carries the service
    del provider
    from moneypulator.market_data.oanda import OandaProvider

    service = oanda_live_client.app  # noqa: F841 - placeholder for clarity
    market_service = _market_service(oanda_live_client)
    adapter = OandaProvider(
        api_key=_KEY,
        base_url=Settings().market_data_base_url or None,
        account_id=_ACCOUNT,
    )
    del adapter
    metadata = market_service.provider.fetch_instrument_metadata("EURUSD")
    assert metadata["name"] == "EURUSD"
    assert metadata["pip_location"] in (-4, -2, 0, 1, 2)
    assert metadata["display_precision"] >= 1


def test_live_practice_quote_is_real_and_valid(oanda_live_client):
    response = _invoke(oanda_live_client, "market.quote", {"instrument": "EURUSD"})
    assert response.status_code == 200, response.text
    output = response.json()["output"]
    assert output["provider"] == "oanda"
    assert output["reference_rate"] is False
    assert output["bid"] > 0 and output["ask"] >= output["bid"]
    quote = _as_quote(oanda_live_client, output)
    validate_quote(quote)


def test_live_practice_candles_are_real(oanda_live_client):
    response = _invoke(
        oanda_live_client, "market.candles",
        {"instrument": "EURUSD", "timeframe": "1h", "limit": 50},
    )
    assert response.status_code == 200, response.text
    output = response.json()["output"]
    assert output["provider"] == "oanda"
    candles = output["candles"]
    assert len(candles) >= 5
    series = _as_series(oanda_live_client, output)
    validate_series(series)
    # The provider's own completeness flag came through unchanged: the
    # newest (developing) candle may be incomplete; earlier ones complete.
    assert candles[-2]["complete"] is True


def _market_service(client: TestClient):
    """The app's MarketDataService (via the market.health tool wiring)."""
    tools = client.app.state.tools
    for tool in tools._tools.values():  # noqa: SLF001 - test introspection
        if getattr(tool, "name", "") == "market.quote":
            return tool._service  # noqa: SLF001
    raise AssertionError("market.quote tool not registered")


def _as_quote(client: TestClient, output: dict):
    from moneypulator.market_data.contracts import Quote

    del client
    return Quote.model_validate(output)


def _as_series(client: TestClient, output: dict):
    from moneypulator.market_data.contracts import CandleSeries

    del client
    return CandleSeries.model_validate(output)
