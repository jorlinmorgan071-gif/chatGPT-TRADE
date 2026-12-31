"""Market-data service: provider resolution, honest status, health-guarded fetch.

One instance per application process. It resolves the configured provider
from settings, owns its health tracker, refuses calls while the circuit
breaker is open, and converts every provider anomaly into honest errors —
it never returns fabricated data.
"""

from __future__ import annotations

from typing import Any

from ..config import Settings
from ..errors import InvalidInputError, NotFoundError
from ..tools.types import ToolStatus
from .binance import BinanceProvider
from .contracts import (
    CandleSeries,
    ObservationValidationError,
    Quote,
    Timeframe,
    validate_quote,
    validate_series,
)
from .frankfurter import FrankfurterProvider
from .oanda import OandaProvider
from .persistence import prune_retention
from .provider import (
    MarketDataProvider,
    ProviderFailureError,
    ProviderHealth,
    ProviderHealthTracker,
)

#: Known provider drivers. Empty name (default) means unconfigured.
PROVIDER_CLASSES: dict[str, type[MarketDataProvider]] = {
    BinanceProvider.name: BinanceProvider,
    FrankfurterProvider.name: FrankfurterProvider,
    OandaProvider.name: OandaProvider,
}

#: Extra constructor kwargs a provider class draws from settings (explicit
#: per-provider plumbing; only the oanda adapter declares one today).
_PROVIDER_EXTRA_FIELDS: dict[str, dict[str, str]] = {
    OandaProvider.name: {"account_id": "oanda_account_id"},
}


