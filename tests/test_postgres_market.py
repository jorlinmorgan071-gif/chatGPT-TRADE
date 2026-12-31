"""PostgreSQL-backed market-layer integration checks (Mission 06).

Opt-in like Lin's `tests/test_postgres.py` (embedded `pgserver` +
`psycopg`; skips honestly when unavailable — never silently fakes a
PostgreSQL run). What this adds on top of Lin's PG proof, for MY layer:

- the full Alembic chain upgrades and matches the models on real
  PostgreSQL (market_observations / paper_fills included);
- market observations persist + are queryable through the portable
  kind-mapping (quotes vs candles) on real PostgreSQL — no SQLite-only
  JSON assumptions;
- paper fills persist with the audit trail and the (order_id, fill_seq)
  uniqueness holds on real PostgreSQL;
- latest_reference_price (the execution-pricing lookup) returns the
  same truth on PostgreSQL as on SQLite.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        __import__("importlib.util", fromlist=["util"]).find_spec("pgserver") is None,
        reason="pgserver (embedded PostgreSQL) not installed",
    ),
]


@pytest.fixture()
def pg_url(tmp_path):
    """A REAL fresh PostgreSQL instance, fully migrated, per test."""
    import pgserver

    server = pgserver.get_server(str(tmp_path))
    uri = server.get_uri()
    from moneypulator.app import run_migrations

    run_migrations(uri)
    yield uri
    server.cleanup()


class TestPostgreSQLMarketLayer:
    def test_market_schema_migrates_cleanly(self, pg_url):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config

        root = Path(__file__).resolve().parents[1]
        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "alembic"))
        cfg.attributes["db_url"] = pg_url
        command.check(cfg)  # raises on drift between models and head

    def test_observations_persist_and_query_portably(self, pg_url):

        from moneypulator.db.session import build_engine, build_session_factory
        from moneypulator.market_data.contracts import Candle, CandleSeries, Quote, Timeframe
        from moneypulator.market_data.persistence import (
            list_observations,
            persist_candles,
            persist_quote,
        )

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        now = datetime.now(UTC).replace(tzinfo=None)
        with sf() as session:
            quote = Quote(
                instrument="BTCUSDT", bid=100.1, ask=100.2,
                timestamp=now - timedelta(seconds=1),
                provider="binance", quality="live",
            )
            assert persist_quote(session, quote) is True
            # Idempotent second insert: no duplicate row on PostgreSQL.
            assert persist_quote(session, quote) is False
            series = CandleSeries(
                instrument="BTCUSDT", timeframe=Timeframe.M1,
                provider="binance", quality="historical",
                candles=[Candle(
                    opened_at=now - timedelta(minutes=2),
                    open=100.0, high=101.0, low=99.0, close=100.5,
                    volume=12.5, complete=True,
                )],
            )
            inserted, skipped = persist_candles(session, series)
            assert (inserted, skipped) == (1, 0)
            session.commit()

        with sf() as session:
            rows = list_observations(session, instrument="BTCUSDT")
            assert len(rows) == 2
            quotes = list_observations(session, kind="quote")
            candles = list_observations(session, kind="candle")
            assert len(quotes) == 1 and len(candles) == 1
            # Portable payload truth on PostgreSQL JSON:
            assert quotes[0].payload["transport"] == "rest"
            assert candles[0].payload["complete"] is True

    def test_reference_price_lookup_is_portable(self, pg_url):
        from moneypulator.db.session import build_engine, build_session_factory
        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import (
            latest_reference_price,
            persist_quote,
        )

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        now = datetime.now(UTC).replace(tzinfo=None)
        with sf() as session:
            persist_quote(session, Quote(
                instrument="EURUSD", bid=1.048, ask=1.049,
                timestamp=now, provider="oanda", quality="live",
            ))
            session.commit()
            reference = latest_reference_price(session, "EURUSD")
        assert reference is not None
        assert reference.price == pytest.approx(1.0485)
        assert reference.provider == "oanda"   # the executable-source name

    def test_paper_fill_uniqueness_holds(self, pg_url):
        from sqlalchemy import select

        from moneypulator.db.models import (
            DemoAccount,
            Order,
            PaperFillRow,
            User,
        )
        from moneypulator.db.session import build_engine, build_session_factory

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        # Real PostgreSQL enforces the FK chain (SQLite fixtures often
        # sidestep it): create the user -> account -> order first.
        with sf() as session:
            user = User(id="u_pg", username="pg_paper_user")
            session.add(user)
            session.flush()
            account = DemoAccount(
                id="acc_pg", user_id="u_pg", currency="USD",
                broker="paper-simulated",
                starting_balance=10_000.0, current_balance=10_000.0,
            )
            session.add(account)
            session.flush()
            order = Order(
                id="ord_pg", user_id="u_pg", demo_account_id="acc_pg",
                instrument="EURUSD", side="buy", order_type="market",
                quantity=100.0, status="submitted",
            )
            session.add(order)
            session.commit()
        base = {
            "id": "pfl_pg_test_1", "order_id": "ord_pg", "user_id": "u_pg",
            "demo_account_id": "acc_pg", "instrument": "EURUSD",
            "fill_seq": 1, "side": "buy", "price": 1.0485,
            "quantity": 100.0,
            "costs": {"commission": 25.0},
            "assumptions": {"simulated": True},
            "pricing_source": {"fill_status": "paper_simulated_fill"},
        }
        with sf() as session:
            session.add(PaperFillRow(**base))
            session.commit()
        # A second fill with the SAME (order_id, fill_seq) is rejected by
        # the database constraint itself on real PostgreSQL.
        with sf() as session:
            session.add(PaperFillRow(**{**base, "id": "pfl_pg_test_2"}))
            with pytest.raises(Exception, match="unique|duplicate"):
                session.commit()
        with sf() as session:
            rows = list(session.scalars(select(PaperFillRow)))
            assert len(rows) == 1

    def test_concurrent_quote_persistence_is_safe(self, pg_url):
        from moneypulator.db.session import build_engine, build_session_factory
        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import persist_quote

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        now = datetime.now(UTC).replace(tzinfo=None)
        errors: list[str] = []
        barrier = threading.Barrier(4)

        def writer(worker: int) -> None:
            try:
                barrier.wait()
                with sf() as session:
                    for i in range(5):
                        quote = Quote(
                            instrument=f"SYM{worker}{i}", bid=1.0, ask=1.1,
                            timestamp=now, provider="binance",
                        )
                        persist_quote(session, quote)
                    session.commit()
            except Exception as exc:  # noqa: BLE001 - collected, asserted below
                errors.append(f"{worker}: {exc}")

        threads = [
            threading.Thread(target=writer, args=(i,)) for i in range(4)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert errors == []  # concurrent market writes never fail on PG
        with sf() as session:
            from sqlalchemy import func, select

            from moneypulator.db.models import MarketObservation

            count = session.scalar(
                select(func.count()).select_from(MarketObservation)
            )
        assert count == 20  # 4 workers x 5 distinct instruments
