"""Rate limiting: token bucket per principal with 429 + Retry-After."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from moneypulator.app import create_app
from moneypulator.config import Settings

from .conftest import auth, make_user


@pytest.fixture()
def tight_app(tmp_path):
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/tight.db",
        secret_key="k",
        rate_limit_requests=3,
        rate_limit_window_seconds=60,
    )
    return create_app(settings)


class TestRateLimiting:
    def test_exceeding_limit_returns_429_with_retry_after(self, tight_app):
        user = make_user(tight_app, "burst_user")
        with TestClient(tight_app) as client:
            statuses = []
            for _ in range(5):
                response = client.get("/api/v1/auth/whoami", headers=auth(user))
                statuses.append(response.status_code)
            assert statuses[:3] == [200, 200, 200]
            assert statuses[3] == 429
            assert statuses[4] == 429

            blocked = client.get("/api/v1/auth/whoami", headers=auth(user))
            assert blocked.status_code == 429
            assert "Retry-After" in blocked.headers
            error = blocked.json()["error"]
            assert error["code"] == "rate_limited"
            assert error["details"]["retry_after_seconds"] > 0

    def test_liveness_exempt_from_rate_limit(self, tight_app):
        with TestClient(tight_app) as client:
            statuses = [client.get("/health/live").status_code for _ in range(6)]
        assert statuses == [200] * 6

    def test_buckets_are_per_credential(self, tight_app):
        first = make_user(tight_app, "first_user")
        second = make_user(tight_app, "second_user")
        with TestClient(tight_app) as client:
            for _ in range(3):
                client.get("/api/v1/auth/whoami", headers=auth(first))
            assert client.get("/api/v1/auth/whoami", headers=auth(first)).status_code == 429
            # A different principal has its own bucket.
            assert client.get("/api/v1/auth/whoami", headers=auth(second)).status_code == 200
