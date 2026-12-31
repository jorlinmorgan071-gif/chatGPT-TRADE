"""In-memory token-bucket rate limiting per principal or client IP."""

from __future__ import annotations

import threading
import time

from ..common import sha256_hex
from ..config import Settings


class RateLimiter:
    def __init__(self, settings: Settings) -> None:
        self._capacity = float(settings.rate_limit_requests)
        self._window = float(settings.rate_limit_window_seconds)
        self._refill_per_second = self._capacity / self._window
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, *, time_now: float | None = None) -> tuple[bool, float]:
        """Return ``(allowed, retry_after_seconds)`` for the given key."""
        now = time_now if time_now is not None else time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(key, (self._capacity, now))
            tokens = min(self._capacity, tokens + (now - last) * self._refill_per_second)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, now)
                return True, 0.0
            self._buckets[key] = (tokens, now)
            return False, (1.0 - tokens) / self._refill_per_second

    @staticmethod
    def key_for(token: str | None, client_ip: str) -> str:
        # Hash tokens so raw credentials never live in limiter state.
        return sha256_hex(token) if token else f"ip:{client_ip}"
