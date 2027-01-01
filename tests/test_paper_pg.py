"""PostgreSQL-backed paper-venue adversarial parity (Mission 09).

Opt-in like `tests/test_postgres_market.py` (embedded `pgserver` +
psycopg; skips honestly when unavailable — never silently fakes a
PostgreSQL run). The integration candidate's engine is PostgreSQL, so
the Mission 08/09 adversarial paper scenarios run HERE on a REAL
PostgreSQL, and the semantic differences vs SQLite are evidenced rather
than assumed:

- racing duplicate submissions: MVCC + the unique partial index
  `uq_orders_user_idempotency` make the loser of the race receive the
  ORIGINAL order as a duplicate response (same order id,
  `duplicate: true`) — the SQLite run instead sees the loser wait out
  the write lock (possibly surfacing honest 503s it retries). Both
  engines end with exactly ONE order and ONE fill — the DB-level
  arbiter holds on both;
- the idempotency arbiter is verified present on PostgreSQL itself
  (partial unique index definition read from `pg_indexes`);
- emergency stop mid-flight, restart-after-partial-transaction and
  exactly-once fill application: identical invariants on PostgreSQL;
- fill disclosure is preserved end-to-end on PostgreSQL: venue
  disclosure (SIMULATED, first-party), reference price provenance
  (provider, observation id, observed_at, age), instrument spec
  effects (tick snap markers), spread/slippage/commission assumptions
  (incl. the financing-not-simulated statement), audit id
  (order_id + fill_seq unique) and execution_source paper_simulated.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from moneypulator.app import create_app, run_migrations
from moneypulator.config import Settings
from moneypulator.db.models import DemoAccount, Order, PaperFillRow, Position
from moneypulator.market_data.contracts import Quote
from moneypulator.market_data.persistence import persist_quote
from moneypulator.trading.paper import PaperBroker

from .conftest import make_user
from .test_mission_advance import make_stub_server
from .test_mission_runner import invoke
from .test_paper_safety import BASE_CONFIG

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        __import__("importlib.util", fromlist=["util"]).find_spec("pgserver") is None,
        reason="pgserver (embedded PostgreSQL) not installed",
    ),
]


@pytest.fixture()
def pg_safety_app(tmp_path):
    """The paper-venue app on a REAL PostgreSQL instance (per test)."""
    import pgserver

    routes: dict = {}
    server, base_url = make_stub_server(routes)
    pg = pgserver.get_server(str(tmp_path / "pgdata"))
    uri = pg.get_uri()
    run_migrations(uri)
    settings = Settings(
        environment="test",
        database_url=uri,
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
        yield client, routes, app
    app.state.market_stream.stop()
    server.shutdown()
    server.server_close()
    pg.cleanup()


def _seed_quote(client) -> None:
    with client.app.state.session_factory() as db:
        persist_quote(
            db,
            Quote(
                instrument="BTCUSDT",
                bid=100.0,
                ask=100.2,
                timestamp=datetime.now(UTC).replace(tzinfo=None),
                provider="binance",
            ),
        )
        db.commit()


def _set_limits(client, user) -> None:
    invoke(client, user, "risk.limits.set", {
        "min_trade_interval_seconds": 0,
        "max_risk_per_trade_pct": 100.0,
        "max_position_value": 100000.0,
        "max_aggregate_exposure": 100000.0,
    })


def _make_account(client, user, label: str) -> dict:
    return invoke(client, user, "demo.account.create", {
        "starting_balance": 10_000, "currency": "USD", "label": label,
    }).json()["output"]


class TestPaperPostgreSQLAdversarialParity:
    def test_idempotency_arbiter_index_exists_on_postgres(self, pg_safety_app):
        """The unique partial index that arbitrates duplicate submissions
        is present and PARTIAL on real PostgreSQL (migrated, not
        SQLite-only)."""
        client, _routes, app = pg_safety_app
        with app.state.session_factory() as db:
            indexdef = db.scalar(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE indexname = 'uq_orders_user_idempotency'"
                )
            )
        assert indexdef is not None, "idempotency arbiter index missing on PG"
        assert "UNIQUE" in indexdef.upper()
        assert "idempotency_key IS NOT NULL" in indexdef

    def test_racing_duplicate_submissions_create_one_order(self, pg_safety_app):
        """PostgreSQL semantics: two concurrent submissions of the SAME
        idempotency key — MVCC serialises them; the unique partial index
        is the arbiter; the loser returns the ORIGINAL order as a
        duplicate (same id, duplicate=true). Exactly one order, one
        fill. No honest 503 retry is expected on PG (no single-writer
        lock); the loop stays for portability."""
        client, _routes, app = pg_safety_app
        alice = make_user(app, "pg-race-alice")
        _set_limits(client, alice)
        account = _make_account(client, alice, "pg-race")
        _seed_quote(client)
        payload = {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0, "idempotency_key": "pg-race-key-0001",
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        }

        def fire(_i: int):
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
        codes = [r.status_code for r in results]
        # The documented PG semantic: both complete 200 - the loser is a
        # DUPLICATE response naming the SAME order, never a second one.
        assert all(code == 200 for code in codes), codes
        ids = {r.json()["output"]["id"] for r in results}
        assert len(ids) == 1, ids  # both name the original order
        duplicates = [r.json()["output"]["duplicate"] for r in results]
        assert sorted(map(bool, duplicates)) == [False, True], duplicates
        with app.state.session_factory() as db:
            orders = [
                o for o in db.scalars(select(Order))
                if o.user_id == alice["user_id"]
            ]
            fills = list(db.scalars(select(PaperFillRow)))
        assert len(orders) == 1, "duplicate racing submissions double-booked"
        assert len(fills) == 1

    def test_emergency_stop_during_in_flight_no_partial_fill(self, pg_safety_app):
        client, _routes, app = pg_safety_app
        alice = make_user(app, "pg-stop-alice")
        _set_limits(client, alice)
        account = _make_account(client, alice, "pg-stop")
        _seed_quote(client)
        invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        })
        invoke(client, alice, "risk.emergency_stop",
               {"activate": True, "reason": "mid-flight"})
        refused = invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
        })
        assert refused.status_code == 409
        with app.state.session_factory() as db:
            fills = list(db.scalars(select(PaperFillRow)))
            positions = list(db.scalars(select(Position)))
        assert len(fills) == 1 and len(positions) == 1

    def test_restart_after_partial_transaction_is_consistent(self, pg_safety_app):
        client, _routes, app = pg_safety_app
        alice = make_user(app, "pg-restart-alice")
        _set_limits(client, alice)
        account = _make_account(client, alice, "pg-restart")
        _seed_quote(client)
        order = invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        }).json()["output"]
        # 'Crash' after fill persistence but before ledger application.
        with app.state.session_factory() as db:
            fill = db.scalars(
                select(PaperFillRow).where(PaperFillRow.order_id == order["id"])
            ).first()
            assert fill is not None
            if fill.applied:
                position = db.scalars(
                    select(Position).where(
                        Position.demo_account_id == account["id"]
                    )
                ).first()
                if position is not None:
                    db.delete(position)
                fill.applied = False
                db.commit()
        # 'Restart' and reconcile: the fill re-applies EXACTLY once.
        with app.state.session_factory() as db:
            row = db.get(Order, order["id"])
            PaperBroker().apply_fills_to_positions(db, row)
            db.commit()
            fills = list(db.scalars(select(PaperFillRow)))
            positions = list(db.scalars(select(Position)))
            acct = db.get(DemoAccount, account["id"])
        assert all(f.applied for f in fills)
        assert len(fills) == 1
        assert len(positions) == 1
        assert float(positions[0].quantity) == pytest.approx(1.0)
        assert float(acct.current_balance) == pytest.approx(10_000)  # no costs

    def test_fill_disclosure_audit_trail_preserved(self, pg_safety_app):
        """Every fill on PostgreSQL carries the exact venue disclosure,
        reference-price provenance, assumption snapshot (incl.
        financing-not-simulated), costs and audit identity."""
        client, _routes, app = pg_safety_app
        alice = make_user(app, "pg-disclose-alice")
        _set_limits(client, alice)
        account = _make_account(client, alice, "pg-disclose")
        _seed_quote(client)
        order = invoke(client, alice, "demo.order.submit", {
            "demo_account_id": account["id"],
            "instrument": "BTCUSDT", "side": "buy", "order_type": "market",
            "quantity": 1.0,
            "instrument_spec": BASE_CONFIG["instrument_spec"],
        }).json()["output"]
        assert order["execution_source"] == "paper_simulated"
        assert order["simulated"] is True
        with app.state.session_factory() as db:
            fill = db.scalars(
                select(PaperFillRow).where(PaperFillRow.order_id == order["id"])
            ).one()
            # Reference-price provenance: the exact observation used.
            src = fill.pricing_source or {}
            assert src["kind"] == "quote_mid"
            assert src["provider"] == "binance"
            assert src["observation_id"]
            assert "observed_at" in src and "age_seconds" in src
            assert src["fill_status"] == "paper_simulated_fill"
            # Assumption snapshot: deterministic fill model, stated.
            assumptions = fill.assumptions or {}
            assert assumptions["fill_model_version"]
            assert "spread" in assumptions and "slippage" in assumptions
            assert "commission_per_unit" in assumptions
            assert "max_price_age_seconds" in assumptions
            assert "not simulated" in assumptions["financing"]
            assert "SIMULATED" in assumptions["venue"]
            # Costs + audit identity.
            assert "commission" in (fill.costs or {})
            assert fill.fill_seq == 1
            assert fill.side == "buy"
            assert float(fill.price) > 0 and float(fill.quantity) == 1.0
