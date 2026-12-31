"""Mission worker: durable queue semantics, execution, recovery, isolation.

Covers the Mission 03 section 4 requirements with real per-test databases
created by the actual Alembic migrations:

- idempotent duplicate enqueue,
- exactly-once claim under CONCURRENT claimers (threads + separate
  sessions, the SQLite single-writer path),
- full enqueue -> worker -> poll lifecycle with a real mission record,
- infrastructure-failure retry/backoff and the terminal dead-letter,
- crash simulation -> expired-lease recovery -> re-execution,
- heartbeat lease extension while a job runs,
- cancel semantics (queued yes, running no),
- permission enforcement and cross-user isolation,
- honest queue depth in readiness.
"""

from __future__ import annotations

import threading
import time
from datetime import timedelta

from moneypulator.common import utcnow
from moneypulator.config import Settings
from moneypulator.db.models import Mission, MissionJob
from moneypulator.worker import queue
from moneypulator.worker.runner import MissionWorker

from .conftest import auth, make_user

RESEARCH_INPUT = {"question": "worker test", "expressions": ["2+3*4"]}


def worker_settings(tmp_path, **overrides) -> Settings:
    base = dict(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/worker.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        worker_poll_interval_seconds=0.01,
        worker_lease_seconds=60.0,
        worker_max_attempts=3,
        worker_backoff_base_seconds=0.05,
    )
    base.update(overrides)
    return Settings(**base)


def enqueue_job(client, user, **overrides) -> dict:
    body = {
        "workflow": "research_question",
        "input": RESEARCH_INPUT,
        "idempotency_key": "k1",
    }
    body.update(overrides)
    response = client.post("/api/v1/mission-jobs", headers=auth(user), json=body)
    assert response.status_code == 202, response.text
    return response.json()


def poll_job(client, user, job_id: str) -> dict:
    response = client.get(f"/api/v1/mission-jobs/{job_id}", headers=auth(user))
    assert response.status_code == 200, response.text
    return response.json()


class TestEnqueue:
    def test_enqueue_is_non_blocking_and_queued(self, client, alice):
        job = enqueue_job(client, alice, idempotency_key="k-unique")
        assert job["status"] == "queued"
        assert job["job_id"].startswith("mjb_")
        assert job["mission_id"] is None
        assert job["attempts"] == 0

    def test_duplicate_enqueue_is_idempotent(self, client, alice):
        first = enqueue_job(client, alice, idempotency_key="same-key")
        second = enqueue_job(client, alice, idempotency_key="same-key")
        assert first["job_id"] == second["job_id"]

    def test_idempotency_scoped_per_user(self, client, alice, bob):
        alice_job = enqueue_job(client, alice, idempotency_key="shared")
        bob_job = enqueue_job(client, bob, idempotency_key="shared")
        assert alice_job["job_id"] != bob_job["job_id"]

    def test_invalid_workflow_rejected_at_enqueue(self, client, alice):
        response = client.post(
            "/api/v1/mission-jobs", headers=auth(alice),
            json={"workflow": "nonexistent", "input": {}, "idempotency_key": "x"},
        )
        assert response.status_code == 404

    def test_invalid_input_rejected_at_enqueue(self, client, alice):
        response = client.post(
            "/api/v1/mission-jobs", headers=auth(alice),
            json={
                "workflow": "research_question",
                "input": {"question": "q", "expressions": []},
                "idempotency_key": "x",
            },
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_failed"

    def test_enqueue_requires_permission(self, client, admin, alice):
        created = client.post(
            "/api/v1/auth/api-keys", headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "no-missions",
                  "scopes": ["memory:read"]},
        ).json()
        response = client.post(
            "/api/v1/mission-jobs",
            headers={"Authorization": f"Bearer {created['token']}"},
            json={"workflow": "research_question", "input": RESEARCH_INPUT},
        )
        assert response.status_code == 403


