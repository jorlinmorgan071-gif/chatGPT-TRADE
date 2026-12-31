"""PostgreSQL verification (Mission 04 §1): the production database path.

Opt-in via environment: skips unless ``pgserver`` (embedded PostgreSQL)
and ``psycopg`` are importable - install with::

    pip install pgserver "psycopg[binary]"

What it proves on REAL PostgreSQL (verified 2026-12-31, results in the
Mission 04 report):

- the full Alembic chain upgrades cleanly and matches the models
  (drift check) - no SQLite-only assumptions;
- the mission queue's select-then-CAS claim is exactly-once across
  concurrent workers under PostgreSQL row locking;
- concurrent cross-session writes complete without errors (the
  single-writer ceiling that applies to SQLite does not apply here).

This is the documented production path for multi-worker deployments;
SQLite remains correct (single-writer serialized) but throughput-bound.
"""

from __future__ import annotations

import threading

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


class TestPostgreSQLProductionPath:
    def test_migrations_upgrade_and_drift_check(self, pg_url):
        from pathlib import Path

        from alembic import command
        from alembic.config import Config

        from moneypulator.app import run_migrations

        run_migrations(pg_url)
        root = Path(__file__).resolve().parents[1]
        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "alembic"))
        cfg.attributes["db_url"] = pg_url
        command.check(cfg)  # raises on any drift between models and head

    def test_queue_claims_exactly_once_across_workers(self, pg_url):
        from moneypulator.db.models import User
        from moneypulator.db.session import build_engine, build_session_factory
        from moneypulator.worker import queue

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        with sf() as session:
            user = User(username="pg_queue_user")
            session.add(user)
            session.flush()
            for i in range(10):
                queue.enqueue(
                    session, user_id=user.id, workflow="research_question",
                    input_payload={"q": i}, idempotency_key=f"k{i}",
                )
            session.commit()

        claimed: list[str] = []
        lock = threading.Lock()

        def claimer(worker_id: str) -> None:
            while True:
                job = queue.claim_next(sf, worker_id=worker_id, lease_seconds=60)
                if job is None:
                    return
                with lock:
                    claimed.append(job.id)

        threads = [
            threading.Thread(target=claimer, args=(f"pg-worker-{i}",))
            for i in range(3)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        assert len(claimed) == 10
        assert len(set(claimed)) == 10  # exactly-once under row locks

    def test_concurrent_cross_session_writes_complete(self, pg_url):
        from sqlalchemy import select

        from moneypulator.db.models import User
        from moneypulator.db.session import build_engine, build_session_factory

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        errors: list[str] = []

        def writer(i: int) -> None:
            try:
                with sf() as session:
                    session.add(User(username=f"pg_conc_{i}"))
                    session.commit()
            except Exception as exc:  # noqa: BLE001 - recorded, asserted
                errors.append(str(exc)[:100])

        threads = [
            threading.Thread(target=writer, args=(i,)) for i in range(12)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)

        with sf() as session:
            count = len(
                list(session.scalars(
                    select(User).where(User.username.like("pg_conc_%"))
                ))
            )
        assert errors == []
        assert count == 12
