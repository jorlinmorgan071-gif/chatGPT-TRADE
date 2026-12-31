"""OANDA practice REST-v20 provider: contract tests (deterministic, offline).

Against a local stub of the officially documented REST-v20 shapes (a
clearly named TEST DOUBLE - no network). Verifies: practice-only
enforcement (live environment refused, TLS for non-local hosts), the
explicit BASEQUOTE<->BASE_QUOTE symbol mapping, two-sided pricing quote
semantics (real book, no reference-rate flag), midpoint candles with the
provider's own ``complete`` flag honoured, instrument metadata and the
explicit InstrumentSpec mapping (pip/tick from the provider), error
taxonomy (429 rate limit with Retry-After, 401 with REDACTION - the token
never appears in any error), provider request-ID surfacing, account-id
prerequisite honesty, and tool-level integration (persistence
provenance, capability matrix, status detail).
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import MarketObservation
from moneypulator.errors import ConfigInvalidError, InvalidInputError
from moneypulator.market_data.contracts import DataQuality, Timeframe
from moneypulator.market_data.oanda import (
    OandaProvider,
    from_oanda_instrument,
    parse_oanda_datetime,
    to_oanda_instrument,
)
from moneypulator.market_data.provider import (
    ProviderFailureError,
    ProviderRateLimitedError,
)

Route = tuple[int, object, dict[str, str] | None]
TOKEN = "test-practice-token-abcdef123456"
ACCOUNT = "101-004-1234567-001"


def make_stub_server(routes: dict[str, Route]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            key = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            route = routes.get(key)
            if route is None:
                status, body, headers = (
                    404, {"errorMessage": f"no stub route {key}"}, None,
                )
            else:
                status, body, headers = route
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            for header, value in (headers or {}).items():
                self.send_header(header, value)
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def make_provider(base_url: str, **kwargs) -> OandaProvider:
    values: dict = {"api_key": TOKEN, "base_url": base_url,
                     "account_id": ACCOUNT}
    values.update(kwargs)
    return OandaProvider(**values)


def pricing_body(
    instrument: str = "EUR_USD",
    bid: str = "1.04812",
    ask: str = "1.04827",
    time: str = "2026-12-31T12:00:01.123456789Z",
    status: str = "tradeable",
) -> dict:
    return {
        "prices": [
            {
                "instrument": instrument,
                "time": time,
                "bids": [{"price": bid, "liquidity": 1000000}],
                "asks": [{"price": ask, "liquidity": 1000000}],
                "closeoutBid": bid,
                "closeoutAsk": ask,
                "status": status,
            }
        ],
        "time": time,
    }


def candle(time: str, o: str, h: str, low: str, c: str, complete: bool,
           volume: int = 25) -> dict:
    return {
        "time": time, "volume": volume, "complete": complete,
        "mid": {"o": o, "h": h, "l": low, "c": c},
    }


@pytest.fixture()
def oanda_server():
    routes: dict[str, Route] = {}
    server, base_url = make_stub_server(routes)
    yield routes, base_url
    server.shutdown()
    server.server_close()


@pytest.fixture()
def oanda_app(tmp_path, oanda_server):
    routes, base_url = oanda_server
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/oanda.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=5.0,
        market_data_provider="oanda",
        market_data_api_key=TOKEN,
        market_data_base_url=base_url,
        oanda_account_id=ACCOUNT,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, routes
    app.state.market_stream.stop()


class TestPracticeOnlyEnforcement:
    def test_live_environment_refused_structurally(self, oanda_server):
        _routes, base = oanda_server
        with pytest.raises(ConfigInvalidError) as exc_info:
            OandaProvider(
                api_key=TOKEN,
                base_url="https://api-fxtrade.oanda.com",
                account_id=ACCOUNT,
            )
        message = str(exc_info.value)
        assert "LIVE" in message
        assert "practice" in message

    def test_plain_http_non_local_refused(self):
        with pytest.raises(ConfigInvalidError) as exc_info:
            OandaProvider(
                api_key=TOKEN,
                base_url="http://api-fxpractice.oanda.com",
                account_id=ACCOUNT,
            )
        assert "https" in str(exc_info.value)

    def test_local_http_allowed_for_test_doubles(self, oanda_server):
        _routes, base = oanda_server
        provider = make_provider(base)
        assert provider.name == "oanda"

    def test_default_base_is_practice(self):
        provider = OandaProvider(api_key=TOKEN, account_id=ACCOUNT)
        assert provider._api_base == "https://api-fxpractice.oanda.com"


class TestSymbolMapping:
    @pytest.mark.parametrize("internal,provider_name", [
        ("EURUSD", "EUR_USD"),
        ("USDJPY", "USD_JPY"),
        ("GBPUSD", "GBP_USD"),
        ("EURGBP", "EUR_GBP"),      # a cross pair
        ("XAUUSD", "XAU_USD"),     # metals
    ])
    def test_round_trip(self, internal: str, provider_name: str):
        assert to_oanda_instrument(internal) == provider_name
        assert from_oanda_instrument(provider_name) == internal

    def test_invalid_internal_symbols_rejected(self):
        for bad in ("EUR", "EUR_USD", "EURUSDT", "EURUSDTX", "XY", "EURUSDP"):
            with pytest.raises(InvalidInputError):
                to_oanda_instrument(bad)

    def test_malformed_provider_name_rejected(self):
        with pytest.raises(ProviderFailureError):
            from_oanda_instrument("EURUSD")


class TestTimestamps:
    def test_nanosecond_precision_truncated_not_guessed(self):
        parsed = parse_oanda_datetime("2026-12-31T12:00:01.123456789Z")
        assert parsed == datetime(2026, 12, 31, 12, 0, 1, 123456)

    def test_offset_datetimes_convert_to_naive_utc(self):
        parsed = parse_oanda_datetime("2026-12-31T14:00:01+02:00")
        assert parsed == datetime(2026, 12, 31, 12, 0, 1)

    def test_no_fraction(self):
        parsed = parse_oanda_datetime("2026-12-31T12:00:01Z")
        assert parsed == datetime(2026, 12, 31, 12, 0, 1)


class TestQuotes:
    def test_two_sided_book_quote(self, oanda_server):
        routes, base = oanda_server
        routes[f"/v3/accounts/{ACCOUNT}/pricing?instruments=EUR_USD"] = (
            200, pricing_body(), {"RequestID": "42-abc"},
        )
        provider = make_provider(base)
        quote = provider.fetch_quote("EURUSD")
        assert quote.instrument == "EURUSD"          # internal naming
        assert quote.bid == pytest.approx(1.04812)
        assert quote.ask == pytest.approx(1.04827)
        assert quote.provider == "oanda"
        assert quote.quality is DataQuality.LIVE
        assert quote.reference_rate is False           # a real book
        assert quote.timestamp == datetime(2026, 12, 31, 12, 0, 1, 123456)
        assert provider.last_request_id == "42-abc"   # surfaced request ID

    def test_quote_without_account_id_names_the_prerequisite(self, oanda_server):
        routes, base = oanda_server
        provider = make_provider(base, account_id="")
        with pytest.raises(ProviderFailureError) as exc_info:
            provider.fetch_quote("EURUSD")
        assert "MONEYPULATOR_OANDA_ACCOUNT_ID" in str(exc_info.value)

    def test_non_tradeable_instrument_is_an_honest_failure(self, oanda_server):
        routes, base = oanda_server
        routes[f"/v3/accounts/{ACCOUNT}/pricing?instruments=EUR_USD"] = (
            200, pricing_body(status="non-tradeable"), None,
        )
        provider = make_provider(base)
        with pytest.raises(ProviderFailureError) as exc_info:
            provider.fetch_quote("EURUSD")
        assert "non-tradeable" in str(exc_info.value)


class TestCandles:
    def test_midpoint_candles_with_provider_completeness(self, oanda_server):
        routes, base = oanda_server
        rows = [
            candle("2026-12-31T11:58:00Z", "1.0480", "1.0490", "1.0475",
                   "1.0485", True),
            candle("2026-12-31T11:59:00Z", "1.0485", "1.0495", "1.0480",
                   "1.0488", True),
            # developing candle: the provider says complete=false itself
            candle("2026-12-31T12:00:00Z", "1.0488", "1.0499", "1.0486",
                   "1.0491", False),
        ]
        routes["/v3/instruments/EUR_USD/candles?price=M&granularity=M1&count=3"] = (
            200,
            {"instrument": "EUR_USD", "granularity": "M1", "candles": rows},
            {"RequestID": "43"},
        )
        provider = make_provider(base)
        series = provider.fetch_candles("EURUSD", Timeframe.M1, 3)
        assert series.instrument == "EURUSD"
        assert series.provider == "oanda"
        assert series.quality is DataQuality.HISTORICAL
        assert len(series.candles) == 3
        assert series.candles[-1].complete is False   # honoured, not guessed
        assert series.candles[0].opened_at == datetime(2026, 12, 31, 11, 58)
        assert series.candles[-1].close == pytest.approx(1.0491)

    def test_unsupported_timeframe_refused(self, oanda_server):

        _routes, base = oanda_server
        provider = make_provider(base)
        with pytest.raises(InvalidInputError):
            provider.fetch_candles("EURUSD", Timeframe.M1, 5001)


class TestInstrumentMetadata:
    def test_metadata_and_explicit_instrument_spec(self, oanda_server):
        from moneypulator.trading.instruments import InstrumentSpec

        routes, base = oanda_server
        routes["/v3/instruments/EUR_USD"] = (
            200,
            {"instrument": {
                "name": "EUR_USD", "displayName": "EUR/USD",
                "pipLocation": -4, "displayPrecision": 5,
                "marginRate": "0.0375", "minimumTradeSize": "1",
                "maximumTradeSize": "100000000",
            }},
            None,
        )
        provider = make_provider(base)
        metadata = provider.fetch_instrument_metadata("EURUSD")
        assert metadata["name"] == "EURUSD"
        assert float(metadata["pip_size"]) == pytest.approx(0.0001)
        assert float(metadata["tick_size"]) == pytest.approx(0.00001)
        assert metadata["display_precision"] == 5
        spec = provider.instrument_spec("EURUSD")
        # Everything derived from PROVIDER metadata - nothing guessed.
        assert spec["symbol"] == "EURUSD"
        assert spec["pip_size"] == "0.0001"
        assert spec["tick_size"] == "0.00001"
        assert spec["price_precision"] == 5
        assert spec["base"] == "EUR" and spec["quote"] == "USD"
        assert spec["asset_class"] == "forex"
        assert spec["min_volume"] == "1"
        assert spec["max_volume"] == "100000000"
        # Fields the provider metadata does not carry are listed, never
        # silently defaulted:
        assert spec["unmapped_required_fields"] == ["lot_step", "account_currency"]
        # The explicit mapping VALIDATES once the caller supplies them.
        complete = {
            key: value for key, value in spec.items()
            if key != "unmapped_required_fields"
        }
        complete["lot_step"] = "1"
        complete["account_currency"] = "USD"
        validated = InstrumentSpec.model_validate(complete)
        assert validated.pip_size == __import__("decimal").Decimal("0.0001")

    def test_jpy_and_cross_pair_pips(self, oanda_server):
        routes, base = oanda_server
        routes["/v3/instruments/USD_JPY"] = (
            200,
            {"instrument": {
                "name": "USD_JPY", "displayName": "USD/JPY",
                "pipLocation": -2, "displayPrecision": 3,
            }},
            None,
        )
        routes["/v3/instruments/EUR_GBP"] = (
            200,
            {"instrument": {
                "name": "EUR_GBP", "displayName": "EUR/GBP",
                "pipLocation": -4, "displayPrecision": 5,
            }},
            None,
        )
        provider = make_provider(base)
        jpy = provider.instrument_spec("USDJPY")
        assert jpy["pip_size"] == "0.01"          # pipLocation -2
        assert jpy["tick_size"] == "0.001"       # displayPrecision 3
        cross = provider.instrument_spec("EURGBP")
        assert cross["pip_size"] == "0.0001"
        assert cross["tick_size"] == "0.00001"
        assert cross["base"] == "EUR" and cross["quote"] == "GBP"
        # Data parity: the same 1-pip math on USDJPY and EURGBP works.
        assert float(jpy["pip_size"]) == 10 ** -2
        assert float(cross["pip_size"]) == 10 ** -4


class TestErrorTaxonomy:
    def test_rate_limit_maps_with_retry_after(self, oanda_server):
        routes, base = oanda_server
        routes[f"/v3/accounts/{ACCOUNT}/pricing?instruments=EUR_USD"] = (
            429, {"errorMessage": "too many requests"}, {"Retry-After": "3"},
        )
        provider = make_provider(base)
        with pytest.raises(ProviderRateLimitedError):
            provider.fetch_quote("EURUSD")

    def test_auth_failure_is_redacted(self, oanda_server):
        routes, base = oanda_server
        routes[f"/v3/accounts/{ACCOUNT}/pricing?instruments=EUR_USD"] = (
            401, {"errorMessage": f"token {TOKEN} invalid"}, None,
        )
        provider = make_provider(base)
        with pytest.raises(ProviderFailureError) as exc_info:
            provider.fetch_quote("EURUSD")
        message = str(exc_info.value)
        assert TOKEN not in message                # redaction
        assert "401" in message
        # The provider's own error text (which embedded the token) is also
        # not propagated verbatim.
        assert "token" in message.lower() or "credentials" in message.lower()

    def test_unknown_instrument_maps_to_invalid_input(self, oanda_server):
        routes, base = oanda_server
        routes[f"/v3/accounts/{ACCOUNT}/pricing?instruments=EUR_USD"] = (
            400,
            {"errorMessage": "invalid instrument"},
            {"RequestID": "44"},
        )
        provider = make_provider(base)
        with pytest.raises(InvalidInputError) as exc_info:
            provider.fetch_quote("EURUSD")
        details = exc_info.value.details
        assert details["request_id"] == "44"      # request ID surfaced

    def test_server_error_is_retryable_with_request_id(self, oanda_server):
        routes, base = oanda_server
        routes["/v3/instruments/EUR_USD/candles?price=M&granularity=M1&count=5"] = (
            503, {"errorMessage": "unavailable"}, {"RequestID": "45"},
        )
        provider = make_provider(base)

        with pytest.raises(ProviderFailureError) as exc_info:
            provider.fetch_candles("EURUSD", Timeframe.M1, 5)
        assert exc_info.value.retryable is True
        assert exc_info.value.details["request_id"] == "45"


class TestToolIntegration:
    def test_quote_and_candles_persist_with_provider_provenance(self, oanda_app):
        client, routes = oanda_app
        routes[f"/v3/accounts/{ACCOUNT}/pricing?instruments=EUR_USD"] = (
            200, pricing_body(), {"RequestID": "46"},
        )
        routes["/v3/instruments/EUR_USD/candles?price=M&granularity=M1&count=5"] = (
            200,
            {"instrument": "EUR_USD", "granularity": "M1", "candles": [
                candle("2026-12-31T11:59:00Z", "1.0485", "1.0495", "1.0480",
                       "1.0488", True),
            ]},
            None,
        )
        # Bootstrap admin token via settings
        response = client.get(
            "/api/v1/tools", headers={"Authorization": "Bearer x"}
        )
        assert response.status_code == 401  # no token configured -> 401
        # Use a real user with market:read
        from .conftest import make_user

        alice = make_user(client.app, "alice")
        quote = client.post(
            "/api/v1/tools/market.quote/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {"instrument": "EURUSD"}},
        )
        assert quote.status_code == 200, quote.text
        output = quote.json()["output"]
        assert output["instrument"] == "EURUSD"
        assert output["quality"] == "live"
        assert output["reference_rate"] is False
        candles = client.post(
            "/api/v1/tools/market.candles/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {"instrument": "EURUSD", "timeframe": "1m",
                            "limit": 5}},
        )
        assert candles.status_code == 200, candles.text
        with client.app.state.session_factory() as db:
            rows = list(db.scalars(select(MarketObservation)))
            assert all(row.provider == "oanda" for row in rows)
            kinds = {row.payload["kind"] for row in rows}
            assert kinds == {"quote", "candle"}

    def test_health_and_capability_surface_oanda(self, oanda_app):
        client, _routes = oanda_app
        from .conftest import make_user

        alice = make_user(client.app, "alice")
        health = client.post(
            "/api/v1/tools/market.health/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {}},
        ).json()["output"]
        capability = health["capability"]
        assert capability["name"] == "oanda"
        assert capability["asset_classes"] == ["forex", "metals"]
        assert capability["streaming"] is False
        assert capability["transport"] == "rest polling"
        assert "practice" in health["detail"]

    def test_unconfigured_without_token_is_honest(self, tmp_path, oanda_server):
        _routes, base = oanda_server
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/unconf.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            market_data_provider="oanda",
            market_data_base_url=base,
        )
        app = create_app(settings)
        with TestClient(app) as client:
            from .conftest import make_user

            alice = make_user(client.app, "alice")
            response = client.post(
                "/api/v1/tools/market.quote/invoke",
                headers={"Authorization": f"Bearer {alice['token']}"},
                json={"input": {"instrument": "EURUSD"}},
            )
            assert response.status_code == 503
            error = response.json()["error"]
            assert error["code"] == "tool_unconfigured"
            assert "API key" in error["details"]["hint"]
        app.state.market_stream.stop()
