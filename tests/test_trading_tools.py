"""Demo trading tools: honesty, isolation, risk enforcement, reconciliation.

A fake demo-broker driver is injected into the broker registry (test-only)
to exercise the FULL contract: submission, idempotency, risk-gated refusal,
broker-confirmed reconciliation, positions, costs. Production has no driver:
the default-state tests prove the tools honestly refuse instead.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.common import utcnow
from moneypulator.config import Settings
from moneypulator.db.models import (
    EventRecord,
    Notification,
    Order,
)
from moneypulator.db.models import Position as PositionRow
from moneypulator.market_data.contracts import Quote
from moneypulator.market_data.persistence import persist_quote
from moneypulator.trading import broker as broker_module
from moneypulator.trading.broker import (
    BrokerAdapter,
    BrokerOrderRequest,
    BrokerOrderState,
    BrokerOrderStatus,
    BrokerSubmission,
)

from .conftest import auth, make_user

FAKE_KEY = "fake-broker-key-123"


class FakeDemoBroker(BrokerAdapter):
    """Deterministic test double sharing class-level state across instances
    (resolve_broker constructs fresh instances per call)."""

    name = "fake-demo"
    requires_credentials = True

    orders: dict[str, dict] = {}
    sequence: int = 0
    fill_mode: str = "filled"        # filled | submitted | rejected
    fill_price: float = 100.0
    costs: dict[str, float] = {"commission": 0.5}

    def account_metadata(self, credentials: dict[str, str]) -> dict:
        return {"account_type": "demo", "leverage": "1:1"}

    def submit_order(
        self, request: BrokerOrderRequest, credentials: dict[str, str]
    ) -> BrokerSubmission:
        if credentials.get("api_key") != FAKE_KEY:
            raise broker_module.DemoBrokerError("invalid broker credentials")
        type(self).sequence += 1
        broker_order_id = f"FK{type(self).sequence:06d}"
        self.orders[broker_order_id] = {"request": request, "cancelled": False}
        return BrokerSubmission(
            broker_order_id=broker_order_id,
            state=BrokerOrderState.SUBMITTED,
            message="accepted by fake broker",
        )

    def order_status(
        self, broker_order_id: str, credentials: dict[str, str]
    ) -> BrokerOrderStatus:
        entry = self.orders.get(broker_order_id)
        if entry is None:
            raise broker_module.DemoBrokerError("unknown broker order")
        if entry["cancelled"]:
            return BrokerOrderStatus(broker_order_id=broker_order_id,
                                     state=BrokerOrderState.CANCELLED)
        if self.fill_mode == "submitted":
            return BrokerOrderStatus(broker_order_id=broker_order_id,
                                     state=BrokerOrderState.SUBMITTED)
        if self.fill_mode == "rejected":
            return BrokerOrderStatus(broker_order_id=broker_order_id,
                                     state=BrokerOrderState.REJECTED)
        return BrokerOrderStatus(
            broker_order_id=broker_order_id,
            state=BrokerOrderState.FILLED,
            filled_quantity=float(entry["request"].quantity),
            average_fill_price=self.fill_price,
            costs=self.costs,
        )

    def cancel_order(self, broker_order_id: str, credentials: dict[str, str]) -> bool:
        entry = self.orders.get(broker_order_id)
        if entry is None:
            return False
        entry["cancelled"] = True
        return True

    def market_available(self, instrument: str) -> bool:
        return True


@pytest.fixture()
def broker_app(tmp_path):
    """App with the fake demo broker + binance market provider configured.
    A fresh quote is seeded so market orders have fresh reference data."""
    broker_module.BROKER_ADAPTERS[FakeDemoBroker.name] = FakeDemoBroker
    FakeDemoBroker.orders = {}
    FakeDemoBroker.sequence = 0
    FakeDemoBroker.fill_mode = "filled"
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/trading.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=5.0,
        market_data_provider="binance",   # keyless → market operational
        demo_broker="fake-demo",
        demo_broker_api_key=FAKE_KEY,
        demo_broker_api_secret="fake-secret",
    )
    app = create_app(settings)
    with app.state.session_factory() as db:
        persist_quote(
            db,
            Quote(
                instrument="BTCUSDT", bid=99.0, ask=101.0,
                timestamp=utcnow(), provider="binance",
            ),
        )
        db.commit()
    with TestClient(app) as client:
        yield client
    broker_module.BROKER_ADAPTERS.pop(FakeDemoBroker.name, None)


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": payload}
    )


def create_account(client, user, balance=10_000.0) -> dict:
    response = invoke(
        client, user, "demo.account.create",
        {"starting_balance": balance, "currency": "USD", "label": "test"},
    )
    assert response.status_code == 200, response.text
    return response.json()["output"]


def set_limits(client, user, overrides: dict) -> dict:
    response = invoke(client, user, "risk.limits.set", overrides)
    assert response.status_code == 200, response.text
    return response.json()["output"]


class TestDefaultStateHonesty:
    def test_order_tools_unconfigured_without_broker(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/default.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            bootstrap_admin_token="boot",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            headers = {"Authorization": "Bearer boot"}
            tools = {
                t["name"]: t for t in client.get("/api/v1/tools", headers=headers).json()
            }
            assert tools["demo.order.submit"]["status"] == "unconfigured"
            assert tools["demo.order.cancel"]["status"] == "unconfigured"
            assert tools["demo.order.status"]["status"] == "unconfigured"
            assert tools["demo.account.create"]["status"] == "operational"
            assert tools["risk.limits.get"]["status"] == "operational"
            response = client.post(
                "/api/v1/tools/demo.order.submit/invoke",
                headers=headers,
                json={"input": {"demo_account_id": "dac_1", "instrument": "BTCUSDT",
                                "side": "buy", "quantity": 1.0}},
            )
            assert response.status_code == 503
            error = response.json()["error"]
            assert error["code"] == "tool_unconfigured"
            assert "MONEYPULATOR_DEMO_BROKER" in error["details"]["hint"]

    def test_unknown_broker_name_is_unavailable(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/unknown.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            market_data_provider="binance",
            demo_broker="hfcpseudo",  # no driver
        )
        app = create_app(settings)
        with TestClient(app) as client:
            tools = client.get("/api/v1/tools").json() if False else None
        # need an authorized principal to list tools
        settings2 = settings.model_copy(update={"bootstrap_admin_token": "boot"})
        app = create_app(settings2)
        with TestClient(app) as client:
            headers = {"Authorization": "Bearer boot"}
            tools = {
                t["name"]: t for t in client.get("/api/v1/tools", headers=headers).json()
            }
            assert tools["demo.order.submit"]["status"] == "unavailable"


class TestAccounts:
    def test_create_and_list_user_scoped(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        bob = make_user(client.app, "bob")
        created = create_account(client, alice)
        assert created["starting_balance"] == 10000.0
        assert created["ledger"] == "local simulated ledger"
        assert "fake-demo" in created["execution"]

        listed = invoke(client, bob, "demo.account.list", {})
        assert listed.status_code == 200
        assert listed.json()["output"]["count"] == 0  # bob sees nothing of alice's

        listed = invoke(client, alice, "demo.account.list", {})
        assert listed.json()["output"]["count"] == 1

    def test_invalid_balance_rejected(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        response = invoke(
            client, alice, "demo.account.create", {"starting_balance": -5}
        )
        assert response.status_code == 422


class TestOrderSubmission:
    def _prepare(self, client, user):
        create_account(client, user)
        set_limits(client, user, {"min_trade_interval_seconds": 0})

    def test_submit_flow_events_and_reconcile(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        self._prepare(client, alice)
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": _first_account_id(client, alice),
             "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
             "quantity": 1.0, "idempotency_key": "key-12345678"},
        )
        assert response.status_code == 200, response.text
        order = response.json()["output"]
        assert order["status"] == "submitted"
        assert order["broker_order_id"].startswith("FK")
        assert order["duplicate"] is False
        assert order["broker_fills"]["filled_quantity"] is None  # no execution claimed

        # DEMO_ORDER_SUBMITTED event exists; nothing claims execution yet
        with client.app.state.session_factory() as db:
            events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "DEMO_ORDER_SUBMITTED")
                )
            )
            assert len(events) == 1
            assert events[0].actor_user_id == alice["user_id"]

        # Reconcile: broker-confirmed fill (NOT the submission response)
        status_response = invoke(client, alice, "demo.order.status",
                                  {"order_id": order["id"]})
        assert status_response.status_code == 200
        reconciled = status_response.json()["output"]
        assert reconciled["status"] == "filled"
        assert reconciled["reconciled_with_broker"] is True
        assert reconciled["broker_fills"]["filled_quantity"] == 1.0
        assert reconciled["broker_fills"]["average_fill_price"] == 100.0

        with client.app.state.session_factory() as db:
            confirmed = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "DEMO_ORDER_CONFIRMED")
                )
            )
            assert len(confirmed) == 1
            positions = list(db.scalars(select(PositionRow)))
            assert len(positions) == 1
            assert float(positions[0].quantity) == 1.0
            assert float(positions[0].avg_price) == 100.0
            # Costs debited the ledger: 10000 - 0.5
            from moneypulator.db.models import DemoAccount

            account = db.scalars(select(DemoAccount)).first()
            assert float(account.current_balance) == pytest.approx(9999.5)

            # Idempotent re-reconciliation: nothing double-books
            invoke(client, alice, "demo.order.status", {"order_id": order["id"]})
        with client.app.state.session_factory() as db:
            positions = list(db.scalars(select(PositionRow)))
            assert float(positions[0].quantity) == 1.0
            account = db.scalars(select(DemoAccount)).first()
            assert float(account.current_balance) == pytest.approx(9999.5)
            confirmations = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "DEMO_ORDER_CONFIRMED")
                )
            )
            assert len(confirmations) == 1

    def test_idempotency_key_prevents_duplicate_orders(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        self._prepare(client, alice)
        payload = {"demo_account_id": _first_account_id(client, alice),
                   "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
                   "quantity": 1.0, "idempotency_key": "dedupe-key-0001"}
        first = invoke(client, alice, "demo.order.submit", payload)
        assert first.status_code == 200
        second = invoke(client, alice, "demo.order.submit", payload)
        assert second.status_code == 200
        output = second.json()["output"]
        assert output["duplicate"] is True
        assert output["id"] == first.json()["output"]["id"]
        with client.app.state.session_factory() as db:
            rows = list(db.scalars(select(Order)))
            assert len(rows) == 1

    def test_risk_denial_blocks_submission_with_event_and_notification(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        create_account(client, alice)  # defaults: 1% of 10000 = 100 notional cap
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": _first_account_id(client, alice),
             "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
             "quantity": 2.0},  # notional 200 > 100
        )
        assert response.status_code == 409
        error = response.json()["error"]
        assert error["code"] == "risk_limit_reached"
        assert error["details"]["limit"] == "max_risk_per_trade_pct"
        with client.app.state.session_factory() as db:
            # No order row was created for a refused order.
            assert list(db.scalars(select(Order))) == []
            risk_events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "RISK_LIMIT_REACHED")
                )
            )
            assert len(risk_events) == 1
            assert risk_events[0].actor_user_id == alice["user_id"]
            # Lin's notification fanout notifies the user automatically.
            notifications = list(
                db.scalars(select(Notification).where(Notification.user_id == alice["user_id"]))
            )
            assert len(notifications) == 1
            assert notifications[0].title == "Risk limit reached"

    def test_stale_market_data_refused(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        create_account(client, alice)
        # Age the seeded quote far beyond the 60s freshness gate.
        with client.app.state.session_factory() as db:
            from moneypulator.db.models import MarketObservation

            for row in db.scalars(select(MarketObservation)):
                row.observed_at = utcnow().replace(year=2020)
            db.commit()
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": _first_account_id(client, alice),
             "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
             "quantity": 1.0},
        )
        assert response.status_code == 409
        assert response.json()["error"]["details"]["limit"] == "stale_market_data"

    def test_emergency_stop_halts_submission(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        create_account(client, alice)
        stopped = invoke(
            client, alice, "risk.emergency_stop", {"activate": True, "reason": "test"}
        )
        assert stopped.status_code == 200
        assert stopped.json()["output"]["emergency_stop"]["active"] is True
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": _first_account_id(client, alice),
             "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
             "quantity": 1.0},
        )
        assert response.status_code == 409
        assert response.json()["error"]["details"]["limit"] == "emergency_stop"
        # And cleared again
        invoke(client, alice, "risk.emergency_stop", {"activate": False})
        set_limits(client, alice, {"min_trade_interval_seconds": 0})
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": _first_account_id(client, alice),
             "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
             "quantity": 1.0},
        )
        assert response.status_code == 200

    def test_unknown_account_is_404_no_leak(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        bob = make_user(client.app, "bob")
        account = create_account(client, bob)
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"],
             "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
             "quantity": 1.0},
        )
        assert response.status_code == 404  # bob's account is invisible to alice

    def test_orders_listed_user_scoped(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        self._prepare(client, alice)
        invoke(client, alice, "demo.order.submit",
               {"demo_account_id": _first_account_id(client, alice),
                "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
                "quantity": 1.0})
        bob = make_user(client.app, "bob")
        listed = invoke(client, bob, "demo.orders.list", {})
        assert listed.json()["output"]["count"] == 0
        listed = invoke(client, alice, "demo.orders.list", {})
        assert listed.json()["output"]["count"] == 1

    def test_positions_listed_after_fill(self, broker_app):
        client = broker_app
        alice = make_user(client.app, "alice")
        self._prepare(client, alice)
        submit = invoke(client, alice, "demo.order.submit",
                        {"demo_account_id": _first_account_id(client, alice),
                         "instrument": "BTCUSDT", "side": "buy",
                         "order_type": "market", "quantity": 1.0})
        order_id = submit.json()["output"]["id"]
        invoke(client, alice, "demo.order.status", {"order_id": order_id})
        listed = invoke(client, alice, "demo.positions.list", {})
        output = listed.json()["output"]
        assert output["count"] == 1
        assert output["positions"][0]["instrument"] == "BTCUSDT"

    def test_cancel_flow(self, broker_app):
        client = broker_app
        FakeDemoBroker.fill_mode = "submitted"
        alice = make_user(client.app, "alice")
        self._prepare(client, alice)
        submit = invoke(client, alice, "demo.order.submit",
                        {"demo_account_id": _first_account_id(client, alice),
                         "instrument": "BTCUSDT", "side": "buy",
                         "order_type": "market", "quantity": 1.0})
        order_id = submit.json()["output"]["id"]
        cancel = invoke(client, alice, "demo.order.cancel", {"order_id": order_id})
        assert cancel.status_code == 200
        assert cancel.json()["output"]["cancel_accepted"] is True
        status = invoke(client, alice, "demo.order.status", {"order_id": order_id})
        assert status.json()["output"]["status"] == "cancelled"

    def test_no_market_data_provider_refuses_market_orders(self, tmp_path):
        # Broker operational but market data unconfigured: honest refusal.
        broker_module.BROKER_ADAPTERS[FakeDemoBroker.name] = FakeDemoBroker
        try:
            settings = Settings(
                environment="test",
                database_url=f"sqlite:///{tmp_path}/nomkt.db",
                secret_key="test-secret-key-0123456789abcdef",
                run_migrations=True,
                market_data_provider="",  # unconfigured
                demo_broker="fake-demo",
                demo_broker_api_key=FAKE_KEY,
                bootstrap_admin_token="boot",
            )
            app = create_app(settings)
            with TestClient(app) as client:
                headers = {"Authorization": "Bearer boot"}
                create = client.post(
                    "/api/v1/tools/demo.account.create/invoke",
                    headers=headers,
                    json={"input": {"starting_balance": 10000.0}},
                )
                account_id = create.json()["output"]["id"]
                response = client.post(
                    "/api/v1/tools/demo.order.submit/invoke",
                    headers=headers,
                    json={"input": {"demo_account_id": account_id,
                                    "instrument": "BTCUSDT", "side": "buy",
                                    "order_type": "market", "quantity": 1.0}},
                )
                assert response.status_code == 409
                assert response.json()["error"]["details"]["limit"] == "provider_health"
        finally:
            broker_module.BROKER_ADAPTERS.pop(FakeDemoBroker.name, None)


class TestPermissions:
    def test_missing_demo_trade_permission_denied(self, broker_app):
        client = broker_app
        app = client.app
        # A key narrowed to memory scopes cannot touch demo trading.
        with app.state.session_factory() as db:
            from moneypulator.events.ambient import bind_session

            with bind_session(db):
                user = app.state.security.create_user(db, username="scoped", role="user")
                _, token = app.state.security.create_api_key(
                    db, user_id=user.id, label="narrow", scopes=["tools:invoke"]
                )
            db.commit()
        response = client.post(
            "/api/v1/tools/demo.account.create/invoke",
            headers={"Authorization": f"Bearer {token}"},
            json={"input": {"starting_balance": 100.0}},
        )
        assert response.status_code == 403
        error = response.json()["error"]
        assert error["code"] == "forbidden"
        assert "demo:trade" in error["details"]["missing"]

    def test_risk_limits_require_demo_trade(self, broker_app):
        client = broker_app
        app = client.app
        with app.state.session_factory() as db:
            from moneypulator.events.ambient import bind_session

            with bind_session(db):
                user = app.state.security.create_user(db, username="scoped2", role="user")
                _, token = app.state.security.create_api_key(
                    db, user_id=user.id, label="narrow2", scopes=["tools:invoke"]
                )
            db.commit()
        response = client.post(
            "/api/v1/tools/risk.limits.get/invoke",
            headers={"Authorization": f"Bearer {token}"},
            json={"input": {}},
        )
        assert response.status_code == 403


def _first_account_id(client, user) -> str:
    listed = invoke(client, user, "demo.account.list", {})
    return listed.json()["output"]["accounts"][0]["id"]
