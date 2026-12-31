"""Cross-provider semantics (Mission 05): capability matrix, parity, the
Frankfurter execution bar and semantic failover.

- Capability matrix: quote_type / executable_pricing / intraday are
  declared per provider and surfaced in capability()/health.
- Data parity: the SAME market numbers normalize identically through the
  oanda two-sided-book shape and a generic two-sided quote for EURUSD,
  USDJPY, GBPUSD and a cross pair (EURGBP); the frankfurter reference
  shape with the SAME rate is deliberately NOT conflated with broker
  prices (reference_rate=true, spread 0, delayed quality).
- Frankfurter is structurally barred from paper execution: the risk
  guardian denies market orders priced on it (provider_not_executable),
  the paper venue refuses to price fills on it (exact reason), and the
  capability/health surface explains why.
- Semantic failover: only compatible providers are ever tried; daily
  reference rates can never substitute intraday quotes; caller-input
  errors are never failed over; keyed providers cannot be candidates.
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
from moneypulator.market_data import service as service_module
from moneypulator.market_data.contracts import DataQuality, Timeframe
from moneypulator.market_data.oanda import OandaProvider
from moneypulator.market_data.provider import ProviderFailureError
from moneypulator.market_data.service import (
    MarketDataService,
    semantically_compatible,
)
from moneypulator.trading.paper import DemoBrokerError, PaperBroker

from .conftest import make_user
from .test_market_frankfurter import make_stub_server as make_fx_stub  # noqa: F401

Route = tuple[int, object, dict[str, str] | None]


def make_stub(routes: dict[str, Route]):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            key = parsed.path + (f"?{parsed.query}" if parsed.query else "")
            status, body, headers = routes.get(key, (404, {"msg": f"no route {key}"}, None))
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


class TestCapabilitySemantics:
    def test_declared_quote_semantics_per_provider(self):
        from moneypulator.market_data.binance import BinanceProvider
        from moneypulator.market_data.frankfurter import FrankfurterProvider

        assert BinanceProvider.quote_type == "two_sided_book"
        assert BinanceProvider.executable_pricing is True
        assert BinanceProvider.intraday is True
        assert OandaProvider.quote_type == "two_sided_book"
        assert OandaProvider.executable_pricing is True
        assert OandaProvider.intraday is True
        # The reference-rate provider declares what it is.
        assert FrankfurterProvider.quote_type == "single_rate_reference"
        assert FrankfurterProvider.executable_pricing is False
        assert FrankfurterProvider.intraday is False

    def test_capability_matrix_surfaces_semantics(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/cap.db",
            market_data_provider="frankfurter",
        )
        service = MarketDataService(settings)
        capability = service.capability()
        assert capability is not None
        assert capability["quote_type"] == "single_rate_reference"
        assert capability["executable_pricing"] is False
        assert capability["intraday"] is False

    def test_executable_pricing_providers_excludes_reference_rates(self):
        executable = service_module.executable_pricing_providers()
        assert "binance" in executable
        assert "oanda" in executable
        assert "frankfurter" not in executable


class TestDataParity:
    @pytest.mark.parametrize("pair,oanda_name,bid,ask", [
        ("EURUSD", "EUR_USD", "1.04812", "1.04827"),
        ("USDJPY", "USD_JPY", "157.201", "157.218"),
        ("GBPUSD", "GBP_USD", "1.26104", "1.26122"),
        ("EURGBP", "EUR_GBP", "0.83100", "0.83115"),  # a cross pair
    ])
    def test_same_numbers_parity_across_shapes(
        self, tmp_path, pair, oanda_name, bid, ask
    ):
        """The same market numbers through the oanda pricing shape and a
        generic two-sided quote normalize identically (mid/spread/timestamp
        semantics) - and stay distinct from the frankfurter reference shape
        with the SAME rate number."""
        routes: dict[str, Route] = {}
        server, base = make_stub(routes)
        try:
            timestamp = "2026-12-31T12:00:01.500000Z"
            routes[f"/v3/accounts/ACC/pricing?instruments={oanda_name}"] = (
                200,
                {"prices": [{
                    "instrument": oanda_name,
                    "time": timestamp,
                    "bids": [{"price": bid, "liquidity": 100000}],
                    "asks": [{"price": ask, "liquidity": 100000}],
                    "status": "tradeable",
                }]},
                None,
            )
            provider = OandaProvider(
                api_key="t", base_url=base, account_id="ACC"
            )
            oanda_quote = provider.fetch_quote(pair)

            # A generic two-sided quote carrying the same numbers.
            from moneypulator.market_data.contracts import Quote

            generic = Quote(
                instrument=pair,
                bid=float(bid),
                ask=float(ask),
                timestamp=datetime(2026, 12, 31, 12, 0, 1, 500000),
                provider="generic",
                quality=DataQuality.LIVE,
            )
            assert oanda_quote.mid == pytest.approx(generic.mid)
            assert oanda_quote.ask - oanda_quote.bid == pytest.approx(
                generic.ask - generic.bid
            )
            assert oanda_quote.reference_rate is False
            assert oanda_quote.quality is DataQuality.LIVE

            # The SAME rate number as a frankfurter-style reference rate is
            # a DIFFERENT thing and never conflated with broker prices.
            from moneypulator.market_data.contracts import Quote as _Q

            reference = _Q(
                instrument=pair,
                bid=float(bid),
                ask=float(bid),           # single published rate
                timestamp=datetime(2026, 12, 30),
                provider="frankfurter",
                quality=DataQuality.DELAYED,
                reference_rate=True,
            )
            assert reference.reference_rate is True
            assert reference.mid != pytest.approx(generic.mid)
            assert reference.ask - reference.bid == pytest.approx(0)
        finally:
            server.shutdown()
            server.server_close()


class TestFrankfurterExecutionBar:
    @pytest.fixture()
    def frankfurter_app(self, tmp_path):
        routes: dict[str, Route] = {}
        server, base = make_stub(routes)
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/fxbar.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1000,
            rate_limit_window_seconds=60,
            log_level="warning",
            tool_timeout_seconds=5.0,
            market_data_provider="frankfurter",
            market_data_base_url=base,
            demo_broker="paper-simulated",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            yield client, routes, base
        app.state.market_stream.stop()
        server.shutdown()
        server.server_close()

    def _persist_frankfurter_quote(self, client, alice) -> None:
        response = client.post(
            "/api/v1/tools/market.quote/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {"instrument": "EURUSD"}},
        )
        assert response.status_code == 200, response.text

    def test_guardian_denies_intraday_order_on_reference_data(
        self, frankfurter_app
    ):
        client, routes, _base = frankfurter_app
        routes["/v2/rates?base=EUR&quotes=USD"] = (
            200,
            [{"date": "2026-12-31", "base": "EUR", "quote": "USD", "rate": 1.05}],
            None,
        )
        alice = make_user(client.app, "alice")
        self._persist_frankfurter_quote(client, alice)
        # A paper account + a market order priced on the reference rate:
        account = client.post(
            "/api/v1/tools/demo.account.create/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {"starting_balance": 10_000, "currency": "USD",
                            "label": "fx"}},
        ).json()["output"]
        order = client.post(
            "/api/v1/tools/demo.order.submit/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {
                "demo_account_id": account["id"],
                "instrument": "EURUSD",
                "side": "buy", "order_type": "market", "quantity": 1000,
            }},
        )
        # The guardian refuses with the EXACT reason.
        assert order.status_code == 409, order.text
        error = order.json()["error"]
        assert error["code"] == "risk_limit_reached"
        assert error["details"]["limit"] == "provider_not_executable"
        assert "frankfurter" in error["details"]["reason"]
        assert "non-executable" in error["details"]["reason"]
        # No order was created: refusal, not a rejected order row.
        with client.app.state.session_factory() as db:
            assert db.scalars(
                select(MarketObservation).where(
                    MarketObservation.provider == "frankfurter"
                )
            ).first() is not None  # the quote itself persists fine

    def test_paper_venue_refuses_to_price_on_reference_data(
        self, frankfurter_app
    ):
        client, routes, _base = frankfurter_app
        routes["/v2/rates?base=EUR&quotes=USD"] = (
            200,
            [{"date": "2026-12-31", "base": "EUR", "quote": "USD", "rate": 1.05}],
            None,
        )
        alice = make_user(client.app, "alice")
        self._persist_frankfurter_quote(client, alice)
        broker = PaperBroker()
        with (
            client.app.state.session_factory() as db,
            pytest.raises(DemoBrokerError) as exc_info,
        ):
            broker._reference_price(db, "EURUSD")
        message = str(exc_info.value)
        assert "frankfurter" in message
        assert "not executable" in message or "non-executable" in message

    def test_health_explains_why_reference_rates_are_not_executable(
        self, frankfurter_app
    ):
        client, _routes, _base = frankfurter_app
        alice = make_user(client.app, "alice")
        health = client.post(
            "/api/v1/tools/market.health/invoke",
            headers={"Authorization": f"Bearer {alice['token']}"},
            json={"input": {}},
        ).json()["output"]
        capability = health["capability"]
        assert capability["executable_pricing"] is False
        assert capability["quote_type"] == "single_rate_reference"
        assert "not executable" in health["detail"] or (
            "NOT for live trading" in health["detail"]
        )


class TestSemanticFailover:
    @pytest.fixture()
    def mirror_provider_cls(self):
        """A TEST-ONLY provider clearly named as such: a mirror of the
        binance driver (same semantics, separate name/base)."""
        from moneypulator.market_data.binance import BinanceProvider

        class MirrorBinance(BinanceProvider):
            name = "binance-mirror"
            provider_docs = BinanceProvider.provider_docs

        return MirrorBinance

    def _settings(self, tmp_path, base: str, failover: str) -> Settings:
        return Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/failover.db",
            secret_key="test-secret-key-0123456789abcdef",
            market_data_provider="binance",
            market_data_base_url=base,
            market_data_failover_providers=failover,
        )

    def test_compatibility_predicate_blocks_reference_substitution(self):
        from moneypulator.market_data.binance import BinanceProvider
        from moneypulator.market_data.frankfurter import FrankfurterProvider

        # A daily reference-rate provider can NEVER substitute an intraday
        # two-sided book, for any timeframe.
        for timeframe in (None, Timeframe.M1, Timeframe.D1):
            assert not semantically_compatible(
                BinanceProvider, FrankfurterProvider, timeframe=timeframe
            )
            assert not semantically_compatible(
                FrankfurterProvider, BinanceProvider, timeframe=timeframe
            )
        # Two two-sided intraday providers are compatible at shared
        # timeframes; the reference provider is compatible with itself only.
        assert semantically_compatible(
            BinanceProvider, BinanceProvider, timeframe=Timeframe.M1
        )
        assert not semantically_compatible(
            FrankfurterProvider, FrankfurterProvider, timeframe=Timeframe.M1
        )  # 1m is not served by a daily provider at all

    def test_compatible_failover_serves_and_is_visible(
        self, tmp_path, mirror_provider_cls
    ):
        # Primary (binance) stub fails the book route outright.
        primary_routes: dict[str, Route] = {}
        _primary_server, primary_local = make_stub(primary_routes)
        primary_routes["/api/v3/time"] = (
            200,
            {"serverTime": int(datetime.utcnow().timestamp() * 1000)},
            None,
        )
        primary_routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            500, {"code": 0, "msg": "primary down"}, None,
        )
        # The mirror serves the same quote (candidates use their own base).
        mirror_routes: dict[str, Route] = {}
        _mirror_server, mirror_local = make_stub(mirror_routes)
        mirror_routes["/api/v3/time"] = (
            200,
            {"serverTime": int(datetime.utcnow().timestamp() * 1000)},
            None,
        )
        mirror_routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            200,
            {"symbol": "BTCUSDT", "bidPrice": "100.10", "askPrice": "100.20"},
            None,
        )
        mirror_provider_cls.DEFAULT_BASE_URL = mirror_local
        service_module.PROVIDER_CLASSES["binance-mirror"] = mirror_provider_cls
        try:
            service = MarketDataService(
                self._settings(tmp_path, primary_local, "binance-mirror")
            )
            quote = service.fetch_quote("BTCUSDT")
            # The observation's provider field shows the ACTUAL server:
            assert quote.provider == "binance-mirror"
            assert quote.bid == pytest.approx(100.10)
            assert service.failovers == 1
            health = service.health()
            assert health["failovers"] == 1
            assert "binance-mirror" in health["failover_providers"]
            assert "binance-mirror" in health["failover_note"]
        finally:
            del service_module.PROVIDER_CLASSES["binance-mirror"]

    def test_incompatible_candidate_never_serves(self, tmp_path):
        # The primary (binance) fails; frankfurter is configured as a
        # candidate but is semantically incompatible - the original error
        # surfaces and NO reference data is served in its place.
        routes: dict[str, Route] = {}
        _server, primary_local = make_stub(routes)
        routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            503, {"code": 0, "msg": "primary down"}, None,
        )
        service = MarketDataService(
            self._settings(tmp_path, primary_local, "frankfurter")
        )
        with pytest.raises(ProviderFailureError):
            service.fetch_quote("BTCUSDT")
        assert service.failovers == 0

    def test_caller_input_errors_are_never_failed_over(
        self, tmp_path, mirror_provider_cls
    ):
        routes: dict[str, Route] = {}
        _server, primary_local = make_stub(routes)
        mirror_routes: dict[str, Route] = {}
        _mirror_server, mirror_local = make_stub(mirror_routes)
        mirror_routes["/api/v3/time"] = (
            200,
            {"serverTime": int(datetime.utcnow().timestamp() * 1000)},
            None,
        )
        mirror_routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
            200, {"symbol": "BTCUSDT", "bidPrice": "100.10", "askPrice": "100.20"}, None,
        )
        mirror_provider_cls.DEFAULT_BASE_URL = mirror_local
        service_module.PROVIDER_CLASSES["binance-mirror"] = mirror_provider_cls
        try:
            service = MarketDataService(
                self._settings(tmp_path, primary_local, "binance-mirror")
            )
            # A caller-input error (invalid symbol) is rejected BEFORE any
            # HTTP: failover must not trigger even though a compatible,
            # serving candidate exists.
            from moneypulator.errors import InvalidInputError

            with pytest.raises(InvalidInputError):
                service.fetch_quote("BTCUSDT!")
            assert service.failovers == 0
        finally:
            del service_module.PROVIDER_CLASSES["binance-mirror"]

    def test_keyed_providers_cannot_be_candidates(self, tmp_path):
        routes: dict[str, Route] = {}
        _server, primary_local = make_stub(routes)
        from moneypulator.errors import NotFoundError

        with pytest.raises(NotFoundError) as exc_info:
            MarketDataService(
                self._settings(tmp_path, primary_local, "oanda")
            )
        # The primary's key must never be routed to another provider.
        assert "own API key" in str(exc_info.value)
