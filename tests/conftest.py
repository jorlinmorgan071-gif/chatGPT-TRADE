"""Shared fixtures: per-test SQLite database, app, client and seeded users."""

from __future__ import annotations

from datetime import datetime, timedelta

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


def seg(a: float, b: float, steps: int) -> list[float]:
    """Linear close path from a to b (exclusive of a, inclusive of b)."""
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def candle_dicts(closes: list[float], *, wick: float = 0.05,
                 volumes: float | None = 100.0,
                 complete_last: bool = True) -> list[dict]:
    """Candle JSON payloads with midpoint opens (deterministic test paths)."""
    base = datetime(2024, 1, 1)
    out: list[dict] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 6)
        out.append({
            "opened_at": (base + timedelta(hours=i)).isoformat(),
            "open": opened,
            "high": round(max(opened, close) + wick, 6),
            "low": round(min(opened, close) - wick, 6),
            "close": close,
            "volume": volumes,
            "complete": complete_last or i < len(closes) - 1,
        })
        prev = close
    return out


UP_CLOSES = (
    seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
    + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
    + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
    + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
)


@pytest.fixture()
def admin(app):
    return make_user(app, "test_admin", role="admin")


@pytest.fixture()
def alice(app):
    return make_user(app, "alice")


@pytest.fixture()
def bob(app):
    return make_user(app, "bob")
