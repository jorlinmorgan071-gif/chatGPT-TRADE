"""Configuration validation and security invariants."""

from __future__ import annotations

import pytest

from moneypulator.config import REAL_TRADING_ACK_STRING, Settings


class TestSettings:
    def test_defaults_are_safe(self):
        s = Settings(secret_key="k")
        assert s.real_trading_enabled is False
        assert s.run_migrations is True
        assert s.market_data_configured is False
        assert s.secret_key_ephemeral is False

    def test_ephemeral_secret_key_in_development(self, monkeypatch):
        # Hermetic: CI exports MONEYPULATOR_SECRET_KEY, which would
        # otherwise leak into this bare Settings() and flip the assertion.
        monkeypatch.delenv("MONEYPULATOR_SECRET_KEY", raising=False)
        monkeypatch.delenv("MONEYPULATOR_ENVIRONMENT", raising=False)
        s = Settings(_env_file=None)
        assert s.secret_key != ""
        assert s.secret_key_ephemeral is True

    def test_production_requires_secret_key(self):
        with pytest.raises(ValueError, match="SECRET_KEY"):
            Settings(environment="production", secret_key="")

    def test_production_accepts_explicit_secret(self):
        s = Settings(environment="production", secret_key="a-real-secret")
        assert s.secret_key_ephemeral is False

    def test_real_trading_requires_acknowledgement(self):
        with pytest.raises(ValueError, match="REAL_TRADING_ACK"):
            Settings(secret_key="k", real_trading_enabled=True)

    def test_real_trading_ack_string_is_exact(self):
        with pytest.raises(ValueError):
            Settings(secret_key="k", real_trading_enabled=True, real_trading_ack="yes")
        s = Settings(
            secret_key="k",
            real_trading_enabled=True,
            real_trading_ack=REAL_TRADING_ACK_STRING,
        )
        assert s.real_trading_enabled is True

    def test_summary_never_contains_secrets(self):
        s = Settings(
            secret_key="super-secret-value",
            bootstrap_admin_token="bootstrap-secret",
            market_data_api_key="market-secret",
            database_url="postgresql://user:password@db host/x".replace(" ", ""),
        )
        text = str(s.summary())
        assert "super-secret-value" not in text
        assert "bootstrap-secret" not in text
        assert "market-secret" not in text
        assert "password" not in text

    def test_invalid_log_level_rejected(self):
        with pytest.raises(ValueError):
            Settings(secret_key="k", log_level="chatty")

    def test_invalid_port_rejected(self):
        with pytest.raises(ValueError):
            Settings(secret_key="k", port=99999)
