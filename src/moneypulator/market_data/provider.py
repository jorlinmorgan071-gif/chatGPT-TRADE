"""Market-data provider contracts, health tracking and circuit breaking.

A provider adapter talks to ONE external data source and returns normalized
observations (``contracts.py``). Adapters never fabricate data: on failure
they raise ``ProviderFailureError`` subclasses, which the tool layer surfaces
honestly. Polling is never called streaming: ``supports_streaming`` must be
True only for a genuine push/receive stream (none ship today).
"""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar

from ..common import utcnow
from ..errors import AppError, ErrorCode
from .contracts import CandleSeries, Quote, Timeframe


class ProviderFailureError(AppError):
    """Honest provider failure (network, HTTP, malformed response, stale)."""

    def __init__(self, message: str, *, details: object | None = None,
                 retryable: bool = False) -> None:
        super().__init__(
            message, code=ErrorCode.PROVIDER_FAILURE, http_status=503,
            details=details, retryable=retryable,
        )


class ProviderRateLimitedError(ProviderFailureError):
    """Provider answered 429/418 — retry after the given delay."""

    def __init__(self, retry_after_seconds: float) -> None:
        super().__init__(
            f"provider rate limited; retry after {retry_after_seconds:g}s",
            details={"retry_after_seconds": round(retry_after_seconds, 3)},
            retryable=True,
        )


class ProviderState(StrEnum):
    OPERATIONAL = "operational"
    DEGRADED = "degraded"           # failing or stale, circuit not yet open
    CIRCUIT_OPEN = "circuit_open"   # fast-failing after repeated failures
    UNCONFIGURED = "unconfigured"
    UNAVAILABLE = "unavailable"


@dataclass
class ProviderHealth:
    """Observable provider health snapshot."""

    provider: str
    state: ProviderState
    supports_streaming: bool = False
    last_success_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_error: str | None = None
    consecutive_failures: int = 0
    circuit_open_until: datetime | None = None
    clock_drift_seconds: float | None = None
    #: Request latency of the most recent successful call (seconds).
    last_latency_seconds: float | None = None
    note: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "state": str(self.state),
            "supports_streaming": self.supports_streaming,
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "last_attempt_at": self.last_attempt_at.isoformat() if self.last_attempt_at else None,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "circuit_open_until": self.circuit_open_until.isoformat()
            if self.circuit_open_until else None,
            "clock_drift_seconds": self.clock_drift_seconds,
            "last_latency_seconds": self.last_latency_seconds,
            "note": self.note,
        }


class MarketDataProvider(ABC):
    """One external market-data source. Adapters are stateless between calls;
    health is tracked externally by :class:`ProviderHealthTracker`."""

    name: ClassVar[str]
    requires_api_key: ClassVar[bool] = True
    supports_quotes: ClassVar[bool] = True
    supports_candles: ClassVar[bool] = True
    #: True ONLY for genuine push/stream transport. Polling is NOT streaming.
    supports_streaming: ClassVar[bool] = False
    supported_timeframes: ClassVar[frozenset[Timeframe]] = frozenset(Timeframe)
    #: Max age of a quote before the platform treats it as stale for live use.
    max_quote_age_seconds: ClassVar[float] = 30.0
    instrument_hint: ClassVar[str] = ""
    provider_docs: ClassVar[str] = ""

    # ------------------------------------------------------------------ #
    # Capability matrix (Mission 04): every provider declares its REAL
    # capabilities; the matrix is surfaced in health output and
    # docs/market-data-providers.md. Nothing here is aspirational.
    # ------------------------------------------------------------------ #
    #: Asset classes the provider genuinely serves.
    asset_classes: ClassVar[frozenset[str]] = frozenset()
    #: Authentication: "none" for public endpoints, "api_key" otherwise.
    auth: ClassVar[str] = "none"
    #: Documented rate limits (verbatim summary of the official docs).
    rate_limits: ClassVar[str] = ""
    #: Trading-session coverage (24/7 vs business days).
    sessions: ClassVar[str] = ""
    #: Historical depth honestly available.
    historical_depth: ClassVar[str] = ""
    #: Symbol convention, e.g. "BASEQUOTE (BTCUSDT)".
    symbol_convention: ClassVar[str] = ""
    #: Official documentation URL (primary source).
    official_docs: ClassVar[str] = ""
    #: Honest intended-use statement from the provider's own docs.
    intended_use: ClassVar[str] = ""

    # ------------------------------------------------------------------ #
    # Cross-provider semantics (Mission 05): a provider's asset-class label
    # is NOT enough to judge fitness for a purpose. Providers additionally
    # declare what their quotes ARE and whether they may serve as PAPER
    # execution price references.
    # ------------------------------------------------------------------ #
    #: What the provider's quotes actually are:
    #: "two_sided_book" (real bid/ask) or "single_rate_reference"
    #: (one published number; bid == ask == rate).
    quote_type: ClassVar[str] = "two_sided_book"
    #: Whether the provider's prices are acceptable as PAPER-execution
    #: price references. Daily reference-rate providers declare False:
    #: they are structurally barred from pricing paper orders.
    executable_pricing: ClassVar[bool] = True
    #: Whether prices actually move intraday (intraday FX quotes vs daily
    #: published reference rates).
    intraday: ClassVar[bool] = True

    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str | None = None,
        request_timeout_seconds: float = 10.0,
        min_request_interval: float = 0.05,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._request_timeout = request_timeout_seconds
        self._min_interval = min_request_interval
        self._throttle_lock = threading.Lock()
        self._last_request_at = 0.0

    def _throttle(self) -> None:
        """Client-side politeness floor between provider requests."""
        with self._throttle_lock:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_request_at = time.monotonic()

    @abstractmethod
    def fetch_quote(self, instrument: str) -> Quote:
        """Fetch the current top-of-book quote (normalized + provider-true)."""

    @abstractmethod
    def fetch_candles(
        self, instrument: str, timeframe: Timeframe, limit: int
    ) -> CandleSeries:
        """Fetch OHLCV candles, oldest first. The developing candle (if any)
        must be last and marked ``complete=False``."""

    def fetch_server_time(self) -> datetime | None:
        """Provider clock in naive UTC when the provider exposes it, else None."""
        return None


