"""Shared fixtures: per-test SQLite database, app, client and seeded users."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.events.ambient import bind_session


@pytest.fixture()
def settings(tmp_path):
    return Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/platform.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=2.0,
        orchestrator_max_workers=3,
    )


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def session_factory(app):
    return app.state.session_factory


def make_user(app, username: str, role: str = "user") -> dict:
    """Seed a user + API key directly through the security service."""
    sf = app.state.session_factory
    sec = app.state.security
    with sf() as db:
        # Bind the ambient session: the service publishes USER_CREATED /
        # API_KEY_CREATED events that must join THIS transaction.
        with bind_session(db):
            user = sec.create_user(db, username=username, role=role)
            key, token = sec.create_api_key(db, user_id=user.id, label=f"{username}-key")
        db.commit()
        return {"user_id": user.id, "username": username, "role": role, "token": token}


def auth(user: dict) -> dict:
    return {"Authorization": f"Bearer {user['token']}"}


# --------------------------------------------------------------------------- #
# Zhimski trading-intelligence fixtures (deterministic contract metadata)
# --------------------------------------------------------------------------- #


def eurusd_spec(**overrides) -> dict:
    """Explicit EURUSD contract (nothing assumed; every field stated)."""
    spec = {
        "symbol": "EURUSD",
        "asset_class": "forex",
        "base": "EUR",
        "quote": "USD",
        "contract_size": "100000",
        "tick_size": "0.00001",
        "pip_size": "0.0001",
        "lot_step": "0.01",
        "min_volume": "0.01",
        "max_volume": "100",
        "price_precision": 5,
        "volume_precision": 2,
        "account_currency": "USD",
        "quote_to_account_rate": None,
    }
    spec.update(overrides)
    return spec


def usdjpy_spec(**overrides) -> dict:
    """Explicit USDJPY contract with a JPY->USD conversion rate."""
    spec = {
        "symbol": "USDJPY",
        "asset_class": "forex",
        "base": "USD",
        "quote": "JPY",
        "contract_size": "100000",
        "tick_size": "0.001",
        "pip_size": "0.01",
        "lot_step": "0.01",
        "min_volume": "0.01",
        "max_volume": "100",
        "price_precision": 3,
        "volume_precision": 2,
        "account_currency": "USD",
        "quote_to_account_rate": "0.006451612903225806",  # 1/155 JPY->USD
    }
    spec.update(overrides)
    return spec


@pytest.fixture()
def admin(app):
    return make_user(app, "test_admin", role="admin")


@pytest.fixture()
def alice(app):
    return make_user(app, "alice")


@pytest.fixture()
def bob(app):
    return make_user(app, "bob")
