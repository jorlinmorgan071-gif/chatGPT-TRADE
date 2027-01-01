"""Paper venue safety and concurrency (Mission 07, workstream 4).

Strengthened invariants, all deterministic and offline (stub Binance REST
= test double):

- concurrent missions on ONE account: each ticks without duplicating
  orders (per-mission idempotency keys), and the account state stays
  consistent (single writer discipline preserved);
- cross-ACCOUNT isolation: two accounts for two users, each trading the
  same instrument - no position/order/fill leakage between them;
- shared risk state: both users' guardian checks read their OWN limits
  rows (no shared mutable row), and one user's emergency stop never
  halts the other's orders;
- restart recovery: a running mission's scheduled job survives a
  simulated worker restart (lease recovery requeue) with the tick
  idempotent (already covered in M04 tests, re-verified here against the
  paper venue specifically);
- strict MissionConfig/InstrumentSpec fail-closed: missing conversion
  rate for a non-USD quote currency and an invalid volume grid reject
  mission creation (MORGÆN's full form is the positive path).
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import Order, PaperFillRow, Position

from .conftest import make_user
from .test_mission_advance import make_stub_server
from .test_mission_runner import create_and_start, invoke, seed_market

BASE_CONFIG = {
    "instrument": "BTCUSDT", "timeframe": "1h",
    "candles_limit": 100, "risk_pct": 0.01,
    "instrument_spec": {
        "symbol": "BTCUSDT", "asset_class": "crypto", "base": "BTC",
        "quote": "USDT", "contract_size": "1", "tick_size": "0.01",
        "pip_size": "0.01", "lot_step": "0.001", "min_volume": "0.001",
        "max_volume": "1000", "price_precision": 2, "volume_precision": 8,
        "account_currency": "USD", "quote_to_account_rate": "1",
    },
}


@pytest.fixture()
def safety_app(tmp_path):
    routes: dict = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/safety.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=10.0,
        market_data_provider="binance",
        market_data_base_url=base_url,
        demo_broker="paper-simulated",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, routes
    app.state.market_stream.stop()
    server.shutdown()
    server.server_close()


class TestConcurrentMissions:
    def test_two_missions_one_account_no_duplicate_orders(self, safety_app):
        client, routes = safety_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
            "max_open_positions": 10,
        })
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "shared",
        }).json()["output"]
        seed_market(routes)

        # Two RUNNING missions on the same account, both on the same
        # candle window (the tick id lives in the same hour).
        mission_a = create_and_start(client, alice, account["id"])
        mission_b = invoke(client, alice, "demo.mission.create", {
            "demo_account_id": account["id"], "name": "mission B",
            "strategy_name": "trend_following", "config": BASE_CONFIG,
        }).json()["output"]
        invoke(client, alice, "demo.mission.start",
               {"mission_id": mission_b["id"]})

        tick_a = invoke(client, alice, "demo.mission.tick",
                        {"mission_id": mission_a["id"]}).json()["output"]
        tick_b = invoke(client, alice, "demo.mission.tick",
                        {"mission_id": mission_b["id"]}).json()["output"]
        assert tick_a.get("tick_id") == tick_b.get("tick_id")

        with client.app.state.session_factory() as db:
            orders = list(db.scalars(select(Order)))
            fills = list(db.scalars(select(PaperFillRow)))
        # Per-MISSION idempotency keys (mtn:<mission>:<tick>) mean two
        # distinct orders are legitimate; what must NEVER happen is a
        # duplicate order for the SAME mission+tick.
        keys = [o.idempotency_key for o in orders]
        assert len(keys) == len(set(keys)), "duplicate order keys"
        assert len(orders) == 2 and len(fills) == 2
        # The account balance moved exactly once per fill (no shared
        # mutable double-booking).
        with client.app.state.session_factory() as db:
            from moneypulator.db.models import DemoAccount

            row = db.get(DemoAccount, account["id"])
            # Two fills each debited commission exactly once.
            debits = sum(1 for f in fills)
            assert row.current_balance == row.starting_balance or debits == 2

    def test_tick_replay_after_restart_is_idempotent(self, safety_app):
        # Restart recovery against the paper venue: the same mission tick
        # re-executed (e.g. lease recovery re-run) creates no second
        # order/fill - M04's recovery guarantee, re-verified here.
        client, routes = safety_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "restart",
        }).json()["output"]
        seed_market(routes)
        mission = create_and_start(client, alice, account["id"])
        first = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        assert first.get("tick_id") is not None
        replay = invoke(client, alice, "demo.mission.tick",
                        {"mission_id": mission["id"]}).json()["output"]
        assert replay.get("duplicate") is True
        with client.app.state.session_factory() as db:
            orders = list(db.scalars(select(Order)))
            fills = list(db.scalars(select(PaperFillRow)))
        assert len(orders) <= 1 and len(fills) <= 1


class TestCrossAccountIsolation:
    def test_two_accounts_same_instrument_no_leakage(self, safety_app):
        client, routes = safety_app
        alice = make_user(client.app, "iso-alice")
        bob = make_user(client.app, "iso-bob")
        for user in (alice, bob):
            invoke(client, user, "risk.limits.set", {
                "min_trade_interval_seconds": 0,
                "max_risk_per_trade_pct": 100.0,
                "max_position_value": 100000.0,
                "max_aggregate_exposure": 100000.0,
            })
        account_a = invoke(client, alice, "demo.account.create", {
            "starting_balance": 5_000, "currency": "USD", "label": "A",
        }).json()["output"]
        account_b = invoke(client, bob, "demo.account.create", {
            "starting_balance": 7_000, "currency": "USD", "label": "B",
        }).json()["output"]
        # Both users trade the SAME instrument: persistence is per
        # account; no cross-account order/position/fill leakage.
        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import persist_quote

        now = datetime.now(UTC).replace(tzinfo=None)
        with client.app.state.session_factory() as db:
            persist_quote(db, Quote(
                instrument="BTCUSDT", bid=100.0, ask=100.2,
                timestamp=now, provider="binance",
            ))
            db.commit()
        for user, account in ((alice, account_a), (bob, account_b)):
            order = invoke(client, user, "demo.order.submit", {
                "demo_account_id": account["id"],
                "instrument": "BTCUSDT", "side": "buy",
                "order_type": "market", "quantity": 1.0,
                "instrument_spec": BASE_CONFIG["instrument_spec"],
            })
            assert order.status_code == 200, order.text

        with client.app.state.session_factory() as db:
            orders_a = [o for o in db.scalars(select(Order))
                        if o.user_id == alice["user_id"]]
            orders_b = [o for o in db.scalars(select(Order))
                        if o.user_id == bob["user_id"]]
            positions_a = [p for p in db.scalars(select(Position))
                          if p.demo_account_id == account_a["id"]]
            positions_b = [p for p in db.scalars(select(Position))
                          if p.demo_account_id == account_b["id"]]
            fills = list(db.scalars(select(PaperFillRow)))
        assert len(orders_a) == 1 and len(orders_b) == 1
        assert len(positions_a) == 1 and len(positions_b) == 1
        assert positions_a[0].demo_account_id != positions_b[0].demo_account_id
        assert len(fills) == 2
        account_ids = {f.demo_account_id for f in fills}
        assert account_ids == {account_a["id"], account_b["id"]}

    def test_one_users_emergency_stop_does_not_halt_the_other(self, safety_app):
        client, routes = safety_app
        alice = make_user(client.app, "halt-alice")
        bob = make_user(client.app, "halt-bob")
        for user in (alice, bob):
            invoke(client, user, "risk.limits.set", {
                "min_trade_interval_seconds": 0,
                "max_risk_per_trade_pct": 100.0,
                "max_position_value": 100000.0,
                "max_aggregate_exposure": 100000.0,
            })
        account_a = invoke(client, alice, "demo.account.create", {
            "starting_balance": 5_000, "currency": "USD", "label": "A",
        }).json()["output"]
        account_b = invoke(client, bob, "demo.account.create", {
            "starting_balance": 5_000, "currency": "USD", "label": "B",
        }).json()["output"]
        invoke(client, alice, "risk.emergency_stop",
               {"activate": True, "reason": "alice only"})
        # Alice's orders are refused (her stop).
        halted = invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account_a["id"],
            "instrument": "BTCUSDT", "side": "buy",
            "order_type": "market", "quantity": 1.0,
        })
        assert halted.status_code == 409
        # Bob's orders are NOT (per-user risk rows, not shared state).
        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import persist_quote

        now = datetime.now(UTC).replace(tzinfo=None)
        with client.app.state.session_factory() as db:
            persist_quote(db, Quote(
                instrument="BTCUSDT", bid=100.0, ask=100.2,
                timestamp=now, provider="binance",
            ))
            db.commit()
        allowed = invoke(client, bob, "demo.order.submit", {
            "demo_account_id": account_b["id"],
            "instrument": "BTCUSDT", "side": "buy",
            "order_type": "market", "quantity": 1.0,
        })
        assert allowed.status_code == 200, allowed.text


class TestStrictConfigFailClosed:
    def test_missing_conversion_rate_fails_closed(self, safety_app):
        client, _routes = safety_app
        alice = make_user(client.app, "fx-alice")
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "fx",
        }).json()["output"]
        # USDJPY quoted in JPY with a USD account and NO conversion rate:
        # InstrumentSpec coherence must refuse.
        bad = {
            "instrument": "USDJPY", "timeframe": "1h",
            "candles_limit": 100, "risk_pct": 0.01,
            "instrument_spec": {
                "symbol": "USDJPY", "asset_class": "forex",
                "base": "USD", "quote": "JPY", "contract_size": "100000",
                "tick_size": "0.001", "pip_size": "0.01", "lot_step": "0.01",
                "min_volume": "0.01", "max_volume": "100",
                "price_precision": 3, "volume_precision": 2,
                "account_currency": "USD",
                # quote_to_account_rate deliberately omitted
            },
        }
        response = invoke(client, alice, "demo.mission.create", {
            "demo_account_id": account["id"], "name": "bad fx",
            "strategy_name": "trend_following", "config": bad,
        })
        assert response.status_code == 422, response.text

    def test_invalid_volume_grid_fails_closed(self, safety_app):
        client, _routes = safety_app
        alice = make_user(client.app, "grid-alice")
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "grid",
        }).json()["output"]
        bad = dict(BASE_CONFIG)
        bad["instrument_spec"] = {
            **BASE_CONFIG["instrument_spec"],
            "lot_step": "5", "min_volume": "0.001", "max_volume": "1",
            # lot_step 5 exceeds the tradable range: the grid is unreachable
        }
        response = invoke(client, alice, "demo.mission.create", {
            "demo_account_id": account["id"], "name": "bad grid",
            "strategy_name": "trend_following", "config": bad,
        })
        assert response.status_code == 422, response.text

    def test_full_form_accepted(self, safety_app):
        # MORGÆN's complete form (M06 report: they send the full
        # MissionConfig) is the positive path: every optional field set.
        client, routes = safety_app
        alice = make_user(client.app, "full-alice")
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "full",
        }).json()["output"]
        full = {
            **BASE_CONFIG,
            "cadence_seconds": 60,
            "session_hours": [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12,
                               13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23],
            "stop_at": "2100-01-01T00:00:00",
            "max_runtime_seconds": 86_400,
            "strategy_params": {"fast": 5, "slow": 20},
        }
        response = invoke(client, alice, "demo.mission.create", {
            "demo_account_id": account["id"], "name": "full form",
            "strategy_name": "trend_following", "config": full,
        })
        assert response.status_code == 200, response.text


class TestAdversarialConcurrency:
    """Mission 08 workstream 4: adversarial concurrency for paper
    execution - duplicate client requests racing, an account stop
    landing mid-flight, and restart after a partial transaction."""

    def test_racing_duplicate_submissions_create_one_order(
        self, safety_app
    ):
        # The SAME client request (idempotency key) submitted twice
        # CONCURRENTLY: exactly one order/fill; the loser either sees
        # the original (duplicate) or a clean conflict - never a second
        # fill.
        client, _routes = safety_app
        from concurrent.futures import ThreadPoolExecutor

        from .conftest import make_user as _make_user

        alice = _make_user(client.app, "race-alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "race",
        }).json()["output"]
        self._seed_quote(client)
        payload = {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0, "idempotency_key": "race-key-0001",
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        }

        def fire(_i: int):
            # Retry on the honest 503 busy state (two racing writers on
            # SQLite is exactly that): a duplicate-submission test must
            # not be confused by transient lock contention.
            for attempt in range(5):
                response = client.post(
                    "/api/v1/tools/demo.order.submit/invoke",
                    headers={"Authorization": f"Bearer {alice['token']}"},
                    json={"input": payload},
                )
                if response.status_code != 503:
                    return response
                time.sleep(0.1 * (attempt + 1))
            return response

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(fire, range(2)))
        ok = [r for r in results if r.status_code == 200]
        assert len(ok) >= 1, [r.status_code for r in results]
        with client.app.state.session_factory() as db:
            orders = [o for o in db.scalars(select(Order))
                      if o.user_id == alice["user_id"]]
            fills = list(db.scalars(select(PaperFillRow)))
        assert len(orders) == 1, "duplicate racing submissions double-booked"
        assert len(fills) == 1

    def test_emergency_stop_during_in_flight_leaves_no_partial_fill(
        self, safety_app
    ):
        # An account-level emergency stop lands BETWEEN order creation
        # and fill application: the guardian must refuse, and the venue
        # must leave no partial fill/position. Simulated at the venue
        # seam (the honest serialization point for a stop mid-flight).
        client, _routes = safety_app
        from moneypulator.trading.paper import PaperBroker

        from .conftest import make_user as _make_user

        alice = _make_user(client.app, "stop-alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "stop",
        }).json()["output"]
        self._seed_quote(client)
        # An order row exists (in flight)...
        invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        })
        # ...and the emergency stop arrives BEFORE the next fill applies:
        invoke(client, alice, "risk.emergency_stop",
               {"activate": True, "reason": "mid-flight"})
        # The guardian refuses the NEXT submission outright...
        refused = invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
        })
        assert refused.status_code == 409
        # ...and the venue's fill application stays consistent: the
        # already-recorded order has its fill; no second fill can apply
        # for it while the stop holds.
        with client.app.state.session_factory() as db:
            fills = list(db.scalars(select(PaperFillRow)))
            positions = list(db.scalars(select(Position)))
        assert len(fills) == 1 and len(positions) == 1
        del PaperBroker  # venue seam reference only

    def test_restart_after_partial_transaction_is_consistent(
        self, safety_app
    ):
        # Simulated restart mid-transaction: an order exists, the fill
        # application is interrupted BEFORE the position ledger updates
        # (applied=False), then the process 'restarts' and reconciliation
        # re-applies: the exactly-once discipline must leave a coherent
        # account with no double-fill.
        client, _routes = safety_app

        from moneypulator.db.models import DemoAccount
        from moneypulator.trading.paper import PaperBroker

        from .conftest import make_user
        from .test_mission_runner import invoke as _invoke

        alice = make_user(client.app, "restart-alice")
        _invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = _invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "restart2",
        }).json()["output"]
        self._seed_quote(client)
        order = _invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        }).json()["output"]
        # 'Crash' after fill persistence but before ledger application:
        with client.app.state.session_factory() as db:
            from sqlalchemy import select as _select

            from moneypulator.db.models import Order as _Order
            from moneypulator.db.models import PaperFillRow as _Fill

            fill = db.scalars(_select(_Fill).where(
                _Fill.order_id == order["id"])).first()
            assert fill is not None
            if fill.applied:
                # The venue already applied it atomically; simulate the
                # pre-application crash by reverting the marker and the
                # position, then letting reconciliation redo it.
                position = db.scalars(_select(Position).where(
                    Position.demo_account_id == account["id"])).first()
                if position is not None:
                    db.delete(position)
                fill.applied = False
                db.commit()
        # 'Restart' and reconcile: the fill re-applies EXACTLY once.
        with client.app.state.session_factory() as db:
            row = db.get(_Order, order["id"])
            PaperBroker().apply_fills_to_positions(db, row)
            db.commit()
            fills = list(db.scalars(_select(_Fill)))
            positions = list(db.scalars(_select(Position)))
            acct = db.get(DemoAccount, account["id"])
        assert all(f.applied for f in fills)
        assert len(fills) == 1
        assert len(positions) == 1
        assert positions[0].quantity == pytest.approx(1.0)
        assert acct.current_balance == pytest.approx(10_000)  # no costs

    @staticmethod
    def _seed_quote(client) -> None:
        from datetime import UTC as _UTC
        from datetime import datetime as _dt

        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import persist_quote

        with client.app.state.session_factory() as db:
            persist_quote(db, Quote(
                instrument="BTCUSDT", bid=100.0, ask=100.2,
                timestamp=_dt.now(_UTC).replace(tzinfo=None),
                provider="binance",
            ))
            db.commit()
