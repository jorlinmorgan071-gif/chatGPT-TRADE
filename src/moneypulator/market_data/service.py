"""Market-data service: provider resolution, honest status, health-guarded fetch.

One instance per application process. It resolves the configured provider
from settings, owns its health tracker, refuses calls while the circuit
breaker is open, and converts every provider anomaly into honest errors —
it never returns fabricated data.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, TypeVar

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


_ObservationT = TypeVar("_ObservationT", Quote, CandleSeries)


def executable_pricing_providers() -> frozenset[str]:
    """Provider names whose prices may serve as PAPER-execution references.

    Daily reference-rate providers (frankfurter) are structurally excluded:
    a published middle rate is not executable pricing, so the paper venue
    and the risk guardian refuse to price orders on it."""
    return frozenset(
        cls.name for cls in PROVIDER_CLASSES.values() if cls.executable_pricing
    )


def is_executable_observation(provider: str, payload: dict[str, object] | None) -> bool:
    """May THIS observation price a paper fill?

    Executable unless proven otherwise: a provider class that declares
    non-executable pricing (daily reference rates), or an observation that
    declares itself a reference rate (``reference_rate: true``). Unknown
    provider names without the reference-rate marker are treated as
    ordinary two-sided observations (the payload's own semantics decide)."""
    cls = PROVIDER_CLASSES.get(provider)
    if cls is not None:
        return cls.executable_pricing
    return not bool((payload or {}).get("reference_rate"))


def semantically_compatible(
    primary: type[MarketDataProvider],
    candidate: type[MarketDataProvider],
    *,
    timeframe: Timeframe | None = None,
) -> bool:
    """May ``candidate`` serve a request that ``primary`` was asked for?

    Failover is only allowed between SEMANTICALLY compatible providers:
    same quote type (a two-sided book is never substituted by a single
    published rate) and the same intraday semantics (intraday quotes are
    never substituted by daily reference data). Daily reference rates can
    therefore NEVER silently stand in for intraday quotes. Instrument and
    timeframe acceptance stay the candidate's own validation (no name
    guessing); an incompatible candidate is simply not tried."""
    if candidate.quote_type != primary.quote_type:
        return False
    if candidate.intraday != primary.intraday:
        return False
    return not (timeframe is not None and timeframe not in candidate.supported_timeframes)


class MarketDataService:
    """Facade used by the market tools: status resolution + guarded fetches."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._provider_name = settings.market_data_provider.strip().lower()
        self._provider: MarketDataProvider | None = None
        self._tracker: ProviderHealthTracker | None = None
        self._driver_missing = False
        self._key_missing = False
        self._failover_candidates: list[MarketDataProvider] = []
        self._failover_classes: list[type[MarketDataProvider]] = []
        #: Requests served by a semantically compatible failover candidate.
        self.failovers = 0
        self._failover_note: str | None = None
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
                self._build_failover_candidates()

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
            # Platform stream layer (distinct from the ADAPTER transport):
            # only Binance has a genuine WebSocket stream manager today.
            "stream_layer": (
                "BinanceStreamManager (genuine WebSocket; market.stream tools "
                "+ SSE endpoint)"
                if self._provider_name == "binance"
                else "none (the adapter is REST polling; no stream is claimed)"
            ),
            # Cross-provider semantics (Mission 05)
            "quote_type": self._provider.quote_type,
            "executable_pricing": self._provider.executable_pricing,
            "intraday": self._provider.intraday,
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

    def _build_failover_candidates(self) -> None:
        """Construct the configured failover chain (validated, keyless-only).

        ``MONEYPULATOR_MARKET_DATA_FAILOVER_PROVIDERS`` is a comma-separated
        list of provider names. A candidate must have a driver and must NOT
        require an API key (per-provider failover credentials are not
        configurable today; an honest error states it). Candidates are only
        ever USED when semantically compatible with the request (see
        ``semantically_compatible``) - daily reference rates can never
        substitute intraday quotes.
        """
        names = [
            name.strip().lower()
            for name in self._settings.market_data_failover_providers.split(",")
            if name.strip()
        ]
        if not names:
            return
        type(self.provider)
        for name in names:
            if name == self._provider_name:
                continue  # the primary is not its own failover
            candidate_cls = PROVIDER_CLASSES.get(name)
            if candidate_cls is None:
                raise NotFoundError(
                    f"failover provider {name!r} has no driver "
                    "(MONEYPULATOR_MARKET_DATA_FAILOVER_PROVIDERS)"
                )
            if candidate_cls.requires_api_key:
                # Per-provider credentials for failover are not configurable
                # today: refuse honestly instead of sending the primary's key
                # to another provider.
                raise NotFoundError(
                    f"failover provider {name!r} requires its own API key; "
                    "per-provider failover credentials are not configured "
                    "(only keyless providers are valid failover candidates)"
                )
            self._failover_classes.append(candidate_cls)
            self._failover_candidates.append(candidate_cls(api_key="", base_url=None))

    def _compatible_candidate(
        self, *, timeframe: Timeframe | None
    ) -> MarketDataProvider | None:
        """The first candidate that is semantically compatible with this
        request (quote type + intraday semantics + timeframe support)."""
        primary_cls = type(self.provider)
        for candidate_cls, candidate in zip(
            self._failover_classes, self._failover_candidates, strict=True
        ):
            if semantically_compatible(
                primary_cls, candidate_cls, timeframe=timeframe
            ):
                return candidate
        return None

    def _failover_fetch(
        self,
        fetch: Callable[[MarketDataProvider], _ObservationT],
        *,
        timeframe: Timeframe | None,
        primary_error: Exception,
    ) -> _ObservationT:
        """Try a semantically compatible failover candidate after a primary
        failure. The observation's provider field shows the ACTUAL server,
        so the substitution is always visible in the data. Incompatible
        candidates are never tried (no daily-reference-for-intraday swaps);
        caller-input errors are never failed over (the caller must fix them)."""
        if isinstance(primary_error, InvalidInputError):
            raise primary_error  # caller's fault: no other provider may serve it
        candidate = self._compatible_candidate(timeframe=timeframe)
        if candidate is None:
            raise primary_error
        try:
            result = fetch(candidate)
        except Exception:  # noqa: BLE001 - candidate failed too: original error
            raise primary_error from None
        self.failovers += 1
        self._failover_note = (
            f"primary {self._provider_name!r} failed ({primary_error}); served "
            f"by compatible failover {candidate.name!r} (visible in the "
            "observation provider field)"
        )
        return result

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
        started = time.monotonic()
        try:
            quote = provider.fetch_quote(instrument)
        except InvalidInputError:
            raise  # caller's fault (bad instrument) — the provider stays healthy
        except Exception as exc:  # noqa: BLE001 - failover, else recorded + raised
            tracker.record_failure(str(exc) or exc.__class__.__name__)
            quote = self._failover_fetch(
                lambda alt: alt.fetch_quote(instrument),
                timeframe=None,
                primary_error=exc,
            )
            # A candidate served: validate WITHOUT recording a primary
            # success (the primary DID fail; its streak stays visible).
            self._validated(quote, tracker, record_success=False)
        else:
            self._validated(
                quote, tracker, latency_seconds=time.monotonic() - started
            )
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
        started = time.monotonic()
        try:
            series = provider.fetch_candles(instrument, timeframe, limit)
        except InvalidInputError:
            raise  # caller's fault (bad instrument/limit) — provider stays healthy
        except Exception as exc:  # noqa: BLE001 - failover, else recorded + raised
            tracker.record_failure(str(exc) or exc.__class__.__name__)
            series = self._failover_fetch(
                lambda alt: alt.fetch_candles(instrument, timeframe, limit),
                timeframe=timeframe,
                primary_error=exc,
            )
            # A candidate served: validate WITHOUT recording a primary
            # success (the primary DID fail; its streak stays visible).
            self._validated(series, tracker, record_success=False)
        else:
            self._validated(
                series, tracker, latency_seconds=time.monotonic() - started
            )
        return series

    def _validated(
        self,
        observation: Quote | CandleSeries,
        tracker: ProviderHealthTracker,
        *,
        record_success: bool = True,
        latency_seconds: float | None = None,
    ) -> None:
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
        if record_success:
            drift = getattr(self.provider, "last_clock_drift_seconds", None)
            tracker.record_success(
                clock_drift_seconds=drift, latency_seconds=latency_seconds
            )

    # ------------------------------------------------------------------ #
    # Health + persistence helpers
    # ------------------------------------------------------------------ #

    def credential_state(self) -> dict[str, Any]:
        """Credential presence truth (never values) + access-class split.

        Distinguishes market-data connectivity from account access and
        order execution: for oanda the market-data API is live-verifiable
        only with a practice token; account read-only access needs the
        SAME token over account endpoints (not implemented); order
        execution is not implemented in any form. Never a secret value."""
        configured = bool(self._settings.market_data_api_key)
        return {
            "market_data": (
                "configured" if configured else "not configured"
                if not self._provider_name or self._key_missing
                else "not required (public endpoints)"
            ),
            "account_access": "not implemented (no endpoint is wired)",
            "order_execution": (
                "not implemented and forbidden in this scope "
                "(real:trade is runtime-gated off; the paper venue is the "
                "only execution surface)"
            ),
            "provider": self._provider_name or None,
        }

    def health(self) -> dict[str, Any]:
        tracker = self._tracker
        if tracker is None:
            return {
                "provider": self._provider_name or None,
                "status": str(self.tool_status()),
                "detail": self.status_detail(),
                "streaming": False,
                "note": "polling only (never called a stream)",
                "credential_state": self.credential_state(),
            }
        health: ProviderHealth = tracker.health(note=self.status_detail())
        result = health.to_dict()
        result["status"] = str(self.tool_status())
        result["detail"] = self.status_detail()
        result["capability"] = self.capability()
        result["credential_state"] = self.credential_state()
        result["failovers"] = self.failovers
        result["failover_providers"] = [
            candidate.name for candidate in self._failover_candidates
        ]
        if self._failover_note:
            result["failover_note"] = self._failover_note
        return result

    def enforce_retention(self, session: Any) -> int:
        """Prune observations to the configured retention."""
        return prune_retention(session, self._settings.market_observations_retention)
