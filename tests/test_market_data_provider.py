"""Provider health tracking: consecutive failures, circuit breaker, recovery."""

from __future__ import annotations

from moneypulator.market_data.provider import (
    ProviderHealthTracker,
    ProviderRateLimitedError,
    ProviderState,
)


class TestHealthTracker:
    def test_initial_state_operational(self):
        tracker = ProviderHealthTracker("test-provider")
        health = tracker.health()
        assert health.state is ProviderState.OPERATIONAL
        assert health.consecutive_failures == 0
        assert health.last_success_at is None

    def test_failures_degrade_then_open_circuit(self):
        tracker = ProviderHealthTracker("test-provider", failure_threshold=3)
        tracker.record_attempt()
        tracker.record_failure("network error")
        tracker.record_failure("timeout")
        assert tracker.health().state is ProviderState.DEGRADED
        assert tracker.circuit_is_open() is False
        tracker.record_failure("http 500")
        health = tracker.health()
        assert health.state is ProviderState.CIRCUIT_OPEN
        assert health.consecutive_failures == 3
        assert tracker.circuit_is_open() is True
        assert health.circuit_open_until is not None

    def test_success_resets_failures_and_circuit(self):
        tracker = ProviderHealthTracker("test-provider", failure_threshold=2)
        tracker.record_failure("a")
        tracker.record_failure("b")
        assert tracker.circuit_is_open() is True
        tracker.record_success(clock_drift_seconds=0.25)
        health = tracker.health()
        assert health.state is ProviderState.OPERATIONAL
        assert health.consecutive_failures == 0
        assert tracker.circuit_is_open() is False
        assert health.clock_drift_seconds == 0.25
        assert health.last_success_at is not None

    def test_circuit_closes_after_cooldown(self):
        tracker = ProviderHealthTracker(
            "test-provider", failure_threshold=1, cooldown_seconds=0.05
        )
        tracker.record_failure("boom")
        assert tracker.circuit_is_open() is True
        import time

        time.sleep(0.06)
        assert tracker.circuit_is_open() is False
        # Cooldown elapsed: still shaky (degraded), not silently operational.
        assert tracker.health().state is ProviderState.DEGRADED

    def test_error_is_recorded(self):
        tracker = ProviderHealthTracker("test-provider")
        tracker.record_failure("http 429")
        assert tracker.health().last_error == "http 429"
        assert tracker.health().last_attempt_at is not None

    def test_health_snapshot_is_serializable(self):
        tracker = ProviderHealthTracker("test-provider")
        tracker.record_failure("x")
        snapshot = tracker.health(note="checking").to_dict()
        assert snapshot["provider"] == "test-provider"
        assert snapshot["state"] == "degraded"
        assert snapshot["note"] == "checking"
        assert snapshot["supports_streaming"] is False


class TestProviderErrors:
    def test_rate_limited_error_shape(self):
        error = ProviderRateLimitedError(retry_after_seconds=7.5)
        assert "retry after 7.5s" in error.message
        assert error.code == "provider_failure"
        assert error.http_status == 503
        assert error.details == {"retry_after_seconds": 7.5}
        assert error.retryable is True
        assert error.headers is None or "Retry-After" not in (error.headers or {})