class MarketDataService:
    """Facade used by the market tools: status resolution + guarded fetches."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._provider_name = settings.market_data_provider.strip().lower()
        self._provider: MarketDataProvider | None = None
        self._tracker: ProviderHealthTracker | None = None
        self._driver_missing = False
        self._key_missing = False
        if self._provider_name:
            provider_cls = PROVIDER_CLASSES.get(self._provider_name)
            if provider_cls is None:
                self._driver_missing = True
            elif provider_cls.requires_api_key and not settings.market_data_api_key:
                self._key_missing = True
            else:
                extra = {
                    kwarg: getattr(settings, field, "")
                    for kwarg, field in _PROVIDER_EXTRA_FIELDS.get(
                        self._provider_name, {}
                    ).items()
                }
                provider_kwargs: dict[str, Any] = {
                    "api_key": settings.market_data_api_key,
                    "base_url": settings.market_data_base_url or None,
                }
                provider_kwargs.update(extra)
                self._provider = provider_cls(**provider_kwargs)
                self._tracker = ProviderHealthTracker(
                    provider_cls.name,
                    supports_streaming=provider_cls.supports_streaming,
                )

    # ------------------------------------------------------------------ #
    # Honest status
    # ------------------------------------------------------------------ #

    def tool_status(self) -> ToolStatus:
        if not self._provider_name:
            return ToolStatus.UNCONFIGURED
        if self._driver_missing:
            return ToolStatus.UNAVAILABLE
        if self._key_missing:
            return ToolStatus.UNCONFIGURED
        if self._tracker is not None and self._tracker.circuit_is_open():
            return ToolStatus.DEGRADED
        return ToolStatus.OPERATIONAL

    def status_detail(self) -> str:
        """Human-readable reason for the current status (used in output docs)."""
        if not self._provider_name:
            return "no provider configured (MONEYPULATOR_MARKET_DATA_PROVIDER is empty)"
        if self._driver_missing:
            return f"provider {self._provider_name!r} configured but no driver is implemented"
        if self._key_missing:
            return (
                f"provider {self._provider_name!r} requires an API key "
                "(MONEYPULATOR_MARKET_DATA_API_KEY)"
            )
        detail = f"provider {self._provider_name!r} active (REST polling; not a stream)"
        if self._provider_name == "oanda" and not self._settings.oanda_account_id:
            detail += (
                "; pricing (quotes) additionally requires "
                "MONEYPULATOR_OANDA_ACCOUNT_ID"
            )
        if self._provider is not None and self._provider.intended_use:
            detail += f"; {self._provider.intended_use}"
        return detail

    def capability(self) -> dict[str, object] | None:
        """The configured provider's declared capability matrix (or None).

        Mirrors docs/market-data-providers.md; honest ClassVar declarations,
        not aspirations."""
        if self._provider is None:
            return None
        return {
            "name": self._provider.name,
            "asset_classes": sorted(self._provider.asset_classes),
            "auth": self._provider.auth,
            "rate_limits": self._provider.rate_limits,
            "sessions": self._provider.sessions,
            "historical_depth": self._provider.historical_depth,
            "symbol_convention": self._provider.symbol_convention,
            "official_docs": self._provider.official_docs,
            "intended_use": self._provider.intended_use,
            "timeframes": sorted(
                timeframe.value for timeframe in self._provider.supported_timeframes
            ),
            "streaming": bool(self._provider.supports_streaming),
            "transport": "websocket" if self._provider.supports_streaming else "rest polling",
        }

    @property
    def provider_name(self) -> str | None:
        return self._provider_name or None

    @property
    def has_provider(self) -> bool:
        """True when a provider instance exists (constructible + keyed)."""
        return self._provider is not None

    @property
    def provider(self) -> MarketDataProvider:
        if self._provider is None:  # pragma: no cover - guarded by tool_status
            raise NotFoundError("no market-data provider is configured")
        return self._provider

    # ------------------------------------------------------------------ #
    # Guarded fetches
    # ------------------------------------------------------------------ #

    def _guard_operational(self) -> None:
        status = self.tool_status()
        if status is not ToolStatus.OPERATIONAL:
            raise ProviderFailureError(
                f"market data is not operational ({status.value}): {self.status_detail()}"
            )

    def fetch_quote(self, instrument: str) -> Quote:
        self._guard_operational()
        provider = self.provider
        tracker = self._tracker
        assert tracker is not None  # noqa: S101 - invariant guaranteed above
        tracker.record_attempt()
        try:
            quote = provider.fetch_quote(instrument)
        except InvalidInputError:
            raise  # caller's fault (bad instrument) — the provider stays healthy
        except Exception as exc:  # noqa: BLE001 - recorded honestly, re-raised
            tracker.record_failure(str(exc) or exc.__class__.__name__)
            raise
        self._validated(quote, tracker)
        return quote

    def fetch_candles(
        self, instrument: str, timeframe: Timeframe, limit: int
    ) -> CandleSeries:
        self._guard_operational()
        provider = self.provider
        tracker = self._tracker
        assert tracker is not None  # noqa: S101 - invariant guaranteed above
        if timeframe not in provider.supported_timeframes:
            raise InvalidInputError(
                f"timeframe {timeframe.value!r} is not supported by provider "
                f"{self._provider_name!r}"
            )
        tracker.record_attempt()
        try:
            series = provider.fetch_candles(instrument, timeframe, limit)
        except InvalidInputError:
            raise  # caller's fault (bad instrument/limit) — provider stays healthy
        except Exception as exc:  # noqa: BLE001 - recorded honestly, re-raised
            tracker.record_failure(str(exc) or exc.__class__.__name__)
            raise
        self._validated(series, tracker)
        return series

    def _validated(self, observation: Quote | CandleSeries, tracker: ProviderHealthTracker) -> None:
        """Validate normalized observations; malformed provider data is an
        honest provider failure (never stored, never returned as fresh)."""
        try:
            if isinstance(observation, Quote):
                validate_quote(observation)
            else:
                validate_series(observation)
        except ObservationValidationError as exc:
            tracker.record_failure(f"malformed observation: {exc}")
            raise ProviderFailureError(
                f"provider returned a malformed observation: {exc}"
            ) from None
        drift = getattr(self.provider, "last_clock_drift_seconds", None)
        tracker.record_success(clock_drift_seconds=drift)

    # ------------------------------------------------------------------ #
    # Health + persistence helpers
    # ------------------------------------------------------------------ #

    def health(self) -> dict[str, Any]:
        tracker = self._tracker
        if tracker is None:
            return {
                "provider": self._provider_name or None,
                "status": str(self.tool_status()),
                "detail": self.status_detail(),
                "streaming": False,
                "note": "polling only (never called a stream)",
            }
        health: ProviderHealth = tracker.health(note=self.status_detail())
        result = health.to_dict()
        result["status"] = str(self.tool_status())
        result["capability"] = self.capability()
        return result

    def enforce_retention(self, session: Any) -> int:
        """Prune observations to the configured retention."""
        return prune_retention(session, self._settings.market_observations_retention)
