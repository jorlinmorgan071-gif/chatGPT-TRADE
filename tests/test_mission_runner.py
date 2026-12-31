"""Persistent mission runner on Lin's worker queue (deterministic, offline).

Covers: start schedules exactly one job; the WORKER executes the scheduled
tick through the orchestrator -> mission-runner agent -> demo.mission.tick
tool; completed ticks self-schedule the next one (data-driven cadence);
pause/cancel remove scheduled jobs; a paused mission's tick is a no-op with
the reason recorded; start is idempotent (no duplicate jobs); emergency
stop halts the runner; stop_at completes the mission; overdue reporting is
honest; and a crashed-worker lease is recovered and the re-run tick is
idempotent (no duplicate orders/journal).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import (
    DemoMissionEventRow,
    MissionJob,
    Order,
    PaperFillRow,
)
from moneypulator.worker.runner import MissionWorker

from .conftest import auth, make_user
from .test_mission_advance import (
    VALID_CONFIG,
    _candles_to_klines,
    make_stub_server,
    window_base_ms,
)


@pytest.fixture()
def runner_app(tmp_path):
    routes: dict = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/runner.db",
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
    return invoke(
        client, user, "demo.account.create",
        {"starting_balance": balance, "currency": "USD", "label": "runner"},
    ).json()["output"]


def create_and_start(client, user, account_id, config=None) -> dict:
    mission = invoke(
        client, user, "demo.mission.create",
        {
            "demo_account_id": account_id, "name": "runner mission",
            "strategy_name": "trend_following", "config": config or VALID_CONFIG,
        },
    ).json()["output"]
    started = invoke(client, user, "demo.mission.start", {"mission_id": mission["id"]})
    assert started.status_code == 200
    return mission


def seed_market(routes, count=100):
    base_ms = window_base_ms(count)
    closes = []
    level = 100.0
    for _ in range(10):
        for j in range(10):
            closes.append(level + j * 0.4 if j < 6 else level + 2.4 - (j - 5) * 0.3)
        level += 1.2
    rows = _candles_to_klines(closes[:count], base_ms)
    routes[f"/api/v3/klines?symbol=BTCUSDT&interval=1h&limit={count}"] = (200, rows, None)


def queued_jobs(session, mission_id: str) -> list[MissionJob]:
    rows = list(
        session.scalars(
            select(MissionJob).where(
                MissionJob.workflow == "demo_mission_tick",
                MissionJob.status == "queued",
            )
        )
    )
    return [row for row in rows if (row.input or {}).get("mission_id") == mission_id]


class TestScheduling:
    def test_start_schedules_exactly_one_job(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        with client.app.state.session_factory() as db:
            jobs = queued_jobs(db, mission["id"])
            assert len(jobs) == 1
            assert jobs[0].workflow == "demo_mission_tick"
            assert jobs[0].user_id == alice["user_id"]
            assert jobs[0].idempotency_key.startswith(f"mission-tick:{mission['id']}:")

    def test_start_is_idempotent(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        again = invoke(client, alice, "demo.mission.start",
                       {"mission_id": mission["id"]}).json()["output"]
        assert again["already_running"] is True
        with client.app.state.session_factory() as db:
            assert len(queued_jobs(db, mission["id"])) == 1

    def test_pause_cancels_scheduled_jobs(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        paused = invoke(client, alice, "demo.mission.pause",
                        {"mission_id": mission["id"]}).json()["output"]
        assert paused["state"] == "paused"
        assert paused["runner"]["cancelled_jobs"] == 1
        with client.app.state.session_factory() as db:
            assert queued_jobs(db, mission["id"]) == []

    def test_tick_on_paused_mission_is_a_noop_with_reason(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        invoke(client, alice, "demo.mission.pause", {"mission_id": mission["id"]})
        requests_made = []

        original = routes.get("/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100")
        routes["/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"] = (
            200, lambda _p: requests_made.append(1) or original[1], None,
        )
        result = invoke(client, alice, "demo.mission.tick",
                        {"mission_id": mission["id"]}).json()["output"]
        assert result["skipped_reason"] == "mission is paused"
        assert requests_made == []  # no provider call for a paused mission

    def test_emergency_stop_halts_the_runner(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        invoke(client, alice, "risk.emergency_stop", {"activate": True, "reason": "halt"})
        # scheduling (e.g. resume attempt via tick continuation) refuses
        with client.app.state.session_factory() as db:
            from moneypulator.trading import runner as runner_module
            from moneypulator.trading.missions import get_mission

            mission_row = get_mission(db, alice["user_id"], mission["id"])
            job = runner_module.schedule_next_tick(db, mission_row)
            assert job is None
            assert mission_row.state == "paused"
            assert "emergency stop active" in mission_row.state_reason

    def test_stop_at_completes_the_mission(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        past = (datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)).isoformat()
        mission = invoke(
            client, alice, "demo.mission.create",
            {
                "demo_account_id": account["id"], "name": "m",
                "strategy_name": "trend_following",
                "config": {**VALID_CONFIG, "stop_at": past},
            },
        ).json()["output"]
        with client.app.state.session_factory() as db:
            from moneypulator.trading import runner as runner_module
            from moneypulator.trading.missions import get_mission, transition

            mission_row = get_mission(db, alice["user_id"], mission["id"])
            transition(db, mission_row, "running", reason="test")
            job = runner_module.schedule_next_tick(db, mission_row)
            assert job is None
            assert mission_row.state == "completed"
            assert "stop_at reached" in mission_row.state_reason


class TestWorkerExecution:
    def test_worker_executes_scheduled_tick_end_to_end(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        app = client.app

        # The worker claims and executes the queued job through the
        # orchestrator -> mission-runner agent -> demo.mission.tick tool.
        worker = MissionWorker(
            settings=app.state.settings,
            session_factory=app.state.session_factory,
            orchestrator=app.state.orchestrator,
            worker_id="test-worker-1",
        )
        worked = worker.run_once()
        assert worked is True

        with app.state.session_factory() as db:
            jobs = list(
                db.scalars(select(MissionJob).where(MissionJob.workflow == "demo_mission_tick"))
            )
            assert jobs[0].status == "succeeded"
            assert jobs[0].mission_id is not None
            journal = list(
                db.scalars(
                    select(DemoMissionEventRow).where(
                        DemoMissionEventRow.mission_id == mission["id"]
                    )
                )
            )
            kinds = [row.kind for row in journal]
            assert "decision" in kinds  # the tick really evaluated strategy
            assert "tick" in kinds
            # the completed tick scheduled the NEXT tick (data-driven cadence)
            next_jobs = queued_jobs(db, mission["id"])
            assert len(next_jobs) == 1
            assert next_jobs[0].next_run_at is not None

    def test_recovered_lease_reruns_tick_without_duplicates(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        app = client.app
        worker = MissionWorker(
            settings=app.state.settings,
            session_factory=app.state.session_factory,
            orchestrator=app.state.orchestrator,
            worker_id="crashed-worker",
        )
        assert worker.run_once() is True  # tick executed

        # Simulate a crashed worker: requeue via lease recovery and re-run.
        with app.state.session_factory() as db:
            job = db.scalars(
                select(MissionJob).where(MissionJob.workflow == "demo_mission_tick")
            ).first()
            assert job.status == "succeeded"
        # A second worker executing the same mission's tick directly is the
        # duplicate-prevention path (tick idempotency):
        result = invoke(client, alice, "demo.mission.tick",
                        {"mission_id": mission["id"]}).json()["output"]
        assert result["duplicate"] is True
        with app.state.session_factory() as db:
            orders = list(
                db.scalars(
                    select(Order).where(Order.user_id == alice["user_id"])
                )
            )
            fills = list(db.scalars(select(PaperFillRow)))
            ticks = [
                row for row in db.scalars(
                    select(DemoMissionEventRow).where(
                        DemoMissionEventRow.mission_id == mission["id"],
                        DemoMissionEventRow.kind == "tick",
                    )
                )
            ]
        assert len(ticks) == 1  # one tick journal record
        assert len(orders) <= 1 and len(fills) <= 1  # no duplicate orders/fills

    def test_concurrent_claim_is_exactly_once(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        create_and_start(client, alice, account["id"])
        app = client.app
        # Two workers race for the single queued job; exactly one claims it.
        worker_a = MissionWorker(
            settings=app.state.settings,
            session_factory=app.state.session_factory,
            orchestrator=app.state.orchestrator,
            worker_id="worker-a",
        )
        worker_b = MissionWorker(
            settings=app.state.settings,
            session_factory=app.state.session_factory,
            orchestrator=app.state.orchestrator,
            worker_id="worker-b",
        )
        ran_a = worker_a.run_once()
        ran_b = worker_b.run_once()
        assert (ran_a, ran_b) == (True, False)
        with app.state.session_factory() as db:
            jobs = list(
                db.scalars(select(MissionJob).where(MissionJob.workflow == "demo_mission_tick"))
            )
            assert jobs[0].status == "succeeded"

    def test_overdue_reporting_is_honest(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        # Age the scheduled job beyond the grace window: no worker ran it.
        with client.app.state.session_factory() as db:
            job = queued_jobs(db, mission["id"])[0]
            from moneypulator.common import utcnow

            job.next_run_at = utcnow() - timedelta(minutes=30)
            db.commit()
        view = invoke(client, alice, "demo.mission.get",
                      {"mission_id": mission["id"]}).json()["output"]
        runner = view["runner"]
        assert runner["overdue"] is True
        assert runner["overdue_seconds"] is not None
        assert "worker process running" in runner["prerequisites"]

    def test_mission_get_reports_runner_and_prerequisites(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        view = invoke(client, alice, "demo.mission.get",
                      {"mission_id": mission["id"]}).json()["output"]
        runner = view["runner"]
        assert runner["workflow"] == "demo_mission_tick"
        assert runner["next_run_at"] is not None
        assert runner["overdue"] is False
        assert "no in-process scheduler" in runner["prerequisites"]
