"""Database migration behaviour: fresh upgrade, schema presence, FK integrity."""

from __future__ import annotations

import sqlalchemy
from sqlalchemy import inspect

from moneypulator.db.models import Conversation, User
from moneypulator.db.session import build_engine

EXPECTED_TABLES = {
    "users", "auth_identities", "api_keys", "sessions",
    "conversations", "messages", "memories",
    "agents", "tool_executions", "missions", "mission_tasks",
    "events", "audit_events", "notifications",
    "ai_turns", "stored_files",
    "market_observations", "strategies", "demo_accounts",
    "orders", "positions", "journal_entries", "performance_metrics",
}


class TestMigrations:
    def test_app_startup_migrates_fresh_database(self, session_factory):
        """The app fixture runs with run_migrations=True: every table exists."""
        engine = session_factory.kw["bind"]
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert EXPECTED_TABLES.issubset(tables), EXPECTED_TABLES - tables

    def test_persistence_round_trip(self, session_factory):
        with session_factory() as db:
            user = User(username="round_trip")
            db.add(user)
            db.commit()

        with session_factory() as db:
            loaded = db.query(User).filter_by(username="round_trip").one()
            conversation = Conversation(user_id=loaded.id, title="persisted")
            db.add(conversation)
            db.commit()
            assert conversation.id.startswith("cnv_")

        with session_factory() as db:
            rows = db.query(Conversation).all()
            assert len(rows) == 1
            assert rows[0].title == "persisted"

    def test_foreign_keys_enforced(self, session_factory):
        with session_factory() as db:
            db.add(Conversation(id="cnv_bad", user_id="usr_does_not_exist", title="x"))
            try:
                db.commit()
                raised = False
            except sqlalchemy.exc.IntegrityError:
                raised = True
                db.rollback()
            assert raised, "FK constraint must reject orphaned rows"

    def test_alembic_head_matches_models(self, tmp_path):
        """No drift: a DB created by the migration equals one created from models.

        This catches the classic failure where someone edits ``models.py``
        without adding a migration - the two schemas would diverge.
        """
        from moneypulator.app import run_migrations
        from moneypulator.db.models import Base

        # Database A: migration path (what production actually runs).
        migrated_url = f"sqlite:///{tmp_path}/migrated.db"
        run_migrations(migrated_url)

        # Database B: declarative metadata (source of truth for models).
        models_url = f"sqlite:///{tmp_path}/models.db"
        models_engine = build_engine(models_url)
        Base.metadata.create_all(models_engine)

        def schema_signature(engine):
            inspector = inspect(engine)
            signature = set()
            for table in sorted(inspector.get_table_names()):
                if table == "alembic_version":  # migration bookkeeping
                    continue
                for column in inspector.get_columns(table):
                    signature.add((table, column["name"]))
                for fk in inspector.get_foreign_keys(table):
                    signature.add((table, "fk->" + fk["referred_table"]))
            return signature

        migrated_engine = build_engine(migrated_url)
        assert schema_signature(migrated_engine) == schema_signature(models_engine)
