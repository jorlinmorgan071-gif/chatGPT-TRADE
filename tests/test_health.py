"""Health endpoints: honest liveness/readiness with degraded states."""

from __future__ import annotations

from moneypulator.app import create_app
from moneypulator.config import Settings


class TestHealth:
    def test_liveness_is_always_up(self, client):
        response = client.get("/health/live")
        assert response.status_code == 200
        assert response.json()["status"] == "alive"

    def test_readiness_reports_components(self, client):
        response = client.get("/health/ready")
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] in {"ready", "degraded"}
        names = {c["name"] for c in payload["components"]}
        assert {"database", "auth", "market_data", "real_trading"} <= names

    def test_database_operational(self, client):
        payload = client.get("/health/ready").json()
        database = next(c for c in payload["components"] if c["name"] == "database")
        assert database["status"] == "operational"

    def test_mission_queue_reports_observable_worker_activity(
        self, client, alice, session_factory
    ):
        """Mission 06 operational truth: the queue reports OBSERVED
        worker facts (active leases, last completed job) and never
        claims a deployment. Idle -> active lease -> completed, each
        state visible in the health detail."""
        from moneypulator.worker import queue

        def queue_detail() -> str:
            payload = client.get("/health/ready").json()
            return next(
                c["detail"] for c in payload["components"]
                if c["name"] == "mission_queue"
            )

        # Idle: no activity observed, and no deployment claim.
        assert "no worker activity observed" in queue_detail()
        assert "DEPLOYED" in queue_detail()

        # A claimed job with a live lease IS observable activity.
        job = client.post(
            "/api/v1/mission-jobs", headers={
                "Authorization": f"Bearer {alice['token']}"
            },
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1+1"]}},
        ).json()
        claimed = queue.claim_next(
            session_factory, worker_id="health-probe-worker", lease_seconds=60
        )
        assert claimed is not None and claimed.id == job["job_id"]
        detail = queue_detail()
        assert "worker activity observed" in detail
        assert "1 active lease" in detail

        # Completing the job leaves the observable last-completed fact.
        queue.complete(
            session_factory, job_id=job["job_id"],
            worker_id="health-probe-worker", status="succeeded",
        )
        detail = queue_detail()
        assert "last completed job at" in detail
        assert "no worker activity observed" not in detail

    def test_market_data_unconfigured_by_default(self, client):
        payload = client.get("/health/ready").json()
        market = next(c for c in payload["components"] if c["name"] == "market_data")
        assert market["status"] == "unconfigured"

    def test_real_trading_disabled_by_default(self, client):
        payload = client.get("/health/ready").json()
        trading = next(c for c in payload["components"] if c["name"] == "real_trading")
        assert trading["status"] == "disabled"

    def test_ephemeral_secret_reports_degraded_auth(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/degraded.db",
            secret_key="",  # forces ephemeral key
        )
        app = create_app(settings)
        from fastapi.testclient import TestClient

        with TestClient(app) as c:
            payload = c.get("/health/ready").json()
            auth_component = next(
                comp for comp in payload["components"] if comp["name"] == "auth"
            )
            assert auth_component["status"] == "degraded"

    def test_broken_database_reports_not_ready_503(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url="sqlite:////nonexistent-dir/no-db.db",
            run_migrations=False,
            secret_key="k",
        )
        app = create_app(settings)
        from fastapi.testclient import TestClient

        with TestClient(app) as c:
            response = c.get("/health/ready")
            assert response.status_code == 503
            payload = response.json()
            assert payload["status"] == "not_ready"
            database = next(c2 for c2 in payload["components"] if c2["name"] == "database")
            assert database["status"] == "unavailable"