class TestExecutionLifecycle:
    def test_worker_executes_job_end_to_end(self, session_factory, client, alice):
        job = enqueue_job(client, alice, idempotency_key=None)

        worker = MissionWorker(
            settings=client.app.state.settings,
            session_factory=session_factory,
            orchestrator=client.app.state.orchestrator,
            worker_id="test-worker-1",
        )
        assert worker.run_once() is True
        # Queue empty afterwards.
        assert worker.run_once() is False

        polled = poll_job(client, alice, job["job_id"])
        assert polled["status"] == "succeeded"
        assert polled["attempts"] == 0
        assert polled["mission_id"] is not None
        assert polled["mission"]["status"] == "succeeded"
        assert polled["mission"]["summary"]["answers"]["2+3*4"] == 14.0

        with session_factory() as db:
            mission = db.get(Mission, polled["mission_id"])
            assert mission is not None
            assert mission.requested_by_user_id == alice["user_id"]

    def test_failed_mission_completes_job_without_retry(
        self, session_factory, client, alice
    ):
        """A workflow that RAN but failed is terminal - deterministic
        computation would fail identically on retry."""
        response = client.post(
            "/api/v1/mission-jobs", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1/0"]},
                  "idempotency_key": None},
        ).json()
        worker = MissionWorker(
            settings=client.app.state.settings,
            session_factory=session_factory,
            orchestrator=client.app.state.orchestrator,
            worker_id="test-worker-2",
        )
        worker.run_once()

        polled = poll_job(client, alice, response["job_id"])
        assert polled["status"] == "failed"
        assert polled["failure"]["code"] == "mission_failed"
        assert polled["attempts"] == 0  # NOT retried

    def test_jobs_listing_shows_own_jobs_only(self, client, alice, bob):
        enqueue_job(client, alice, idempotency_key=None)
        enqueue_job(client, bob, idempotency_key=None)
        listing = client.get("/api/v1/mission-jobs", headers=auth(alice)).json()
        assert len(listing["items"]) == 1
        assert listing["items"][0]["workflow"] == "research_question"


