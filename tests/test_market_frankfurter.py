"""Frankfurter forex provider: reference rates, honest quality labels.

Deterministic offline tests against a local stub of the official v2 API,
plus opt-in live tests against the real service. Verifies: reference-rate
quote semantics (bid==ask==rate, reference flag, delayed quality,
conservative date timestamp), daily-only candles (degenerate but truthful,
weekend gaps handled, duplicates normalised), unsupported-timeframe
refusal, error mapping (422 invalid currency), capability matrix surface,
tool-level persistence provenance and health.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import EventRecord, MarketObservation
from moneypulator.market_data.contracts import DataQuality
from moneypulator.market_data.frankfurter import (
    FrankfurterProvider,
    _parse_pair,
    _publication_datetime,
)
from moneypulator.market_data.provider import ProviderFailureError

from .conftest import auth  # noqa: F401 - shared helpers convention

Route = tuple[int, object, dict[str, str] | None]


def make_stub_server(routes: dict[str, Route]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            key = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            route = routes.get(key)
            if route is None:
                status, body, headers = 404, {"status": 404, "message": f"no stub {key}"}, None
            else:
                status, body, headers = route
            if callable(body):
                params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
                body = body(params)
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


@pytest.fixture()
def fx_app(tmp_path):
    routes: dict[str, Route] = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/fx.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=5.0,
        market_data_provider="frankfurter",
        market_data_base_url=base_url,
        market_observations_retention=100,
        bootstrap_admin_token="fx-admin-token",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, routes, base_url
    server.shutdown()
    server.server_close()


def invoke(client, token, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke",
        headers={"Authorization": f"Bearer {token}"},
        json={"input": payload},
    )


def rate_row(day: str, base: str, quote: str, rate: float) -> dict:
    return {"date": day, "base": base, "quote": quote, "rate": rate}


class TestPairParsing:
    def test_majors_and_crosses(self):
        assert _parse_pair("EURUSD") == ("EUR", "USD")
        assert _parse_pair("usdjpy") == ("USD", "JPY")
        assert _parse_pair("GBPJPY") == ("GBP", "JPY")
        assert _parse_pair("XAUUSD") == ("XAU", "USD")

    def test_invalid_instruments_rejected(self):
        from moneypulator.errors import InvalidInputError

        for bad in ("EUR", "EURO", "EUR-USD", "EURUSDX", "BTCUSDT"):
            with pytest.raises(InvalidInputError):
                _parse_pair(bad)

    def test_publication_datetime_is_midnight_utc(self):
        parsed = _publication_datetime("2026-12-30")
        assert (parsed.year, parsed.month, parsed.day) == (2026, 12, 30)
        assert (parsed.hour, parsed.minute) == (0, 0)


class TestQuote:
    def test_reference_rate_quote_semantics(self, fx_app):
        client, routes, base = fx_app
        routes["/v2/rates?base=EUR&quotes=USD"] = (
            200, [rate_row("2026-12-30", "EUR", "USD", 1.0597)], None,
        )
        provider = FrankfurterProvider(base_url=base)
        quote = provider.fetch_quote("EURUSD")
        assert quote.provider == "frankfurter"
        assert quote.bid == pytest.approx(1.0597)
        assert quote.ask == pytest.approx(1.0597)
        assert quote.mid == pytest.approx(1.0597)
        assert quote.reference_rate is True
        assert quote.quality is DataQuality.DELAYED
        assert quote.timestamp.isoformat().startswith("2026-12-30T00:00:00")

    def test_unknown_currency_maps_to_422(self, fx_app):
        client, routes, base = fx_app
        routes["/v2/rates?base=ZZZ&quotes=USD"] = (
            422, {"status": 422, "message": "invalid currency: ZZZ"}, None,
        )
        provider = FrankfurterProvider(base_url=base)
        from moneypulator.errors import InvalidInputError

        with pytest.raises(InvalidInputError):
            provider.fetch_quote("ZZZUSD")

    def test_malformed_payload_is_provider_failure(self, fx_app):
        client, routes, base = fx_app
        routes["/v2/rates?base=EUR&quotes=USD"] = (200, [], None)
        provider = FrankfurterProvider(base_url=base)
        with pytest.raises(ProviderFailureError):
            provider.fetch_quote("EURUSD")

    def test_non_positive_rate_is_provider_failure(self, fx_app):
        client, routes, base = fx_app
        routes["/v2/rates?base=EUR&quotes=USD"] = (
            200, [rate_row("2026-12-30", "EUR", "USD", 0.0)], None,
        )
        provider = FrankfurterProvider(base_url=base)
        with pytest.raises(ProviderFailureError):
            provider.fetch_quote("EURUSD")


class TestCandles:
    def test_daily_candles_are_degenerate_but_truthful(self, fx_app):
        client, routes, base = fx_app
        # A realistic timeseries: business days only, weekend gap. The stub
        # key must match the provider's computed window (limit*1.6 + 4 days
        # back from today).
        from datetime import date, timedelta

        start = (date.today() - timedelta(days=20)).isoformat()
        today = date.today().isoformat()
        routes[f"/v2/rates?base=EUR&quotes=USD&from={start}&to={today}"] = (
            200,
            [
                rate_row("2026-12-01", "EUR", "USD", 1.0907),
                rate_row("2026-12-02", "EUR", "USD", 1.0856),
                rate_row("2026-12-03", "EUR", "USD", 1.0827),
                # 04-06 = weekend: no publications
                rate_row("2026-12-07", "EUR", "USD", 1.0865),
            ],
            None,
        )
        provider = FrankfurterProvider(base_url=base)
        from moneypulator.market_data.contracts import Timeframe

        series = provider.fetch_candles("EURUSD", Timeframe.D1, 10)
        assert series.timeframe is Timeframe.D1
        assert series.quality is DataQuality.DELAYED
        assert len(series.candles) == 4
        candle = series.candles[0]
        assert candle.open == candle.high == candle.low == candle.close
        assert candle.volume == 0.0
        assert candle.complete is True
        # weekend gap is preserved (ascending, no fabricated days)
        days = [c.opened_at.day for c in series.candles]
        assert days == [1, 2, 3, 7]

    def test_duplicate_publications_are_normalised(self, fx_app):
        client, routes, base = fx_app
        from datetime import date, timedelta

        start = (date.today() - timedelta(days=20)).isoformat()
        today = date.today().isoformat()
        routes[f"/v2/rates?base=EUR&quotes=USD&from={start}&to={today}"] = (
            200,
            [
                rate_row("2026-12-02", "EUR", "USD", 1.0856),
                rate_row("2026-12-01", "EUR", "USD", 1.0907),  # out of order
                rate_row("2026-12-01", "EUR", "USD", 1.0907),  # duplicate
            ],
            None,
        )
        provider = FrankfurterProvider(base_url=base)
        from moneypulator.market_data.contracts import Timeframe

        series = provider.fetch_candles("EURUSD", Timeframe.D1, 10)
        assert len(series.candles) == 2
        assert [c.opened_at.day for c in series.candles] == [1, 2]

    def test_intraday_timeframe_refused(self, fx_app):
        _client, _routes, base = fx_app
        provider = FrankfurterProvider(base_url=base)
        from moneypulator.errors import InvalidInputError
        from moneypulator.market_data.contracts import Timeframe

        for timeframe in (Timeframe.M1, Timeframe.H1, Timeframe.W1):
            with pytest.raises(InvalidInputError, match="DAILY reference rates only"):
                provider.fetch_candles("EURUSD", timeframe, 10)


class TestCapabilityMatrix:
    def test_provider_declares_capabilities(self, fx_app):
        _client, _routes, base = fx_app
        provider = FrankfurterProvider(base_url=base)
        assert provider.asset_classes == frozenset({"forex", "metals"})
        assert provider.auth.startswith("none")
        assert provider.official_docs == "https://frankfurter.dev/"
        assert "NOT for live trading" in provider.intended_use
        assert provider.supports_streaming is False
        assert "1d" in {tf.value for tf in provider.supported_timeframes}

    def test_health_surfaces_capability_and_reference_use(self, fx_app):
        client, routes, base = fx_app
        token = "fx-admin-token"
        routes["/v2/rates?base=EUR&quotes=USD"] = (
            200, [rate_row("2026-12-30", "EUR", "USD", 1.0597)], None,
        )
        quote = invoke(client, token, "market.quote", {"instrument": "EURUSD"})
        assert quote.status_code == 200, quote.text
        health = invoke(client, token, "market.health", {}).json()["output"]
        assert health["provider"] == "frankfurter"
        capability = health["capability"]
        assert capability["asset_classes"] == ["forex", "metals"]
        assert capability["timeframes"] == ["1d"]
        assert capability["streaming"] is False
        assert capability["transport"] == "rest polling"
        assert "NOT for live trading" in capability["intended_use"]

    def test_tools_listing_shows_provider_operational(self, fx_app):
        client, _routes, base = fx_app
        tools = {
            t["name"]: t
            for t in client.get(
                "/api/v1/tools", headers={"Authorization": "Bearer fx-admin-token"}
            ).json()
        }
        assert tools["market.quote"]["status"] == "operational"
        assert tools["market.candles"]["status"] == "operational"


class TestToolPersistence:
    def test_quote_persists_reference_provenance_and_events(self, fx_app):
        client, routes, base = fx_app
        token = "fx-admin-token"
        routes["/v2/rates?base=EUR&quotes=USD"] = (
            200, [rate_row("2026-12-30", "EUR", "USD", 1.0597)], None,
        )
        response = invoke(client, token, "market.quote", {"instrument": "EURUSD"})
        assert response.status_code == 200, response.text
        output = response.json()["output"]
        assert output["quality"] == "delayed"
        assert output["reference_rate"] is True
        assert output["spread"] == 0.0
        with client.app.state.session_factory() as db:
            rows = list(db.scalars(select(MarketObservation)))
            assert len(rows) == 1
            payload = rows[0].payload
            assert payload["reference_rate"] is True
            assert payload["spread"] == 0
            assert payload["quality"] == "delayed"
            events = list(
                db.scalars(
                    select(EventRecord).where(
                        EventRecord.name == "MARKET_DATA_UPDATED"
                    )
                )
            )
            assert len(events) == 1
            assert events[0].payload["instrument"] == "EURUSD"

    def test_candles_tool_refuses_intraday_timeframe(self, fx_app):
        client, _routes, base = fx_app
        response = invoke(
            client, "fx-admin-token", "market.candles",
            {"instrument": "EURUSD", "timeframe": "1h", "limit": 10},
        )
        assert response.status_code == 422
        # Honest refusal from the service guard (same meaning as the
        # provider's own message).
        assert "not supported by provider 'frankfurter'" in (
            response.json()["error"]["message"]
        )


class TestStatuses:
    def test_unknown_provider_name_stays_unavailable(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/unknown.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            market_data_provider="somefx",
            bootstrap_admin_token="boot",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            tools = {
                t["name"]: t
                for t in client.get(
                    "/api/v1/tools", headers={"Authorization": "Bearer boot"}
                ).json()
            }
            assert tools["market.quote"]["status"] == "unavailable"
