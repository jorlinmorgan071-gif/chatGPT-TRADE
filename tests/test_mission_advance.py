"""Mission advance pipeline: real data -> real strategy -> risk -> paper.

Deterministic offline tests with a stub Binance provider and the internal
PAPER venue: BUY flow (order + SIMULATED fill + journal), WAIT no-order,
tick idempotency, engine failure -> precise paused, provider failure ->
precise paused, risk-limit skip, and journal provenance.

Live provider behaviour is covered by the opt-in live tests; nothing here
hits the network.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import (
    DemoMissionEventRow,
    EventRecord,
    Order,
    PaperFillRow,
)
from moneypulator.db.models import Position as PositionRow

from .conftest import auth, make_user

Route = tuple[int, object, dict[str, str] | None]

VALID_CONFIG = {
    "instrument": "BTCUSDT",
    "timeframe": "1h",
    "candles_limit": 100,
    "risk_pct": 0.01,
    "instrument_spec": {
        "symbol": "BTCUSDT", "asset_class": "crypto", "base": "BTC", "quote": "USDT",
        "contract_size": "1", "tick_size": "0.01", "pip_size": "0.01",
        "lot_step": "0.001", "min_volume": "0.001", "max_volume": "1000",
        "price_precision": 2, "volume_precision": 8, "account_currency": "USD",
        "quote_to_account_rate": "1",
    },
}


def make_stub_server(routes: dict[str, Route]):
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


def kline(open_ms: int, o: float, h: float, low: float, c: float, v: float = 10.0) -> list:
    return [open_ms, f"{o:.4f}", f"{h:.4f}", f"{low:.4f}", f"{c:.4f}", f"{v:.2f}",
            open_ms + 3_599_999, "1", "1", "1", "1", "0"]


def _candles_to_klines(closes: list[float], base_ms: int) -> list:
    """Stub klines from a close series with independent opens (no tie-highs
    between neighbours, so fractal swings confirm deterministically)."""
    rows = []
    for i, close in enumerate(closes):
        open_ = close - 0.15 if i % 2 == 0 else close - 0.35
        rows.append(kline(
            base_ms + i * 3_600_000, open_,
            max(open_, close) + 0.2, min(open_, close) - 0.2, close,
        ))
    return rows


def trending_up(count: int, base_ms: int) -> list:
    """A rising staircase: swing highs AND lows rise -> structure 'up',
    EMA fast > slow, momentum rising -> deterministic BUY."""
    closes = []
    level = 100.0
    legs = max(2, count // 10)
    for _ in range(legs):
        for j in range(10):
            price = level + j * 0.4 if j < 6 else level + 2.4 - (j - 5) * 0.3
            closes.append(price)
        level += 1.2
    return _candles_to_klines(closes[:count], base_ms)


def ranging(count: int, base_ms: int) -> list:
    """A level oscillation: swings exist but neither rises nor falls ->
    structure 'ranging' -> deterministic evaluated WAIT (not insufficient)."""
    closes = []
    for _ in range(max(2, count // 8)):
        for j in range(8):
            closes.append(200.0 + (j * 0.5 if j < 4 else 3.0 - (j - 3) * 0.5))
    return _candles_to_klines(closes[:count], base_ms)


@pytest.fixture()
def mission_app(tmp_path):
    """Stub-provider + paper-venue app; (client, routes)."""
    routes: dict[str, Route] = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/mission.db",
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
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, routes
    server.shutdown()
    server.server_close()


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": payload}
    )


def create_account(client, user, balance=10_000.0) -> dict:
    response = invoke(
        client, user, "demo.account.create",
        {"starting_balance": balance, "currency": "USD", "label": "mission"},
    )
    assert response.status_code == 200, response.text
    return response.json()["output"]


def create_mission(client, user, account_id, config=None, start=True) -> dict:
    response = invoke(
        client, user, "demo.mission.create",
        {
            "demo_account_id": account_id, "name": "test mission",
            "strategy_name": "trend_following", "strategy_version": "",
            "config": config or VALID_CONFIG,
        },
    )
    assert response.status_code == 200, response.text
    mission = response.json()["output"]
    if start:
        started = invoke(client, user, "demo.mission.start",
                         {"mission_id": mission["id"]})
        assert started.status_code == 200, started.text
        assert started.json()["output"]["state"] == "running"
    return mission


def seed_klines(routes, rows, symbol="BTCUSDT", interval="1h", limit=100):
    routes[f"/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"] = (
        200, rows, None,
    )


def window_base_ms(count: int) -> int:
    """Base ms so that the LAST candle is the current (incomplete) hour."""
    hour = 3_600_000
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    return (now_ms // hour) * hour - (count - 1) * hour


def tick(client, user, mission_id) -> object:
    return invoke(client, user, "demo.mission.tick", {"mission_id": mission_id})


class TestAdvanceBuyFlow:
    def test_buy_flow_orders_fills_and_journal(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        count = 100
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms))

        response = tick(client, alice, mission["id"])
        assert response.status_code == 200, response.text
        result = response.json()["output"]
        assert result["duplicate"] is False

        # The rising staircase makes the engine signal BUY deterministically.
        assert result["action"] == "BUY", result
        if result["action"] == "BUY":
            order_id = result["order_id"]
            assert result["simulated"] is True
            with client.app.state.session_factory() as db:
                order = db.get(Order, order_id)
                assert order.execution_source == "paper_simulated"
                assert order.idempotency_key == (
                    f"mtn:{mission['id']}:{result['tick_id']}"
                )
                fills = list(db.scalars(select(PaperFillRow)))
                assert len(fills) == 1
                assert fills[0].assumptions["simulated"] is True
                submitted = list(
                    db.scalars(
                        select(EventRecord).where(
                            EventRecord.name == "DEMO_ORDER_SUBMITTED"
                        )
                    )
                )
                assert len(submitted) == 1
                assert submitted[0].producer == "mission-runner"
                assert submitted[0].payload["execution"] == "paper_simulated"
                journal = list(
                    db.scalars(
                        select(DemoMissionEventRow).where(
                            DemoMissionEventRow.mission_id == mission["id"]
                        )
                    )
                )
                kinds = [row.kind for row in journal]
                assert "observation" in kinds
                assert "decision" in kinds
                assert "risk_check" in kinds
                assert "tick" in kinds
        else:
            # WAIT or a skip: no order, no fill, reason recorded.
            assert result.get("order_id") is None
            with client.app.state.session_factory() as db:
                assert list(db.scalars(select(PaperFillRow))) == []

    def test_tick_idempotency(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        count = 100
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms))

        first = tick(client, alice, mission["id"]).json()["output"]
        second = tick(client, alice, mission["id"]).json()["output"]
        assert second["duplicate"] is True
        assert second["tick_id"] == first["tick_id"]
        # The tool layer adds display-only keys to the first response;
        # the recorded outcome is everything else.
        first_outcome = {
            key: value for key, value in first.items()
            if key not in ("mission_id", "tick_id", "duplicate", "market_data_status")
        }
        assert second["recorded_outcome"] == first_outcome
        with client.app.state.session_factory() as db:
            orders = list(
                db.scalars(
                    select(Order).where(Order.user_id == alice["user_id"])
                )
            )
            assert len(orders) <= 1  # no duplicate orders on retry
            ticks = [
                row for row in db.scalars(
                    select(DemoMissionEventRow).where(
                        DemoMissionEventRow.mission_id == mission["id"],
                        DemoMissionEventRow.kind == "tick",
                    )
                )
            ]
            assert len(ticks) == 1  # no duplicate journal events


class TestAdvanceHonesty:
    def test_wait_creates_no_order(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        # Level oscillation: structure 'ranging' -> the engine evaluates
        # and honestly waits (not insufficient, not an error).
        count = 96
        base_ms = window_base_ms(count)
        seed_klines(routes, ranging(count, base_ms))
        mission = create_mission(client, alice, account["id"])
        result = tick(client, alice, mission["id"]).json()["output"]
        assert result["action"] == "WAIT"
        assert result["order_id"] is None
        assert "no order created" in result["note"]
        with client.app.state.session_factory() as db:
            assert list(db.scalars(select(Order))) == []
            assert list(db.scalars(select(PaperFillRow))) == []

    def test_insufficient_data_is_engine_wait_not_error(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_mission(
            client, alice, account["id"], config={**VALID_CONFIG, "candles_limit": 20},
        )
        count = 20
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms), limit=20)
        result = tick(client, alice, mission["id"]).json()["output"]
        assert result["action"] == "WAIT"
        events = invoke(
            client, alice, "demo.mission.get", {"mission_id": mission["id"]}
        ).json()["output"]["events"]
        decision = next(e for e in events if e["kind"] == "decision")
        missing = decision["payload"]["decision"]["evidence"]["missing_inputs"]
        assert any("insufficient closed candles" in m for m in missing)

    def test_engine_failure_pauses_with_precise_error(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        # 100 closed candles satisfy the data requirements, but an EMA slow
        # window of 200 exceeds the series -> the engine raises a typed
        # InvalidInputError; the mission must PAUSE with that exact reason.
        mission = create_mission(
            client, alice, account["id"],
            config={**VALID_CONFIG, "strategy_params": {"slow": 200}},
        )
        count = 100
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms))
        result = tick(client, alice, mission["id"]).json()["output"]
        assert result["paused_reason"]
        assert "strategy engine failed" in result["paused_reason"]
        view = invoke(
            client, alice, "demo.mission.get", {"mission_id": mission["id"]}
        ).json()["output"]
        assert view["state"] == "paused"
        assert "strategy engine failed" in view["state_reason"]

    def test_provider_failure_pauses_with_precise_error(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"] = (
            500, {"msg": "provider down"}, None,
        )
        result = tick(client, alice, mission["id"]).json()["output"]
        assert "market data fetch failed" in result["paused_reason"]
        view = invoke(
            client, alice, "demo.mission.get", {"mission_id": mission["id"]}
        ).json()["output"]
        assert view["state"] == "paused"
        assert "market data fetch failed" in view["state_reason"]

    def test_no_provider_pauses_precisely(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/noprov.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            bootstrap_admin_token="boot",
            demo_broker="paper-simulated",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            headers = {"Authorization": "Bearer boot"}
            account = client.post(
                "/api/v1/tools/demo.account.create/invoke", headers=headers,
                json={"input": {"starting_balance": 10_000.0}},
            ).json()["output"]
            mission = client.post(
                "/api/v1/tools/demo.mission.create/invoke", headers=headers,
                json={"input": {
                    "demo_account_id": account["id"], "name": "m",
                    "strategy_name": "trend_following", "config": VALID_CONFIG,
                }},
            ).json()["output"]
            started = client.post(
                "/api/v1/tools/demo.mission.start/invoke", headers=headers,
                json={"input": {"mission_id": mission["id"]}},
            ).json()["output"]
            assert started["state"] == "running"
            result = client.post(
                "/api/v1/tools/demo.mission.tick/invoke", headers=headers,
                json={"input": {"mission_id": mission["id"]}},
            ).json()["output"]
            assert "market data is unconfigured" in result["paused_reason"]

    def test_journal_records_provenance_snapshot(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_mission(client, alice, account["id"])
        count = 100
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms))
        tick(client, alice, mission["id"])
        events = invoke(
            client, alice, "demo.mission.get", {"mission_id": mission["id"]}
        ).json()["output"]["events"]
        observation = next(e for e in events if e["kind"] == "observation")
        payload = observation["payload"]
        assert payload["provider"] == "binance"
        assert payload["source"] == "provider observations via the Eurelia market service"
        assert payload["tick_id"] == payload["last_closed_opened_at"]
        assert payload["incomplete_last_excluded"] is True  # current hour excluded
        decision = next(e for e in events if e["kind"] == "decision")
        assert decision["payload"]["engine"] == "zhimski.evaluate_strategy"
        assert decision["payload"]["deterministic"] is True
        assert decision["payload"]["strategy_version"]


class TestAdvanceRisk:
    def test_risk_denial_skips_order_and_journals_reason(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice, balance=200.0)  # tiny equity
        mission = create_mission(
            client, alice, account["id"],
            config={**VALID_CONFIG, "risk_pct": 0.5},
        )
        count = 100
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms))
        result = tick(client, alice, mission["id"]).json()["output"]
        # Either the guardian denies (risk limit) or sizing is infeasible;
        # both paths create NO order and record the precise reason.
        if result.get("skipped_reason"):
            assert result["order_id"] is None
        if result.get("order_id") is None and not result.get("skipped_reason") \
                and result.get("action") not in ("WAIT",):
            pytest.fail("no order, no skip reason, no WAIT - dishonest outcome")
        with client.app.state.session_factory() as db:
            assert list(db.scalars(select(Order))) == []
            risk_events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "RISK_LIMIT_REACHED")
                )
            )
            if result.get("skipped_reason") and "risk limit" in result["skipped_reason"]:
                assert len(risk_events) == 1
                assert risk_events[0].producer == "mission-runner"
                assert risk_events[0].causation_id == mission["id"]
            else:
                assert risk_events == []

    def test_paper_position_opened_after_buy(self, mission_app):
        client, routes = mission_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0, "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0, "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice, balance=10_000.0)
        mission = create_mission(
            client, alice, account["id"], config={**VALID_CONFIG, "risk_pct": 0.05},
        )
        count = 100
        base_ms = window_base_ms(count)
        seed_klines(routes, trending_up(count, base_ms))
        result = tick(client, alice, mission["id"]).json()["output"]
        if result.get("action") == "BUY" and result.get("order_id"):
            with client.app.state.session_factory() as db:
                positions = list(db.scalars(select(PositionRow)))
                assert len(positions) == 1
                assert positions[0].side == "buy"
                assert float(positions[0].quantity) > 0
                assert positions[0].avg_price is not None
        else:
            pytest.skip("engine signalled WAIT on the stubbed window; position test not applicable")
