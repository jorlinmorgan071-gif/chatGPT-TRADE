"""Environment configuration with validated security invariants.

All configuration is explicit, validated at startup and summarised without
leaking secret values.
"""

from __future__ import annotations

import secrets
from decimal import Decimal
from enum import StrEnum

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .common import mask_url_credentials

#: Exact acknowledgement string required to enable real-money trading.
REAL_TRADING_ACK_STRING = "REAL-TRADING-ENABLED-I-ACCEPT-RISK"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    PRODUCTION = "production"
    TEST = "test"


class Settings(BaseSettings):
    """Runtime settings, loaded from ``MONEYPULATOR_*`` environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="MONEYPULATOR_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Moneypulator"
    environment: Environment = Environment.DEVELOPMENT

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = Field(default="info", pattern=r"(?i)^(debug|info|warning|error)$")

    database_url: str = "sqlite:///./moneypulator.db"
    run_migrations: bool = True

    secret_key: str = Field(default="", repr=False)
    secret_key_ephemeral: bool = Field(default=False, repr=False, exclude=True)

    bootstrap_admin_token: str = Field(default="", repr=False)

    auth_required: bool = True

    rate_limit_requests: int = Field(default=240, ge=1)
    rate_limit_window_seconds: float = Field(default=60.0, gt=0)

    tool_timeout_seconds: float = Field(default=5.0, gt=0)
    orchestrator_max_workers: int = Field(default=4, ge=1, le=32)

    # Mission worker (durable async queue; see worker/ package).
    worker_id: str = ""              # empty -> generated at worker start
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0)
    worker_lease_seconds: float = Field(default=60.0, gt=0)
    worker_max_attempts: int = Field(default=3, ge=1, le=10)
    worker_backoff_base_seconds: float = Field(default=5.0, gt=0)

    # Cross-origin browser access. Empty (default) installs no CORS
    # middleware at all — behaviour is identical to before this setting
    # existed. Set a comma-separated list of exact origins (e.g.
    # "https://app.example.com") to allow a browser frontend served from a
    # different origin to call the API. Credentials/cookies are never
    # enabled; the API uses bearer tokens.
    cors_origins: str = ""

    # Market data - deliberately unconfigured by default. The platform never
    # fabricates market data; without a provider the market tools report
    # `unconfigured`.
    market_data_provider: str = ""
    market_data_api_key: str = Field(default="", repr=False)
    #: Optional REST base override for the provider (proxies/mirrors/tests).
    market_data_base_url: str = ""
    #: OANDA practice accountID for the account-scoped pricing endpoint
    #: (read-only market data; the LIVE environment is refused by the adapter).
    oanda_account_id: str = ""
    #: Rows kept per (provider, instrument, timeframe) in market_observations.
    market_observations_retention: int = Field(default=2000, ge=100, le=100_000)
    #: Comma-separated provider names tried (in order) when the primary
    #: provider fails. Only KEYLESS providers are valid candidates, and a
    #: candidate is only ever used when SEMANTICALLY compatible with the
    #: request (same quote type + intraday semantics + timeframe support):
    #: daily reference rates can never substitute intraday quotes.
    market_data_failover_providers: str = ""
    #: WebSocket stream base for the binance stream manager (testing/mirrors).
    market_stream_base_url: str = ""
    #: Stale timeout: a silent stream socket is force-reconnected after this.
    market_stream_stale_seconds: float = Field(default=90.0, gt=5.0)
    #: Bound for the stream persister/listener queues (backpressure: drops
    #: are counted and surfaced, never hidden).
    market_stream_queue_bound: int = Field(default=2000, ge=10, le=100_000)

    # Demo broker adapter (DEMO order routing only; real trading is forbidden
    # in this scope). No driver ships with this milestone: the seam honestly
    # reports unconfigured until a verified adapter + credentials exist.
    demo_broker: str = ""
    demo_broker_api_key: str = Field(default="", repr=False)
    demo_broker_api_secret: str = Field(default="", repr=False)

    # Internal PAPER venue (Eurelia's deterministic first-party simulator,
    # selected via MONEYPULATOR_DEMO_BROKER=paper-simulated). Fill
    # assumptions are persisted with every fill; results are reproducible.
    paper_spread: Decimal = Field(default=Decimal("0"), ge=0)
    paper_slippage: Decimal = Field(default=Decimal("0"), ge=0)
    paper_commission_per_unit: Decimal = Field(default=Decimal("0"), ge=0)

    # Real-money trading - hard off by default, requires explicit acknowledgement.
    real_trading_enabled: bool = False
    real_trading_ack: str = ""

    @model_validator(mode="after")
    def _enforce_security_invariants(self) -> Settings:
        production_without_secret = (
            self.environment is Environment.PRODUCTION and not self.secret_key
        )
        if production_without_secret:
            raise ValueError(
                "MONEYPULATOR_SECRET_KEY is required when MONEYPULATOR_ENVIRONMENT=production"
            )
        real_trading_without_ack = (
            self.real_trading_enabled and self.real_trading_ack != REAL_TRADING_ACK_STRING
        )
        if real_trading_without_ack:
            raise ValueError(
                "MONEYPULATOR_REAL_TRADING_ENABLED=true requires "
                "MONEYPULATOR_REAL_TRADING_ACK=REAL-TRADING-ENABLED-I-ACCEPT-RISK"
            )
        if not self.secret_key:
            # Development/test convenience only; reported as a degraded security state.
            self.secret_key = secrets.token_urlsafe(48)
            self.secret_key_ephemeral = True
        return self

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def market_data_configured(self) -> bool:
        return bool(self.market_data_provider and self.market_data_api_key)

    @property
    def cors_origin_list(self) -> list[str]:
        """Parsed, deduplicated CORS origin allowlist (empty = CORS off)."""
        return list(dict.fromkeys(o.strip() for o in self.cors_origins.split(",") if o.strip()))

    def summary(self) -> dict[str, object]:
        """Non-secret configuration snapshot, safe for logs and status endpoints."""
        return {
            "app_name": self.app_name,
            "environment": str(self.environment),
            "host": self.host,
            "port": self.port,
            "log_level": self.log_level,
            "database_url": mask_url_credentials(self.database_url),
            "run_migrations": self.run_migrations,
            "auth_required": self.auth_required,
            "secret_key": "ephemeral (generated)" if self.secret_key_ephemeral else "configured",
            "bootstrap_admin": "configured" if self.bootstrap_admin_token else "disabled",
            "rate_limit": f"{self.rate_limit_requests}/{self.rate_limit_window_seconds:g}s",
            "tool_timeout_seconds": self.tool_timeout_seconds,
            "orchestrator_max_workers": self.orchestrator_max_workers,
            "market_data_provider": self.market_data_provider or "unconfigured",
            "real_trading_enabled": self.real_trading_enabled,
            "cors_origins": len(self.cors_origin_list),
        }
