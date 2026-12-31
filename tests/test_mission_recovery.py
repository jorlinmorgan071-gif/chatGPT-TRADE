"""Mission recovery & hardening (Eurelia, Mission 04).

Failure/restart coverage for the autonomous demo missions, each scenario
run end-to-end against the real worker queue, tools and guardian:

- provider disconnect mid-mission: the tick pauses the mission with the
  precise provider error, then resumes and fully recovers after the
  provider returns;
- provider rate limit (HTTP 429) is distinguished in the pause reason;
- stale reference price: the guardian refuses the market order with the
  exact limit/reason while the mission stays running and reschedules;
- host sleep: a due-but-unclaimed job is reported OVERDUE, and the wake
  (worker claiming it after the sleep) executes it - durability;
- worker heartbeat reconciliation: an executing job's lease (= the
  heartbeat) is surfaced with fresh/expired wording, never guessed;
- risk limits are user-scoped and every change is VERSIONED (audit
  before/after trail);
- the mission view's reconciliation block (state reason, last successful
  tick, tick counters) is always exact.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import AuditEvent, DemoMissionEventRow, MissionJob

from .conftest import make_user
from .test_mission_advance import _candles_to_klines, make_stub_server, window_base_ms
from .test_mission_runner import (
    create_account,
    create_and_start,
    invoke,
    queued_jobs,
    seed_market,
)

HOUR = 3_600_000


@pytest.fixture()
def runner_app(tmp_path):
    """Same wiring as the mission-runner tests: stub Binance REST routes,
    paper venue, durable worker queue."""
    routes: dict = {}
    server, base_url = make_stub_server(routes)
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/recovery.db",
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


def mission_get(client, user, mission_id: str) -> dict:
    return invoke(client, user, "demo.mission.get",
                  {"mission_id": mission_id}).json()["output"]


def seed_market_shifted(routes, count: int = 100, shift_hours: int = 0) -> None:
    """Seed a klines window shifted into the past (stale reference data)."""
    base_ms = window_base_ms(count) - shift_hours * HOUR
    closes = []
    level = 100.0
    for _ in range(10):
        for j in range(10):
            closes.append(level + j * 0.4 if j < 6 else level + 2.4 - (j - 5) * 0.3)
        level += 1.2
    rows = _candles_to_klines(closes[:count], base_ms)
    routes[f"/api/v3/klines?symbol=BTCUSDT&interval=1h&limit={count}"] = (200, rows, None)


def make_worker(client, worker_id: str):
    from moneypulator.worker.runner import MissionWorker

    app = client.app
    return MissionWorker(
        settings=app.state.settings,
        session_factory=app.state.session_factory,
        orchestrator=app.state.orchestrator,
        worker_id=worker_id,
    )


class TestProviderFailure:
    def test_disconnect_pauses_precisely_then_resume_recovers(self, runner_app):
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

        # Healthy tick 1 through the full worker pipeline.
        assert make_worker(client, "w1").run_once() is True

        # The provider "disconnects": server error on the klines route.
        klines_key = "/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"
        routes[klines_key] = (500, {"code": 0, "msg": "upstream unavailable"}, None)
        failed = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        reason = failed.get("paused_reason") or ""
        assert "market data fetch failed" in reason
        assert "HTTP 500" in reason

        # The mission is paused with the exact reason, and it is visible
        # in the reconciliation block of mission.get.
        view = mission_get(client, alice, mission["id"])
        assert view["state"] == "paused"
        assert "market data fetch failed" in (view["state_reason"] or "")
        assert "market data fetch failed" in (
            view["runner"]["reconciliation"]["state_reason"] or ""
        )
        # Ops response: pause the queue side too (cancels the queued tick).
        invoke(client, alice, "demo.mission.pause", {"mission_id": mission["id"]})

        # Provider returns; the mission resumes and the SAME tick now
        # fetches successfully (idempotent duplicate - honest recovery).
        seed_market(routes)
        resumed = invoke(client, alice, "demo.mission.resume",
                          {"mission_id": mission["id"]}).json()["output"]
        assert resumed["state"] == "running"
        again = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        assert again.get("duplicate") is True  # fetch worked, tick already recorded
        assert "paused_reason" not in again

        # A FRESH mission on the recovered provider runs the full pipeline.
        mission_b = create_and_start(client, alice, account["id"])
        fresh = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission_b["id"]}).json()["output"]
        assert fresh.get("tick_id") is not None
        assert "paused_reason" not in fresh
        assert fresh.get("duplicate") is False

    def test_rate_limit_pause_names_the_rate_limit(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        klines_key = "/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=100"
        routes[klines_key] = (429, {"code": 429, "msg": "too many requests"}, None)
        failed = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        reason = failed.get("paused_reason") or ""
        assert "market data fetch failed" in reason
        assert "rate limited" in reason
        view = mission_get(client, alice, mission["id"])
        assert view["state"] == "paused"
        assert "rate limited" in (view["state_reason"] or "")

    def test_stale_reference_refuses_market_order_with_exact_limit(
        self, runner_app
    ):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        # The whole provider window is 6 hours old: the latest reference
        # price is far outside the 1h timeframe window (3600s + 120s).
        seed_market_shifted(routes, shift_hours=6)

        result = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        skipped = result.get("skipped_reason") or ""
        assert "stale_market_data" in skipped
        assert "old" in skipped

        # The mission stays running (a refused order is an honest outcome,
        # not a failure) and the exact refusal is journalled.
        with client.app.state.session_factory() as db:
            checks = list(db.scalars(
                select(DemoMissionEventRow).where(
                    DemoMissionEventRow.mission_id == mission["id"],
                    DemoMissionEventRow.kind == "risk_check",
                )
            ))
            assert checks and checks[-1].payload["allowed"] is False
            assert checks[-1].payload["limit"] == "stale_market_data"
        view = mission_get(client, alice, mission["id"])
        assert view["state"] == "running"
        # the refused tick still scheduled the next one (data-driven)
        with client.app.state.session_factory() as db:
            assert queued_jobs(db, mission["id"])


class TestSkippedOutcomes:
    def test_refused_order_tick_still_schedules_the_next_tick(self, runner_app):
        # Regression (Mission 04 hardening): with the default conservative
        # limits the guardian refuses the order - the mission must KEEP
        # its cadence instead of silently stalling while still "running".
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        app = client.app
        with app.state.session_factory() as db:
            first = queued_jobs(db, mission["id"])[0]
            first_id = first.id

        result = invoke(client, alice, "demo.mission.tick",
                       {"mission_id": mission["id"]}).json()["output"]
        assert result.get("tick_id") is not None  # the tick really ran

        from moneypulator.common import utcnow

        with app.state.session_factory() as db:
            later = [
                job for job in queued_jobs(db, mission["id"])
                if job.id != first_id
            ]
            assert later, "no continuation job scheduled after the tick"
            assert later[0].next_run_at > utcnow()  # future: cadence continues
        view = mission_get(client, alice, mission["id"])
        assert view["state"] == "running"
        assert view["runner"]["reconciliation"]["state_reason"] in (None, "started by user")


class TestHostSleep:
    def test_overdue_job_executes_on_wake_and_reconciles(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        app = client.app

        # The host "sleeps" 5 minutes BEFORE any worker claims the tick.
        with app.state.session_factory() as db:
            jobs = queued_jobs(db, mission["id"])
            assert len(jobs) == 1
            jobs[0].next_run_at -= timedelta(seconds=300)
            db.commit()

        view = mission_get(client, alice, mission["id"])
        runner = view["runner"]
        assert runner["overdue"] is True
        assert runner["overdue_seconds"] >= 180
        assert "not claimed" in runner["reconciliation"]["worker_heartbeat"]

        # Wake: the worker claims the due job and executes it.
        assert make_worker(client, "wake-worker").run_once() is True
        with app.state.session_factory() as db:
            row = queued_jobs(db, mission["id"])
            done = db.scalars(
                select(MissionJob).where(MissionJob.workflow == "demo_mission_tick")
            ).first()
            assert done.status == "succeeded"
            ticks = list(db.scalars(
                select(DemoMissionEventRow).where(
                    DemoMissionEventRow.mission_id == mission["id"],
                    DemoMissionEventRow.kind == "tick",
                )
            ))
            assert len(ticks) == 1
            next_job = row
            assert next_job and next_job[0].next_run_at is not None

        # Reconciliation after the wake: last successful tick recorded,
        # no overdue flag, exact state reason empty (nothing hidden).
        view = mission_get(client, alice, mission["id"])
        recon = view["runner"]["reconciliation"]
        assert recon["last_successful_tick"] is not None
        assert recon["ticks_recorded"] == 1
        assert recon["last_tick_id"] is not None
        assert recon["state_reason"] in (None, "started by user")
        assert view["runner"]["overdue"] is False


class TestWorkerHeartbeat:
    def test_lease_heartbeat_is_surfaced_exactly(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        app = client.app

        # A worker is mid-execution: the queued job is claimed with a
        # fresh lease (the heartbeat thread renews it while it runs).
        with app.state.session_factory() as db:
            jobs = queued_jobs(db, mission["id"])
            assert len(jobs) == 1
            jobs[0].status = "running"
            jobs[0].leased_by = "live-worker"
            jobs[0].lease_expires_at = None
            from moneypulator.common import utcnow

            jobs[0].lease_expires_at = utcnow() + timedelta(seconds=30)
            db.commit()

        view = mission_get(client, alice, mission["id"])
        recon = view["runner"]["reconciliation"]
        assert recon["executing"]["worker"] == "live-worker"
        assert recon["executing"]["lease_remaining_seconds"] > 0
        assert "lease is fresh" in recon["worker_heartbeat"]

        # The worker dies: the lease expires, the heartbeat stops. The
        # view must say exactly that (recovery is lease requeue, never
        # a guess that the worker is alive).
        with app.state.session_factory() as db:
            row = db.scalars(
                select(MissionJob).where(
                    MissionJob.workflow == "demo_mission_tick",
                    MissionJob.status == "running",
                )
            ).first()
            row.lease_expires_at = utcnow() - timedelta(seconds=10)
            db.commit()
        view = mission_get(client, alice, mission["id"])
        recon = view["runner"]["reconciliation"]
        assert recon["executing"]["lease_remaining_seconds"] < 0
        assert "stopped heartbeating" in recon["worker_heartbeat"]

    def test_unclaimed_job_has_no_heartbeat_claim(self, runner_app):
        client, routes = runner_app
        alice = make_user(client.app, "alice")
        account = create_account(client, alice)
        mission = create_and_start(client, alice, account["id"])
        seed_market(routes)
        view = mission_get(client, alice, mission["id"])
        recon = view["runner"]["reconciliation"]
        assert recon["executing"]["job_id"] is None
        assert "not claimed" in recon["worker_heartbeat"]


class TestRiskLimitsVersioning:
    def test_limit_changes_are_versioned_and_user_scoped(self, runner_app):
        client, _routes = runner_app
        app = client.app
        alice = make_user(app, "alice")
        bob = make_user(app, "bob")

        # First change: from the conservative default.
        first = invoke(client, alice, "risk.limits.set",
                       {"max_position_value": 1000.0}).json()["output"]
        change = first["change"]
        assert change["changed"] == ["max_position_value"]
        assert change["before"]["max_position_value"] == 5000
        assert change["after"]["max_position_value"] == 1000

        # Second change: from the value the first change set.
        second = invoke(client, alice, "risk.limits.set",
                       {"max_position_value": 2000.0}).json()["output"]
        assert second["change"]["before"]["max_position_value"] == 1000
        assert second["change"]["after"]["max_position_value"] == 2000

        # Limits are user-scoped: bob still has the conservative default.
        bob_view = invoke(client, bob, "risk.limits.get", {}).json()["output"]
        assert bob_view["max_position_value"] == 5000

        # Every change left a versioned audit row (before/after + actor).
        with app.state.session_factory() as db:
            audits = list(db.scalars(
                select(AuditEvent).where(AuditEvent.action == "risk.limits.set")
            ))
            alice_audits = [
                row for row in audits if row.actor_user_id == alice["user_id"]
            ]
            assert len(alice_audits) == 2
            details = alice_audits[0].details or {}
            assert details["changed"] == ["max_position_value"]
            assert details["before"]["max_position_value"] == 5000
            assert details["after"]["max_position_value"] == 1000

        # Emergency stop is a versioned, audited state change too.
        invoke(client, alice, "risk.emergency_stop",
               {"activate": True, "reason": "test halt"})
        with app.state.session_factory() as db:
            stops = list(db.scalars(
                select(AuditEvent).where(
                    AuditEvent.action == "risk.emergency_stop.set"
                )
            ))
            assert stops and stops[-1].actor_user_id == alice["user_id"]
            assert stops[-1].reason == "test halt"
