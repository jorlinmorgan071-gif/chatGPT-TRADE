"""Mission performance: Zhimski metrics over paper outcomes, honest labels.

Deterministic offline tests (stub provider + paper venue): trade lifecycle
produces closed and open positions; the performance tool must compute
win_rate/expectancy/profit_factor/drawdown ONLY via Zhimski's stats, persist
performance_metrics rows with source eurelia:paper, journal a summary
(SIMULATED labels, disclaimer, WAIT count, rejection reasons), and mark
open positions with unrealised P&L basis notes.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.common import utcnow
from moneypulator.config import Settings
from moneypulator.db.models import (
    DemoMissionEventRow,
    PerformanceMetric,
)
from moneypulator.db.models import Position as PositionRow

from .conftest import auth, make_user
from .test_mission_advance import (
    VALID_CONFIG,
    create_account,
    create_mission,
    make_stub_server,
    seed_klines,
    tick,
    trending_up,
    window_base_ms,
)


@pytest.fixture()
def perf_app(tmp_path):
    routes: dict = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/perf.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=10.0,
        market_data_provider="binance",
        market_data_base_url=base_url,
        demo_broker="paper-simulated",
        paper_spread=Decimal("0.02"),
        paper_slippage=Decimal("0.01"),
        paper_commission_per_unit=Decimal("0.25"),
    )
    from moneypulator.app import create_app

    app = create_app(settings)
    with TestClient(app) as client:
        yield client, routes
    server.shutdown()
    server.server_close()


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": payload}
    )


class TestPerformance:
    def test_performance_summary_from_paper_outcomes(self, perf_app):
        client, routes = perf_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        seed_klines(routes, trending_up(100, window_base_ms(100)))
        result = tick(client, alice, mission["id"]).json()["output"]
        assert result["action"] == "BUY"

        # Seed a FRESH quote so the direct closing sell passes the
        # guardian's 60s market-order reference window.
        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import persist_quote

        with client.app.state.session_factory() as db:
            persist_quote(
                db,
                Quote(
                    instrument="BTCUSDT", bid=111.9, ask=112.1,
                    timestamp=utcnow(), provider="test-seed",
                ),
            )
            db.commit()
        # Close the ENTIRE mission-opened long: read its quantity first.
        with client.app.state.session_factory() as db:
            open_row = db.scalars(
                select(PositionRow).where(PositionRow.status == "open")
            ).first()
            close_quantity = float(open_row.quantity)
        closed_sell = invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"], "instrument": "BTCUSDT",
            "side": "sell", "order_type": "market", "quantity": close_quantity,
            "instrument_spec": VALID_CONFIG["instrument_spec"],
        })
        assert closed_sell.status_code == 200, closed_sell.text
        with client.app.state.session_factory() as db:
            closed = list(
                db.scalars(
                    select(PositionRow).where(PositionRow.status == "closed")
                )
            )
            assert len(closed) == 1
            assert closed[0].realized_pnl is not None

        perf = invoke(client, alice, "demo.mission.performance",
                     {"mission_id": mission["id"]}).json()["output"]
        assert perf["simulated"] is True
        assert "does not predict live returns" in perf["performance_disclaimer"]
        assert perf["realized_trades"] == 1
        assert perf["metrics_source"] == "zhimski:trading.stats (deterministic)"
        assert set(perf["metrics"]) >= {
            "win_rate", "expectancy", "profit_factor", "max_drawdown_pct"
        }
        assert perf["metrics"]["win_rate"] in (0.0, 1.0)
        assert perf["wait_count"] >= 0
        with client.app.state.session_factory() as db:
            rows = list(
                db.scalars(
                    select(PerformanceMetric).where(
                        PerformanceMetric.user_id == alice["user_id"]
                    )
                )
            )
            assert {row.metric_name for row in rows} >= {"win_rate", "expectancy"}
            assert all(row.source == "eurelia:paper" for row in rows)
            journal = list(
                db.scalars(
                    select(DemoMissionEventRow).where(
                        DemoMissionEventRow.mission_id == mission["id"],
                        DemoMissionEventRow.kind == "performance",
                    )
                )
            )
            assert len(journal) == 1
            assert journal[0].payload["simulated"] is True

    def test_open_position_unrealized_marked_with_basis(self, perf_app):
        client, routes = perf_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        seed_klines(routes, trending_up(100, window_base_ms(100)))
        tick(client, alice, mission["id"])
        perf = invoke(client, alice, "demo.mission.performance",
                      {"mission_id": mission["id"]}).json()["output"]
        if perf["open_positions"]:
            position = perf["open_positions"][0]
            assert position["simulated"] is True
            assert position["pnl_basis"].startswith("spec: contract_size")
            assert position["mark_basis"] in ("quote", "candle")

    def test_execution_journal_event_records_fills_and_position(self, perf_app):
        client, routes = perf_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        seed_klines(routes, trending_up(100, window_base_ms(100)))
        result = tick(client, alice, mission["id"]).json()["output"]
        events = invoke(client, alice, "demo.mission.get",
                        {"mission_id": mission["id"]}).json()["output"]["events"]
        execution = next(e for e in events if e["kind"] == "execution")
        payload = execution["payload"]
        assert payload["execution"] == "paper_simulated"
        assert payload["fill_status"] == "paper_simulated_fill"
        assert payload["order_id"] == result["order_id"]
        assert payload["fills"]
        assert payload["position_after"]["side"] == "buy"
        assert payload["position_after"]["quantity"] > 0
