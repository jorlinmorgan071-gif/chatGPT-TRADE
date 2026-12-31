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


# --------------------------------------------------------------------------- #
# Mission 05 §5: AI/file/job paths on real PostgreSQL
# --------------------------------------------------------------------------- #


def _pg_app(pg_url, tmp_path):
    """Real platform app on real PostgreSQL (in-process, no live AI)."""
    from moneypulator.app import create_app
    from moneypulator.config import Settings

    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=pg_url,
        secret_key="pg-test-secret-key-0123456789",
        run_migrations=False,  # the fixture already migrated
        files_root=str(tmp_path / "pg-files"),
        ai_work_dir=str(tmp_path / "pg-ai"),
    )
    return create_app(settings)


class TestPostgreSQLAIAndFiles:
    def test_agent_turn_persists_provenance_and_messages(self, pg_url, tmp_path):
        """Full agent turn (scripted AI double) against real PostgreSQL:
        messages, AI provenance rows and the assistant metadata commit."""
        from fastapi.testclient import TestClient
        from sqlalchemy import select

        from moneypulator.agents.ai_runtime import AgentRuntime
        from moneypulator.ai.contracts import ProviderKind
        from moneypulator.ai.roster import Roster
        from moneypulator.ai.router import AIRouter
        from moneypulator.ai.service import AIService
        from moneypulator.db.models import AITurn
        from moneypulator.memory.service import MemoryService

        app = _pg_app(pg_url, tmp_path)
        # REAL AIService + real runtime; only the PROVIDER is a scripted
        # test double - so real provenance rows are written to PG.
        from tests.test_agent_runtime import STUB_MODEL, StubScriptedAI

        stub = StubScriptedAI([
            '{"roles": ["quant_strategy"], "reasoning": "math"}',
            'TOOL_CALL: {"tool": "math.evaluate", "input": {"expression": "6*7"}}',
            "FINAL: six times seven is 42",
            "The answer is 42 (math.evaluate).",
        ])
        app.state.ai_router = AIRouter(
            Roster(models=[STUB_MODEL]), {ProviderKind.ZAI_CLI: stub}
        )
        app.state.ai_service = AIService(
            app.state.ai_router, app.state.bus
        )
        app.state.agent_runtime = AgentRuntime(
            settings=app.state.settings,
            ai_service=app.state.ai_service,
            tools=app.state.tools,
            memory=MemoryService(),
            bus=app.state.bus,
            session_factory=app.state.session_factory,
        )
        client = TestClient(app)
        from tests.conftest import auth, make_user

        alice = make_user(app, "pg_agent_user")
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "pg"},
        ).json()["id"]
        response = client.post(
            f"/api/v1/ai/conversations/{conversation_id}/agent-turn",
            headers=auth(alice),
            json={"message": "what is 6*7?"},
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        assert "42" in payload["response"]
        assert payload["specialists"][0]["evidence"]["quality"] == "tool_backed"

        with app.state.session_factory() as db:
            rows = list(db.scalars(select(AITurn).where(
                AITurn.conversation_id == conversation_id
            )))
            assert rows, "AI provenance missing on PostgreSQL"
            assert all(r.provider == "stub" for r in rows)
            from moneypulator.db.models import ToolExecution
            executions = list(db.scalars(select(ToolExecution).where(
                ToolExecution.tool_name == "math.evaluate"
            )))
            assert executions and executions[0].output["value"] == 42.0

    def test_file_intake_and_extraction_on_postgres(
        self, pg_url, tmp_path
    ):
        from fastapi.testclient import TestClient

        from tests.conftest import auth, make_user

        app = _pg_app(pg_url, tmp_path)
        client = TestClient(app)
        alice = make_user(app, "pg_file_user")

        docx = _tiny_docx()
        upload = client.post(
            "/api/v1/files", headers=auth(alice),
            files={"file": ("contract.docx", docx)},
        )
        assert upload.status_code == 201, upload.text
        file_id = upload.json()["file_id"]

        listing = client.get("/api/v1/files", headers=auth(alice)).json()
        assert listing["items"][0]["file_id"] == file_id

        extraction = client.post(
            "/api/v1/tools/file.document.extract/invoke",
            headers=auth(alice),
            json={"input": {"file_id": file_id}},
        )
        assert extraction.status_code == 200, extraction.text
        blocks = extraction.json()["output"]["blocks"]
        assert any("lot size" in b["text"] for b in blocks)

        purge = client.delete(f"/api/v1/files/{file_id}", headers=auth(alice))
        assert purge.status_code == 204

    def test_background_job_full_lifecycle_on_postgres(self, pg_url):
        """enqueue -> claim -> complete with events, on real PG."""
        from moneypulator.db.models import MissionJob, User
        from moneypulator.db.session import build_engine, build_session_factory
        from moneypulator.worker import queue

        engine = build_engine(pg_url)
        sf = build_session_factory(engine)
        with sf() as session:
            user = User(username="pg_lifecycle_user")
            session.add(user)
            session.flush()
            job = queue.enqueue(
                session, user_id=user.id, workflow="research_question",
                input_payload={"q": 1},
            )
            session.commit()
            job_id = job.id

        claimed = queue.claim_next(sf, worker_id="pg-worker", lease_seconds=60)
        assert claimed is not None and claimed.id == job_id
        assert claimed.status == "running"

        queue.complete(
            sf, job_id=job_id, worker_id="pg-worker", status="succeeded"
        )
        with sf() as session:
            fresh = session.get(MissionJob, job_id)
            assert fresh.status == "succeeded"
            assert fresh.finished_at is not None
            assert fresh.leased_by is None

    def test_concurrent_tool_executions_on_postgres(self, pg_url, tmp_path):
        """Parallel tool invocations (registry-enforced) against real PG."""
        import threading

        from fastapi.testclient import TestClient

        from tests.conftest import auth, make_user

        app = _pg_app(pg_url, tmp_path)
        client = TestClient(app)
        alice = make_user(app, "pg_tools_user")
        errors: list[str] = []
        lock = threading.Lock()

        def call(i: int) -> None:
            response = client.post(
                "/api/v1/tools/math.evaluate/invoke",
                headers=auth(alice),
                json={"input": {"expression": f"{i} * {i}"}},
            )
            if response.status_code != 200:
                with lock:
                    errors.append(response.text[:100])

        threads = [threading.Thread(target=call, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert errors == []

    def test_clean_upgrade_yields_exactly_one_intended_head(self, pg_url):
        """Acceptance (Mission 06): a clean PostgreSQL upgrade ends at
        the ONE intended head for the integration candidate, and the
        database's alembic_version equals it."""
        from alembic import command
        from alembic.script import ScriptDirectory
        from sqlalchemy import text

        from moneypulator.db.session import build_engine

        cfg = _alembic_config()
        cfg.attributes["db_url"] = pg_url
        command.upgrade(cfg, "head")

        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        assert heads == ["a7c94e2bd301"], (
            f"migration graph must have exactly one intended head, got {heads}"
        )
        engine = build_engine(pg_url)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version"))
            assert [row[0] for row in version] == ["a7c94e2bd301"]
        engine.dispose()

    def test_upgrade_from_previous_supported_schema_and_back(
        self, pg_url
    ):
        """Production path: a database at the Mission 03 head
        (f9897e0e42ab, the previous supported schema) upgrades to the
        current head and downgrades back safely, with no drift."""
        from alembic import command

        cfg = _alembic_config()
        cfg.attributes["db_url"] = pg_url
        command.downgrade(cfg, "f9897e0e42ab")   # back to Mission 03 head
        command.upgrade(cfg, "head")             # forward to current head
        command.check(cfg)                       # no drift after round trip


def _alembic_config():
    from pathlib import Path

    from alembic.config import Config

    root = Path(__file__).resolve().parents[1]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    # pg_url is bound by the caller through cfg.attributes
    return cfg


def _tiny_docx() -> bytes:
    import io

    from docx import Document

    document = Document()
    document.add_heading("Terms", level=1)
    document.add_paragraph("lot size 100000")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
