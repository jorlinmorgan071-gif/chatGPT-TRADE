"""Market tools against a local stub provider server (offline, deterministic).

Covers the honest behaviours: real fetch/persist/event flow, provider
failures (rate limit, 5xx, malformed payloads), input errors, circuit
breaker via tool status, keyless provider status, health reporting.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import EventRecord, MarketObservation

from .conftest import auth, make_user

Route = tuple[int, object, dict[str, str] | None]


def make_stub_server(routes: dict[str, Route]) -> tuple[ThreadingHTTPServer, str]:
    """Stub JSON server backed by a live-mutable routes dict.

    Keys are ``path?query``; values are (status, body, headers). ``body`` may
    be a callable receiving the query params dict (evaluated per request).
    """

    class DynamicHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            key = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            route = routes.get(key)
            if route is None:
                status, body, headers = 404, {"error": f"no stub route for {key}"}, None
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

    server = ThreadingHTTPServer(("127.0.0.1", 0), DynamicHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture()
def stub_app(tmp_path):
    """(client, routes): app with provider=binance pointed at the stub."""
    routes: dict[str, Route] = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/market.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=5.0,
        market_data_provider="binance",
        market_data_base_url=base_url,
        market_observations_retention=100,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, routes
    server.shutdown()
    server.server_close()


def ms_now() -> int:
    # Aware UTC: naive .timestamp() would be interpreted in the local zone.
    return int(datetime.now(UTC).timestamp() * 1000)


def stub_time_body(_params: dict) -> dict:
    return {"serverTime": ms_now()}


def book(bid: str, ask: str) -> dict:
    return {"symbol": "BTCUSDT", "bidPrice": bid, "askPrice": ask}


def klines_row(open_ms: int, o: str, h: str, low: str, c: str, v: str) -> list:
    return [open_ms, o, h, low, c, v, open_ms + 3_599_999, "1", "1", "1", "1", "0"]


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke",
        headers=auth(user),
        json={"input": payload},
    )


class TestMarketQuote:
    def test_quote_fetch_persist_event_flow(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        fixed_ms = ms_now()
        routes["/api/v3/time"] = (200, {"serverTime": fixed_ms}, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            200, book("100.0", "100.2"), None,
        )

        response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["instrument"] == "BTCUSDT"
        assert output["bid"] == 100.0
        assert output["ask"] == 100.2
        assert output["mid"] == pytest.approx(100.1)
        assert output["provider"] == "binance"
        assert output["quality"] == "live"
        assert output["inserted"] is True
        # timestamp is the provider's server time (truthful), not our clock
        from datetime import UTC, datetime

        expected = datetime.fromtimestamp(fixed_ms / 1000.0, tz=UTC).replace(
            tzinfo=None
        ).isoformat()
        assert output["timestamp"] == expected

        # persisted observation + event, scoped to the caller
        app = client.app
        with app.state.session_factory() as db:
            rows = list(db.scalars(select(MarketObservation)))
            assert len(rows) == 1
            assert rows[0].payload["kind"] == "quote"
            events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "MARKET_DATA_UPDATED")
                )
            )
            assert len(events) == 1
            assert events[0].actor_user_id == alice["user_id"]
            assert events[0].payload["instrument"] == "BTCUSDT"

        # second identical fetch (same server time) is idempotent
        response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        assert response.json()["output"]["inserted"] is False

    def test_unknown_symbol_is_422(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=NOPEUSDT"] = (
            400, {"code": -1121, "msg": "Invalid symbol."}, None,
        )
        response = invoke(client, alice, "market.quote", {"instrument": "NOPEUSDT"})
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_failed"

    def test_rate_limit_is_honest_503(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            429, {"code": 0, "msg": "too many requests"}, {"Retry-After": "3"},
        )
        response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        assert response.status_code == 503
        error = response.json()["error"]
        assert error["code"] == "provider_failure"
        assert error["details"]["retry_after_seconds"] == 3.0

    def test_provider_5xx_is_honest_503(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (500, {"msg": "boom"}, None)
        response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "provider_failure"

    def test_malformed_quote_is_rejected_never_stored(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            200, book("101.0", "100.5"), None,  # crossed market
        )
        response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        assert response.status_code == 503
        assert "malformed observation" in response.json()["error"]["message"]
        with client.app.state.session_factory() as db:
            assert list(db.scalars(select(MarketObservation))) == []

    def test_circuit_breaker_opens_and_tool_reports_degraded(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (500, {"msg": "down"}, None)
        for _ in range(3):
            response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
            assert response.status_code == 503
        tools = {
            t["name"]: t for t in client.get("/api/v1/tools", headers=auth(alice)).json()
        }
        assert tools["market.quote"]["status"] == "degraded"
        # While degraded the tool refuses to serve (no network call, no fake data).
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (200, book("1", "2"), None)
        response = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        assert response.status_code == 503
        error = response.json()["error"]
        assert error["code"] == "tool_unconfigured"
        assert error["details"]["status"] == "degraded"

    def test_health_reports_provider_state(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (200, book("1", "2"), None)
        invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        response = invoke(client, alice, "market.health", {})
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["provider"] == "binance"
        assert output["status"] == "operational"
        assert output["last_success_at"] is not None
        assert output["polling_only"] is True
        assert output["supports_streaming"] is False


class TestMarketCandles:
    def test_candles_flow_with_developing_candle(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        hour_ms = 3_600_000
        base_ms = int(datetime.now(UTC).timestamp() * 1000) - 3 * hour_ms
        # Third candle opened 30 minutes ago → still developing.
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=3"] = (
            200,
            [
                klines_row(base_ms, "10", "12", "9", "11", "5"),
                klines_row(base_ms + hour_ms, "11", "13", "10", "12", "6"),
                klines_row(base_ms + int(2.5 * hour_ms), "12", "14", "11", "13", "7"),
            ],
            None,
        )
        response = invoke(
            client, alice, "market.candles",
            {"instrument": "BTCUSDT", "timeframe": "1h", "limit": 3},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["instrument"] == "BTCUSDT"
        assert output["timeframe"] == "1h"
        assert output["provider"] == "binance"
        assert len(output["candles"]) == 3
        assert output["candles"][0]["complete"] is True
        assert output["candles"][1]["complete"] is True
        assert output["candles"][2]["complete"] is False  # developing candle
        assert output["freshness"]["count"] == 3
        assert output["freshness"]["inserted_count"] == 3
        assert output["freshness"]["latest_complete"] is False
        with client.app.state.session_factory() as db:
            rows = list(
                db.scalars(
                    select(MarketObservation).where(MarketObservation.timeframe == "1h")
                )
            )
            assert len(rows) == 3
            events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "MARKET_DATA_UPDATED")
                )
            )
            assert len(events) == 1
            assert events[0].payload["kind"] == "candles"

    def test_out_of_order_klines_rejected(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        hour_ms = 3_600_000
        base_ms = int(datetime.now(UTC).timestamp() * 1000) - 3 * hour_ms
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=2"] = (
            200,
            [
                klines_row(base_ms + hour_ms, "11", "13", "10", "12", "6"),
                klines_row(base_ms, "10", "12", "9", "11", "5"),
            ],
            None,
        )
        response = invoke(
            client, alice, "market.candles",
            {"instrument": "BTCUSDT", "timeframe": "1h", "limit": 2},
        )
        assert response.status_code == 503
        assert "out_of_order" in response.json()["error"]["message"]

    def test_empty_series_is_honest_empty_response(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"] = (200, [], None)
        response = invoke(
            client, alice, "market.candles",
            {"instrument": "BTCUSDT", "timeframe": "1h", "limit": 100},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["candles"] == []
        assert output["freshness"]["count"] == 0


class TestMarketObservationsTool:
    def test_lists_persisted_observations(self, stub_app):
        client, routes = stub_app
        alice = make_user(client.app, "alice")
        routes["/api/v3/time"] = (200, stub_time_body, None)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (200, book("1", "2"), None)
        invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
        response = invoke(client, alice, "market.observations", {"kind": "quote"})
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["count"] == 1
        assert output["observations"][0]["instrument"] == "BTCUSDT"
        assert output["observations"][0]["kind"] == "quote"
        assert output["retention_per_instrument"] == 100


class TestStatuses:
    def test_keyless_provider_operational_without_api_key(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/keyless.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            market_data_provider="binance",  # no api key: binance is keyless
            bootstrap_admin_token="boot-token-123",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            headers = {"Authorization": "Bearer boot-token-123"}
            tools = {
                t["name"]: t for t in client.get("/api/v1/tools", headers=headers).json()
            }
            assert tools["market.quote"]["status"] == "operational"
            assert tools["market.candles"]["status"] == "operational"
            health = client.get("/health/ready").json()
            market = next(c for c in health["components"] if c["name"] == "market_data")
            assert market["status"] == "operational"

    def test_market_tool_statuses_with_provider(self, stub_app):
        client, _routes = stub_app
        alice = make_user(client.app, "alice")
        tools = {
            t["name"]: t
            for t in client.get("/api/v1/tools", headers=auth(alice)).json()
        }
        assert tools["market.quote"]["status"] == "operational"
        assert tools["market.candles"]["status"] == "operational"
        assert tools["market.health"]["status"] == "operational"
        assert tools["market.observations"]["status"] == "operational"
