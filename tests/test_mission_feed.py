"""Mission feed realism (Mission 05): clock drift, partial data gaps,
feed switch via semantic failover.

All deterministic and offline (stub providers; test doubles clearly named):
- clock drift: provider candles opening in the FUTURE pause the mission
  with the precise reason (never risk-assessed on future data);
- partial data gaps: intervals missing inside the observed window are
  COUNTED and journalled (window_gaps) - recorded, never silently
  backfilled by the tick itself;
- feed switch: a failing primary mid-mission with a semantically
  compatible failover candidate keeps the mission running; the
  observation provider field shows the server that actually served.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import DemoMissionEventRow, MarketObservation
from moneypulator.market_data import service as service_module
from moneypulator.market_data.binance import BinanceProvider

from .conftest import make_user
from .test_mission_advance import _candles_to_klines, make_stub_server
from .test_mission_runner import (
    create_account,
    create_and_start,
    invoke,
    seed_market,
    window_base_ms,  # noqa: F401 - shared helper convention
)

HOUR = 3_600_000


class MirrorBinance(BinanceProvider):
    """TEST-ONLY provider (clearly named): a mirror of the binance driver
    with its own name, used as a semantically compatible failover target."""

    name = "binance-mirror"


@pytest.fixture()
def feed_app(tmp_path):
    primary_routes: dict = {}
    primary_server, primary_base = make_stub_server(primary_routes)
    mirror_routes: dict = {}
    mirror_server, mirror_base = make_stub_server(mirror_routes)
    MirrorBinance.DEFAULT_BASE_URL = mirror_base
    service_module.PROVIDER_CLASSES["binance-mirror"] = MirrorBinance
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/feed.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=10.0,
        market_data_provider="binance",
        market_data_base_url=primary_base,
        market_data_failover_providers="binance-mirror",
        demo_broker="paper-simulated",
        paper_spread=Decimal("0.02"),
        paper_slippage=Decimal("0.01"),
        paper_commission_per_unit=Decimal("0.25"),
    )
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            yield client, primary_routes, mirror_routes
    finally:
        del service_module.PROVIDER_CLASSES["binance-mirror"]
        primary_server.shutdown()
        primary_server.server_close()
        mirror_server.shutdown()
        mirror_server.server_close()


def observation_events(client: TestClient, mission_id: str) -> list:
    with client.app.state.session_factory() as db:
        return list(db.scalars(
            select(DemoMissionEventRow).where(
                DemoMissionEventRow.mission_id == mission_id,
                DemoMissionEventRow.kind == "observation",
            )
        ))


class TestClockDrift:
    def test_future_candles_pause_the_mission_precisely(self, tmp_path):
        # OANDA honors the provider's own `complete` flag, so a candle
        # with a FUTURE timestamp genuinely reaches the drift guard.
        from .test_market_oanda import make_stub_server as _oanda_stub

        routes: dict = {}
        server, base = _oanda_stub(routes)
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/drift.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1000,
            rate_limit_window_seconds=60,
            log_level="warning",
            tool_timeout_seconds=10.0,
            market_data_provider="oanda",
            market_data_api_key="t",
            market_data_base_url=base,
            oanda_account_id="ACC",
            demo_broker="paper-simulated",
        )
        app = create_app(settings)
        try:
            with TestClient(app) as client:
                alice = make_user(client.app, "alice")
                invoke(client, alice, "risk.limits.set", {
                    "min_trade_interval_seconds": 0,
                    "max_position_value": 100000.0,
                    "max_aggregate_exposure": 100000.0,
                })
                account = create_account(client, alice)
                config = {
                    "instrument": "EURUSD", "timeframe": "1h",
                    "candles_limit": 50, "risk_pct": 0.01,
                    "instrument_spec": {
                        "symbol": "EURUSD", "asset_class": "forex",
                        "base": "EUR", "quote": "USD", "contract_size": "1",
                        "tick_size": "0.00001", "pip_size": "0.0001",
                        "lot_step": "1", "min_volume": "1",
                        "max_volume": "100000000",
                        "price_precision": 5, "volume_precision": 0,
                        "account_currency": "USD",
                        "quote_to_account_rate": "1",
                    },
                }
                mission = invoke(client, alice, "demo.mission.create", {
                    "demo_account_id": account["id"], "name": "drift mission",
                    "strategy_name": "trend_following", "config": config,
                }).json()["output"]
                invoke(client, alice, "demo.mission.start",
                       {"mission_id": mission["id"]})

                # Absolute timestamps (never hour-mod arithmetic, which
                # breaks across midnight): six hours ending 3h in the
                # future, strictly increasing, all marked complete by the
                # provider so they reach the drift guard.
                now = datetime.now(UTC)
                future_open = (now.replace(minute=0, second=0, microsecond=0)
                               + timedelta(hours=3))
                rows = []
                for i in range(6):
                    opened = future_open - timedelta(hours=5 - i)
                    rows.append({
                        "time": opened.strftime("%Y-%m-%dT%H:00:00Z"),
                        "volume": 10, "complete": True,
                        "mid": {"o": "1.0400", "h": "1.0420",
                                "l": "1.0390", "c": f"{1.0400 + i * 0.0002:.4f}"},
                    })
                routes["/v3/instruments/EUR_USD/candles?price=M&granularity=H1&count=50"] = (
                    200,
                    {"instrument": "EUR_USD", "granularity": "H1", "candles": rows},
                    None,
                )
                result = invoke(client, alice, "demo.mission.tick",
                               {"mission_id": mission["id"]}).json()["output"]
                reason = result.get("paused_reason") or ""
                assert "future" in reason.lower()
                assert "clock" in reason.lower() or "drift" in reason.lower()
                view = invoke(client, alice, "demo.mission.get",
                              {"mission_id": mission["id"]}).json()["output"]
                assert view["state"] == "paused"
                assert "future" in (view["state_reason"] or "").lower()
        finally:
            app.state.market_stream.stop()
            server.shutdown()
            server.server_close()


def _kline_row(open_ms: int, close: float) -> list:
    from .test_mission_advance import kline as _stub_kline

    return _stub_kline(open_ms, close - 0.15,
                       max(close - 0.15, close) + 0.2,
                       min(close - 0.15, close) - 0.2, close)


class TestPartialDataGaps:
    def test_window_gaps_are_counted_and_journalled(self, feed_app):
        client, routes, _mirror_routes = feed_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        # Contiguous window EXCEPT one missing hour in the middle (index 2
        # absent): a partial data gap the tick must RECORD, not hide.
        base = window_base_ms(40)
        closes = [100.0 + i * 0.2 for i in range(40)]
        rows_all = _candles_to_klines(closes, base)
        rows = [row for i, row in enumerate(rows_all) if i != 2]
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"] = (
            200, rows, None,
        )
        result = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        assert result.get("tick_id") is not None  # the tick ran
        events = observation_events(client, mission["id"])
        assert events, "the observation snapshot must be journalled"
        snapshot = events[-1].payload or {}
        assert snapshot.get("window_gaps") == 1


class TestFeedSwitch:
    def test_failing_primary_switches_to_compatible_mirror(self, feed_app):
        client, routes, mirror_routes = feed_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])

        # Tick 1: healthy primary.
        seed_market(routes)
        first = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        assert first.get("tick_id") is not None
        with client.app.state.session_factory() as db:
            providers = {
                row.provider for row in db.scalars(
                    select(MarketObservation).where(
                        MarketObservation.instrument == "BTCUSDT"
                    )
                )
            }
        assert providers == {"binance"}

        # The primary FAILS mid-mission; the mirror (same semantics) serves
        # the same real-time window shape.
        seed_market(mirror_routes)
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"] = (
            500, {"code": 0, "msg": "primary outage"}, None,
        )

        # 1. The market surface switches to the mirror (visible provider).
        candles = invoke(client, alice, "market.candles",
                         {"instrument": "BTCUSDT", "timeframe": "1h",
                          "limit": 100}).json()["output"]
        assert candles["provider"] == "binance-mirror"

        # 2. The running mission's next tick stays idempotent on the
        # mirror feed: same closed candle -> honest duplicate, no new
        # orders or journal entries.
        second = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        assert second.get("duplicate") is True
        assert second.get("tick_id") == first["tick_id"]
        view = invoke(client, alice, "demo.mission.get",
                      {"mission_id": mission["id"]}).json()["output"]
        assert view["state"] == "running"

        # 3. A FRESH mission on the switched feed runs its first tick
        # end-to-end on mirror data.
        mission_b = create_and_start(client, alice, account["id"])
        third = invoke(client, alice, "demo.mission.tick",
                      {"mission_id": mission_b["id"]}).json()["output"]
        assert third.get("tick_id") is not None
        assert third.get("duplicate") is False
        with client.app.state.session_factory() as db:
            mirror_rows_obs = [
                row for row in db.scalars(
                    select(MarketObservation).where(
                        MarketObservation.provider == "binance-mirror"
                    )
                )
            ]
        assert mirror_rows_obs, "the feed switch must be visible in the data"

        # 4. The health surface shows the failover.
        health = invoke(client, alice, "market.health", {}).json()["output"]
        assert health["failovers"] >= 1
        assert "binance-mirror" in health["failover_providers"]
