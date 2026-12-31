"""CORS behaviour: strictly opt-in, honest when off, correct when on.

MORGÆN addition: browsers running the workstation from a different origin
need CORS. The default remains OFF (no middleware, byte-identical
behaviour to the pre-CORS platform); operators enable it with
``MONEYPULATOR_CORS_ORIGINS``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from moneypulator.app import create_app
from moneypulator.config import Settings


def _settings(tmp_path, cors: str) -> Settings:
    return Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/platform.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        cors_origins=cors,
    )


def test_cors_off_by_default(tmp_path):
    """No configured origins ⇒ no CORS headers on any response."""
    app = create_app(_settings(tmp_path, ""))
    with TestClient(app) as client:
        response = client.get(
            "/health/live", headers={"Origin": "https://elsewhere.example"}
        )
        assert response.status_code == 200
        assert "access-control-allow-origin" not in response.headers


def test_cors_settings_parse(tmp_path):
    settings = _settings(tmp_path, "https://a.example, https://b.example,, https://a.example")
    assert settings.cors_origin_list == ["https://a.example", "https://b.example"]
    assert settings.summary()["cors_origins"] == 2


@pytest.fixture()
def cors_client(tmp_path):
    app = create_app(_settings(tmp_path, "https://workstation.example"))
    with TestClient(app) as client:
        yield client


class TestCorsEnabled:
    def test_preflight_from_allowed_origin(self, cors_client):
        response = cors_client.options(
            "/api/v1/conversations",
            headers={
                "Origin": "https://workstation.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization, content-type",
            },
        )
        assert response.status_code == 200
        assert (
            response.headers["access-control-allow-origin"]
            == "https://workstation.example"
        )
        assert "POST" in response.headers["access-control-allow-methods"]
        # Credentials stay off: Starlette omits the header entirely rather
        # than sending "false" — its absence is the honest signal.
        assert "access-control-allow-credentials" not in response.headers

    def test_preflight_from_other_origin_is_refused(self, cors_client):
        response = cors_client.options(
            "/api/v1/conversations",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        # Starlette answers disallowed preflights with 400 and no allow header.
        assert response.status_code == 400
        assert "access-control-allow-origin" not in response.headers

    def test_actual_request_carries_allow_origin(self, cors_client):
        response = cors_client.get(
            "/api/v1/conversations", headers={"Origin": "https://workstation.example"}
        )
        # 401: unauthenticated — but the CORS header must still be present.
        assert response.status_code == 401
        assert (
            response.headers["access-control-allow-origin"]
            == "https://workstation.example"
        )

    def test_health_endpoints_are_proxied_or_same_origin_untouched(
        self, cors_client
    ):
        response = cors_client.get(
            "/health/live", headers={"Origin": "https://workstation.example"}
        )
        assert response.status_code == 200
        assert (
            response.headers["access-control-allow-origin"]
            == "https://workstation.example"
        )
