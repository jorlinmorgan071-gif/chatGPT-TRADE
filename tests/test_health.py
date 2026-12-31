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
