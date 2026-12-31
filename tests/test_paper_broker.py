"""PaperBroker: genuine deterministic internal simulator (SIMULATED labels).

End-to-end through the demo.order.* tools with
MONEYPULATOR_DEMO_BROKER=paper-simulated and seeded REAL-format
observations. Verifies: adverse fill pricing from observations, fill
assumption persistence/reproducibility, commission/realised-P&L ledger
effects, resting limits, rejections (no data / off-grid volume), fill
idempotency (no double booking), and user isolation.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.common import utcnow
from moneypulator.config import Settings
from moneypulator.db.models import (
    DemoAccount,
    EventRecord,
    Order,
    PaperFillRow,
)
from moneypulator.db.models import Position as PositionRow
from moneypulator.market_data.contracts import Quote
from moneypulator.market_data.persistence import persist_quote

from .conftest import auth, make_user

BTC_SPEC = {
    "symbol": "BTCUSDT", "asset_class": "crypto", "base": "BTC", "quote": "USDT",
    "contract_size": "1", "tick_size": "0.01", "pip_size": "0.01",
    "lot_step": "0.001", "min_volume": "0.001", "max_volume": "1000",
    "price_precision": 2, "volume_precision": 8, "account_currency": "USD",
    "quote_to_account_rate": "1",
}


@pytest.fixture()
def paper_app(tmp_path):
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/paper.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=5.0,
        market_data_provider="binance",  # operational (no network used here)
        demo_broker="paper-simulated",
        paper_spread=Decimal("0.02"),
        paper_slippage=Decimal("0.01"),
        paper_commission_per_unit=Decimal("0.25"),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def seed_quote(client, instrument="BTCUSDT", mid=100.0) -> None:
    with client.app.state.session_factory() as db:
        persist_quote(
            db,
            Quote(
                instrument=instrument, bid=mid - 0.1, ask=mid + 0.1,
                timestamp=utcnow(), provider="test-seed",
            ),
        )
        db.commit()


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": payload}
    )


def create_account(client, user, balance=10_000.0) -> dict:
    response = invoke(
        client, user, "demo.account.create",
        {"starting_balance": balance, "currency": "USD", "label": "paper"},
    )
    assert response.status_code == 200, response.text
    return response.json()["output"]


def submit(client, user, account_id, **overrides) -> dict:
    payload = {
        "demo_account_id": account_id, "instrument": "BTCUSDT",
        "side": "buy", "order_type": "market", "quantity": 1.0,
        "instrument_spec": BTC_SPEC,
    }
    payload.update(overrides)
    response = invoke(client, user, "demo.order.submit", payload)
    assert response.status_code == 200, response.text
    return response.json()["output"]


def status(client, user, order_id) -> dict:
    response = invoke(client, user, "demo.order.status", {"order_id": order_id})
    assert response.status_code == 200, response.text
    return response.json()["output"]


def set_limits(client, user, overrides) -> dict:
    response = invoke(client, user, "risk.limits.set", overrides)
    assert response.status_code == 200, response.text
    return response.json()["output"]


class TestSimulatedLabels:
    def test_order_and_fill_are_labelled_simulated(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        order = submit(client, alice, account["id"])
        assert order["simulated"] is True
        assert order["execution_source"] == "paper_simulated"
        assert order["fill_status"] == "paper_simulated_fill"
        reconciled = status(client, alice, order["id"])
        assert reconciled["simulated"] is True
        assert reconciled["execution"] == "paper_simulated"
        with client.app.state.session_factory() as db:
            fill = db.scalars(select(PaperFillRow)).first()
            assert fill is not None
            assert fill.assumptions["simulated"] is True
            assert fill.pricing_source["fill_status"] == "paper_simulated_fill"
            assert fill.pricing_source["kind"] == "quote_mid"
            events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "DEMO_ORDER_CONFIRMED")
                )
            )
            assert len(events) == 1
            assert events[0].payload["execution"] == "paper_simulated"
            assert events[0].payload["fill_status"] == "paper_simulated_fill"
            assert events[0].producer == "paper-venue"


class TestFillModel:
    def test_market_buy_fills_at_adverse_price(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        # adverse buy price = mid + spread/2 + slippage = 100 + 0.01 + 0.01
        order = submit(client, alice, account["id"])
        reconciled = status(client, alice, order["id"])
        assert reconciled["status"] == "filled"
        price = reconciled["broker_fills"]["average_fill_price"]
        assert price == pytest.approx(100.02)

    def test_market_sell_fills_at_adverse_price(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        order = submit(client, alice, account["id"], side="sell")
        reconciled = status(client, alice, order["id"])
        price = reconciled["broker_fills"]["average_fill_price"]
        assert price == pytest.approx(99.98)  # 100 - 0.01 - 0.01

    def test_assumptions_snapshot_persisted_per_fill(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        order = submit(client, alice, account["id"])
        with client.app.state.session_factory() as db:
            fill = db.scalars(select(PaperFillRow)).first()
            snapshot = fill.assumptions
            assert snapshot["spread"] == "0.02"
            assert snapshot["slippage"] == "0.01"
            assert snapshot["commission_per_unit"] == "0.25"
            assert snapshot["latency_policy"] == "deterministic_immediate"
            assert snapshot["fill_model_version"] == "paper-1.0"
            assert "SIMULATED" in snapshot["venue"]
        assert order["id"]

    def test_pricing_uses_latest_candle_close_when_no_quote(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {"max_risk_per_trade_pct": 100.0})
        # Seed a closed candle observation instead of a quote; a crossing
        # limit order exercises the venue pricing path directly.
        from datetime import UTC, datetime, timedelta

        from moneypulator.market_data.contracts import (
            Candle,
            CandleSeries,
            DataQuality,
            Timeframe,
        )
        from moneypulator.market_data.persistence import persist_candles

        with client.app.state.session_factory() as db:
            persist_candles(
                db,
                CandleSeries(
                    instrument="BTCUSDT", timeframe=Timeframe.M1,
                    provider="test-seed", quality=DataQuality.HISTORICAL,
                    candles=[
                        Candle(
                            # a 1m candle that opened 90s ago has CLOSED
                            # ~30s ago: fresh for the venue's 120s gate
                            opened_at=datetime.now(UTC).replace(tzinfo=None)
                            - timedelta(seconds=90),
                            open=99.0, high=101.0, low=98.0, close=100.0, volume=5.0,
                        )
                    ],
                ),
            )
            db.commit()
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "limit", "quantity": 1.0,
             "limit_price": 101.0},  # crosses: adverse buy price 100.02 <= 101
        )
        assert response.status_code == 200, response.text
        order = response.json()["output"]
        reconciled = status(client, alice, order["id"])
        assert reconciled["broker_fills"]["average_fill_price"] == pytest.approx(100.02)
        with client.app.state.session_factory() as db:
            fill = db.scalars(select(PaperFillRow)).first()
            assert fill.pricing_source["kind"] == "closed_candle_close"

    def test_stale_observation_rejected(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        from datetime import timedelta

        with client.app.state.session_factory() as db:
            persist_quote(
                db,
                Quote(
                    instrument="BTCUSDT", bid=99.9, ask=100.1,
                    timestamp=utcnow() - timedelta(hours=2), provider="test-seed",
                ),
            )
            db.commit()
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "market", "quantity": 1.0},
        )
        # Risk guardian refuses stale reference data first (age > 60s).
        assert response.status_code == 409
        assert response.json()["error"]["details"]["limit"] == "stale_market_data"

    def test_no_observation_is_rejected_with_reason(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {"max_risk_per_trade_pct": 100.0})
        # Bypass the guardian reference-price gate with a limit order: the
        # PAPER venue itself must then reject pricing on missing data.
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "ETHUSDT",
             "side": "buy", "order_type": "limit", "quantity": 1.0,
             "limit_price": 2000.0},
        )
        assert response.status_code == 200
        order = response.json()["output"]
        assert order["status"] == "rejected"
        with client.app.state.session_factory() as db:
            row = db.get(Order, order["id"])
            assert "no usable market observation" in (row.metadata_json or {}).get(
                "broker_message", ""
            )
            assert db.scalars(select(PaperFillRow)).first() is None


class TestLedger:
    def test_commission_debits_balance_once(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        order = submit(client, alice, account["id"])
        status(client, alice, order["id"])  # reconcile
        with client.app.state.session_factory() as db:
            row = db.scalars(select(DemoAccount)).first()
            # 10000 - 0.25 commission
            assert float(row.current_balance) == pytest.approx(9999.75)

    def test_close_realises_pnl_and_closes_position(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {
            "min_trade_interval_seconds": 0, "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0, "max_aggregate_exposure": 100000.0,
        })
        seed_quote(client, mid=100.0)
        buy = submit(client, alice, account["id"], quantity=1.0)
        status(client, alice, buy["id"])
        # price moves up to 110; sell closes the long at adverse 109.98
        seed_quote(client, mid=110.0)
        sell = submit(client, alice, account["id"], side="sell", quantity=1.0)
        status(client, alice, sell["id"])
        with client.app.state.session_factory() as db:
            positions = list(db.scalars(select(PositionRow)))
            assert len(positions) == 1  # one row, closed
            position = positions[0]
            assert position.status == "closed"
            assert position.closed_at is not None
            # entry 100.02, exit 109.98 -> gross +9.96; minus 2 commissions
            assert float(position.realized_pnl) == pytest.approx(9.96)
            row = db.scalars(select(DemoAccount)).first()
            # 10000 - 0.25 (buy) - 0.25 (sell) - nothing else
            assert float(row.current_balance) == pytest.approx(9999.50)

    def test_position_flip_on_oversized_opposite_fill(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {
            "max_risk_per_trade_pct": 100.0,
            "max_aggregate_exposure": 100000,
            "max_position_value": 100000,
            "min_trade_interval_seconds": 0,
        })
        seed_quote(client, mid=100.0)
        buy = submit(client, alice, account["id"], quantity=1.0)
        status(client, alice, buy["id"])
        sell = submit(client, alice, account["id"], side="sell", quantity=2.0)
        status(client, alice, sell["id"])
        with client.app.state.session_factory() as db:
            positions = list(db.scalars(select(PositionRow)))
            assert len(positions) == 2  # closed long + new short remainder
            short = [p for p in positions if p.side == "sell"][0]
            assert float(short.quantity) == pytest.approx(1.0)
            long_row = [p for p in positions if p.side == "buy"][0]
            assert long_row.status == "closed"

    def test_off_grid_volume_rejected_with_reason(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {"max_risk_per_trade_pct": 100.0})
        seed_quote(client, mid=100.0)
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "market", "quantity": 0.0004,
             "instrument_spec": BTC_SPEC},  # lot_step 0.001 -> snaps to 0.0
        )
        assert response.status_code == 200
        order = response.json()["output"]
        assert order["status"] == "rejected"
        with client.app.state.session_factory() as db:
            row = db.get(Order, order["id"])
            assert "volume" in (row.metadata_json or {}).get("broker_message", "")


class TestRestingLimits:
    def test_resting_limit_fills_when_crossing(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {"max_risk_per_trade_pct": 100.0})
        seed_quote(client, mid=100.0)
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "limit", "quantity": 1.0,
             "limit_price": 90.0},  # far below adverse 100.02 -> rests
        )
        order = response.json()["output"]
        assert order["status"] == "accepted"
        with client.app.state.session_factory() as db:
            assert db.scalars(select(PaperFillRow)).first() is None
        # price falls so the adverse buy price crosses the limit
        seed_quote(client, mid=89.0)
        reconciled = status(client, alice, order["id"])
        assert reconciled["status"] == "filled"
        # adverse fill at 89.0 + 0.01 + 0.01 = 89.02 <= limit 90
        assert reconciled["broker_fills"]["average_fill_price"] == pytest.approx(89.02)
        with client.app.state.session_factory() as db:
            fills = list(db.scalars(select(PaperFillRow)))
            assert len(fills) == 1
            assert fills[0].assumptions["simulated"] is True

    def test_cancel_resting_limit(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        set_limits(client, alice, {"max_risk_per_trade_pct": 100.0})
        seed_quote(client, mid=100.0)
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "limit", "quantity": 1.0,
             "limit_price": 90.0},
        )
        order = response.json()["output"]
        cancel = invoke(client, alice, "demo.order.cancel", {"order_id": order["id"]})
        assert cancel.status_code == 200
        assert cancel.json()["output"]["cancel_accepted"] is True
        reconciled = status(client, alice, order["id"])
        assert reconciled["status"] == "accepted"  # resting; never filled
        with client.app.state.session_factory() as db:
            assert db.scalars(select(PaperFillRow)).first() is None


class TestIdempotency:
    def test_idempotency_key_returns_original_without_second_fill(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        payload = {"idempotency_key": "paper-dedupe-0001"}
        first = submit(client, alice, account["id"], **payload)
        status(client, alice, first["id"])
        second = submit(client, alice, account["id"], **payload)
        assert second["duplicate"] is True
        assert second["id"] == first["id"]
        with client.app.state.session_factory() as db:
            assert len(list(db.scalars(select(PaperFillRow)))) == 1

    def test_reconciliation_is_idempotent_no_double_booking(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        order = submit(client, alice, account["id"])
        status(client, alice, order["id"])
        status(client, alice, order["id"])  # re-reconcile
        status(client, alice, order["id"])
        with client.app.state.session_factory() as db:
            fills = list(db.scalars(select(PaperFillRow)))
            assert len(fills) == 1
            assert fills[0].applied is True
            positions = list(db.scalars(select(PositionRow)))
            assert len(positions) == 1
            assert float(positions[0].quantity) == pytest.approx(1.0)
            account_row = db.scalars(select(DemoAccount)).first()
            assert float(account_row.current_balance) == pytest.approx(9999.75)
            confirmations = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "DEMO_ORDER_CONFIRMED")
                )
            )
            assert len(confirmations) == 1


class TestIsolation:
    def test_paper_orders_positions_fills_are_user_scoped(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        bob = make_user(client.app, "bob")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        order = submit(client, alice, account["id"])
        # bob cannot read alice's order, positions or accounts
        bob_status = invoke(
            client, bob, "demo.order.status", {"order_id": order["id"]}
        )
        assert bob_status.status_code == 404
        assert invoke(client, bob, "demo.positions.list", {}).json()["output"]["count"] == 0
        assert invoke(client, bob, "demo.account.list", {}).json()["output"]["count"] == 0

    def test_risk_guardian_still_enforced_on_paper(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "market", "quantity": 2.0},  # 200 > 1% of 10k
        )
        assert response.status_code == 409
        assert response.json()["error"]["details"]["limit"] == "max_risk_per_trade_pct"
        with client.app.state.session_factory() as db:
            assert db.scalars(select(PaperFillRow)).first() is None

    def test_emergency_stop_blocks_paper_orders(self, paper_app):
        client = paper_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        seed_quote(client, mid=100.0)
        invoke(client, alice, "risk.emergency_stop", {"activate": True, "reason": "t"})
        response = invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "market", "quantity": 1.0},
        )
        assert response.status_code == 409
        assert response.json()["error"]["details"]["limit"] == "emergency_stop"