@dataclass
class _CircuitConfig:
    failure_threshold: int = 3
    cooldown_seconds: float = 30.0


class ProviderHealthTracker:
    """Thread-safe health/circuit-breaker for one provider instance.

    After ``failure_threshold`` consecutive failures the circuit opens for
    ``cooldown_seconds``: further calls fail fast (no network) with a clear
    reason. A success closes the circuit and resets the failure count.
    """

    def __init__(self, provider_name: str, *, supports_streaming: bool = False,
                 failure_threshold: int = 3, cooldown_seconds: float = 30.0) -> None:
        self._provider_name = provider_name
        self._supports_streaming = supports_streaming
        self._circuit = _CircuitConfig(
            failure_threshold=max(1, failure_threshold),
            cooldown_seconds=max(0.001, cooldown_seconds),
        )
        self._lock = threading.Lock()
        self._last_success_at: datetime | None = None
        self._last_attempt_at: datetime | None = None
        self._last_error: str | None = None
        self._consecutive_failures = 0
        self._circuit_open_until: datetime | None = None
        self._clock_drift_seconds: float | None = None
        self._last_latency_seconds: float | None = None

    @property
    def provider_name(self) -> str:
        return self._provider_name

    def record_attempt(self) -> None:
        with self._lock:
            self._last_attempt_at = utcnow()

    def record_success(
        self,
        *,
        clock_drift_seconds: float | None = None,
        latency_seconds: float | None = None,
    ) -> None:
        with self._lock:
            self._last_success_at = utcnow()
            self._consecutive_failures = 0
            self._circuit_open_until = None
            self._last_error = None
            if clock_drift_seconds is not None:
                self._clock_drift_seconds = clock_drift_seconds
            if latency_seconds is not None:
                self._last_latency_seconds = latency_seconds

    def record_failure(self, reason: str) -> None:
        with self._lock:
            self._last_attempt_at = utcnow()
            self._last_error = reason
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._circuit.failure_threshold:
                self._circuit_open_until = utcnow() + timedelta(
                    seconds=self._circuit.cooldown_seconds
                )

    def set_clock_drift(self, drift_seconds: float) -> None:
        with self._lock:
            self._clock_drift_seconds = drift_seconds

    def circuit_is_open(self) -> bool:
        with self._lock:
            return self._circuit_open_until is not None and utcnow() < self._circuit_open_until

    def health(self, *, note: str = "") -> ProviderHealth:
        with self._lock:
            state = ProviderState.OPERATIONAL
            if self._circuit_open_until is not None:
                if utcnow() < self._circuit_open_until:
                    state = ProviderState.CIRCUIT_OPEN
                else:
                    state = ProviderState.DEGRADED  # cooling just ended; still shaky
            elif self._consecutive_failures > 0:
                state = ProviderState.DEGRADED
            return ProviderHealth(
                provider=self._provider_name,
                state=state,
                supports_streaming=self._supports_streaming,
                last_success_at=self._last_success_at,
                last_attempt_at=self._last_attempt_at,
                last_error=self._last_error,
                consecutive_failures=self._consecutive_failures,
                circuit_open_until=self._circuit_open_until,
                clock_drift_seconds=self._clock_drift_seconds,
                last_latency_seconds=self._last_latency_seconds,
                note=note,
            )