class TestConcurrentClaim:
    def test_two_workers_never_claim_the_same_job(self, tmp_path):
        """Exactly-once claim under real concurrency: N jobs, N threads
        with separate sessions claiming in parallel."""
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app

        settings = worker_settings(tmp_path)
        app = create_app(settings)
        with TestClient(app) as client:
            user = make_user(app, "race_user")
            for i in range(8):
                response = client.post(
                    "/api/v1/mission-jobs", headers=auth(user),
                    json={"workflow": "research_question", "input": RESEARCH_INPUT,
                          "idempotency_key": f"race-{i}"},
                )
                assert response.status_code == 202

            claimed: list[str] = []
            claimed_lock = threading.Lock()

            def claimer(worker_id: str) -> None:
                while True:
                    job = queue.claim_next(
                        app.state.session_factory,
                        worker_id=worker_id,
                        lease_seconds=60.0,
                    )
                    if job is None:
                        return
                    with claimed_lock:
                        claimed.append(job.id)

            threads = [
                threading.Thread(target=claimer, args=(f"worker-{i}",))
                for i in range(4)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            assert len(claimed) == 8
            assert len(set(claimed)) == 8  # no job claimed twice


class TestRetryAndDeadLetter:
    def test_infrastructure_failure_retries_with_backoff_then_dead_letters(
        self, tmp_path
    ):
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app

        settings = worker_settings(
            tmp_path,
            # Generous backoff so the "not claimable YET" assertion below
            # cannot lose a race against a loaded test machine (the test
            # fast-forwards next_run_at explicitly afterwards, so the
            # larger window does not lengthen the test).
            worker_backoff_base_seconds=2.0,
        )
        app = create_app(settings)

        class ExplodingOrchestrator:
            def __init__(self) -> None:
                self.calls = 0

            def run(self, workflow, raw_input, principal):
                self.calls += 1
                raise RuntimeError("database exploded")

        exploding = ExplodingOrchestrator()

        with TestClient(app) as client:
            user = make_user(app, "retry_user")
            job = client.post(
                "/api/v1/mission-jobs", headers=auth(user),
                json={"workflow": "research_question", "input": RESEARCH_INPUT,
                      "idempotency_key": None, "max_attempts": 2},
            ).json()

            worker = MissionWorker(
                settings=settings,
                session_factory=app.state.session_factory,
                orchestrator=exploding,
                worker_id="retry-worker",
            )
            # First failure: requeued with backoff.
            worker.run_once()
            polled = poll_job(client, user, job["job_id"])
            assert polled["status"] == "queued"
            assert polled["attempts"] == 1
            assert polled["failure"]["code"] == "execution_error"
            # Backoff: next_run_at is in the future - claim finds nothing yet.
            assert queue.claim_next(
                app.state.session_factory, worker_id="other",
                lease_seconds=60.0,
            ) is None
            # After the backoff elapses it is claimable again.
            with app.state.session_factory() as db:
                row = db.get(MissionJob, job["job_id"])
                row.next_run_at = utcnow() - timedelta(seconds=1)
                db.commit()

            # Second failure: attempts reached max -> dead letter.
            worker.run_once()
            polled = poll_job(client, user, job["job_id"])
            assert polled["status"] == "dead"
            assert polled["attempts"] == 2
            assert exploding.calls == 2
            # Dead jobs are never claimed again.
            assert queue.claim_next(
                app.state.session_factory, worker_id="other",
                lease_seconds=60.0,
            ) is None


class TestCrashRecovery:
    def test_expired_lease_is_requeued_and_retried(self, tmp_path):
        """Crash simulation: worker claims a job then 'dies' (no completion).
        After the lease expires, recovery requeues it and a new worker
        executes it successfully. The lease window (1s) leaves comfortable
        headroom for the not-yet-expired assertions under full-suite load."""
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app

        settings = worker_settings(tmp_path, worker_lease_seconds=1.0)
        app = create_app(settings)

        with TestClient(app) as client:
            user = make_user(app, "crash_user")
            job = client.post(
                "/api/v1/mission-jobs", headers=auth(user),
                json={"workflow": "research_question", "input": RESEARCH_INPUT,
                      "idempotency_key": None, "max_attempts": 3},
            ).json()

            # Worker 1 claims and 'crashes' without completing.
            claimed = queue.claim_next(
                app.state.session_factory, worker_id="doomed-worker",
                lease_seconds=1.0,
            )
            assert claimed is not None
            assert claimed.id == job["job_id"]
            # Mid-flight the job is running and held.
            held = poll_job(client, user, job["job_id"])
            assert held["status"] == "running"

            # Before lease expiry: no recovery, other worker cannot claim.
            assert queue.recover_expired_leases(app.state.session_factory) == 0
            assert queue.claim_next(
                app.state.session_factory, worker_id="other-worker",
                lease_seconds=60.0,
            ) is None

            # Lease expires; recovery requeues with attempt consumed.
            time.sleep(1.1)
            assert queue.recover_expired_leases(app.state.session_factory) == 1
            polled = poll_job(client, user, job["job_id"])
            assert polled["status"] == "queued"
            assert polled["attempts"] == 1
            assert polled["failure"]["code"] == "lease_expired"

            # A fresh worker executes it to completion.
            worker = MissionWorker(
                settings=settings,
                session_factory=app.state.session_factory,
                orchestrator=app.state.orchestrator,
                worker_id="fresh-worker",
            )
            assert worker.run_once() is True
            polled = poll_job(client, user, job["job_id"])
            assert polled["status"] == "succeeded"
            assert polled["mission"]["summary"]["answers"]["2+3*4"] == 14.0

    def test_heartbeat_extends_lease_for_long_jobs(self, tmp_path):
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app

        settings = worker_settings(tmp_path, worker_lease_seconds=0.6)
        app = create_app(settings)

        release = threading.Event()
        lease_observed: list = []
        job_id_holder: dict = {}

        class SlowOrchestrator:
            def run(self, workflow, raw_input, principal):
                from moneypulator.orchestration.models import (
                    MissionRecord,
                    MissionStatus,
                )

                # Record the lease as set at claim time, then simulate a
                # long mission while the heartbeat thread extends it.
                with app.state.session_factory() as db:
                    row = db.get(MissionJob, job_id_holder["id"])
                    lease_observed.append(row.lease_expires_at)
                release.wait(timeout=5)
                return MissionRecord(
                    mission_id="msn_heartbeated", workflow=workflow,
                    status=MissionStatus.SUCCEEDED, requested_by=principal.user_id,
                )

        with TestClient(app) as client:
            user = make_user(app, "hb_user")
            job = client.post(
                "/api/v1/mission-jobs", headers=auth(user),
                json={"workflow": "research_question", "input": RESEARCH_INPUT,
                      "idempotency_key": None},
            ).json()
            job_id_holder["id"] = job["job_id"]

            worker = MissionWorker(
                settings=settings,
                session_factory=app.state.session_factory,
                orchestrator=SlowOrchestrator(),
                worker_id="hb-worker",
            )
            thread = threading.Thread(target=worker.run_once, daemon=True)
            thread.start()
            # Deterministic heartbeat proof: after several beats the
            # lease must sit clearly PAST its claim-time value (this does
            # not depend on expiry timing, so it cannot race under load).
            time.sleep(0.45)
            with app.state.session_factory() as db:
                row = db.get(MissionJob, job["job_id"])
                extended_lease = row.lease_expires_at
            assert lease_observed and lease_observed[0] is not None
            assert extended_lease is not None
            assert extended_lease > lease_observed[0], "heartbeat did not extend the lease"
            # Because it was extended, recovery finds nothing expired.
            assert queue.recover_expired_leases(app.state.session_factory) == 0
            release.set()
            thread.join(timeout=5)

            polled = poll_job(client, user, job["job_id"])
            assert polled["status"] == "succeeded"


class TestCancel:
    def test_queued_job_can_be_cancelled(self, client, alice):
        job = enqueue_job(client, alice, idempotency_key=None)
        response = client.post(
            f"/api/v1/mission-jobs/{job['job_id']}/cancel", headers=auth(alice)
        )
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"

    def test_running_job_cannot_be_cancelled(self, client, alice):
        job = enqueue_job(client, alice, idempotency_key=None)
        claimed = queue.claim_next(
            client.app.state.session_factory, worker_id="busy-worker",
            lease_seconds=60.0,
        )
        assert claimed is not None
        response = client.post(
            f"/api/v1/mission-jobs/{job['job_id']}/cancel", headers=auth(alice)
        )
        assert response.status_code == 409
        assert "cannot be cancelled" in response.json()["error"]["message"]

    def test_cancelled_idempotency_key_cannot_be_reused(self, client, alice):
        job = enqueue_job(client, alice, idempotency_key="dead-key")
        client.post(f"/api/v1/mission-jobs/{job['job_id']}/cancel", headers=auth(alice))
        response = client.post(
            "/api/v1/mission-jobs", headers=auth(alice),
            json={"workflow": "research_question", "input": RESEARCH_INPUT,
                  "idempotency_key": "dead-key"},
        )
        assert response.status_code == 409


class TestIsolationAndPermissions:
    def test_other_user_cannot_see_or_cancel_jobs(self, client, alice, bob):
        job = enqueue_job(client, alice, idempotency_key=None)
        assert client.get(
            f"/api/v1/mission-jobs/{job['job_id']}", headers=auth(bob)
        ).status_code == 404
        assert client.post(
            f"/api/v1/mission-jobs/{job['job_id']}/cancel", headers=auth(bob)
        ).status_code == 404
        listing = client.get("/api/v1/mission-jobs", headers=auth(bob)).json()
        assert listing["items"] == []

    def test_worker_refuses_inactive_owner(self, tmp_path):
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app
        from moneypulator.db.models import User

        settings = worker_settings(tmp_path)
        app = create_app(settings)
        with TestClient(app) as client:
            user = make_user(app, "soon_inactive")
            job = client.post(
                "/api/v1/mission-jobs", headers=auth(user),
                json={"workflow": "research_question", "input": RESEARCH_INPUT,
                      "idempotency_key": None},
            ).json()

            # Deactivate the user between enqueue and execution.
            with app.state.session_factory() as db:
                row = db.get(User, user["user_id"])
                row.is_active = False
                db.commit()

            worker = MissionWorker(
                settings=settings,
                session_factory=app.state.session_factory,
                orchestrator=app.state.orchestrator,
                worker_id="strict-worker",
            )
            worker.run_once()
            # The owner's own token is now correctly rejected (401) - the
            # security layer does its job - so assert the outcome directly.
            with app.state.session_factory() as db:
                row = db.get(MissionJob, job["job_id"])
                assert row.status == "failed"
                assert row.failure["code"] == "user_inactive"
                assert row.mission_id is None


class TestWorkerHealth:
    def test_readiness_reports_honest_queue_depth(self, client, alice):
        enqueue_job(client, alice, idempotency_key=None)
        payload = client.get("/health/ready").json()
        queue_component = next(
            c for c in payload["components"] if c["name"] == "mission_queue"
        )
        assert queue_component["status"] == "operational"
        assert "pending jobs: 1" in queue_component["detail"]
        assert "queued=1" in queue_component["detail"]

    def test_queue_depth_states(self, session_factory, client, alice):
        enqueue_job(client, alice, idempotency_key=None)
        depth = queue.queue_depth(session_factory)
        assert depth.get("queued") == 1


class TestGracefulShutdown:
    def test_stop_signal_finishes_current_job_then_exits(self, tmp_path):
        """SIGTERM semantics: a worker mid-job completes it, then exits 0."""
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app

        settings = worker_settings(tmp_path)
        app = create_app(settings)

        entered = threading.Event()
        finish = threading.Event()

        class PoliteOrchestrator:
            def run(self, workflow, raw_input, principal):
                from moneypulator.orchestration.models import (
                    MissionRecord,
                    MissionStatus,
                )

                entered.set()
                finish.wait(timeout=5)
                return MissionRecord(
                    mission_id="msn_polite", workflow=workflow,
                    status=MissionStatus.SUCCEEDED, requested_by=principal.user_id,
                )

        with TestClient(app) as client:
            user = make_user(app, "polite_user")
            job = client.post(
                "/api/v1/mission-jobs", headers=auth(user),
                json={"workflow": "research_question", "input": RESEARCH_INPUT,
                      "idempotency_key": None},
            ).json()

            worker = MissionWorker(
                settings=settings,
                session_factory=app.state.session_factory,
                orchestrator=PoliteOrchestrator(),
                worker_id="polite-worker",
            )
            exit_code: list[int] = []
            thread = threading.Thread(
                target=lambda: exit_code.append(worker.run_forever()), daemon=True
            )
            thread.start()
            assert entered.wait(timeout=5), "job did not start"
            worker.request_stop()  # graceful stop while a job is in flight
            finish.set()
            thread.join(timeout=5)
            assert exit_code == [0]
            polled = poll_job(client, user, job["job_id"])
            assert polled["status"] == "succeeded"
