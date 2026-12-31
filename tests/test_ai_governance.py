"""Model governance (Mission 05 §1): circuit breaker, bounded probes,
stale-roster detection, capability negotiation and typed
capability-unavailable results.

Deterministic: providers are test stubs (clearly named, test-only).
"""

from __future__ import annotations

from typing import Any

import pytest

from moneypulator.ai.contracts import (
    AIErrorCode,
    CompletionRequest,
    CompletionResult,
    ModelCapability,
    ModelDescriptor,
    ProviderStatus,
    TaskKind,
    UsageMetadata,
)
from moneypulator.ai.roster import DEFAULT_ROSTER
from moneypulator.ai.router import AIRouter, AIUnavailableError
from moneypulator.ai.service import AIService
from moneypulator.errors import AppError, ErrorCode
from moneypulator.events.bus import EventBus

from .conftest import auth

# --------------------------------------------------------------------- #
# Test doubles (tests only, clearly named)
# --------------------------------------------------------------------- #


class FakeClock:
    """Replaces router-module time so cooldowns elapse deterministically."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _patch_clock(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    monkeypatch.setattr("moneypulator.ai.router.time", clock)


class StubGovernanceProvider:
    """TEST-ONLY provider: scriptable outcomes with call counting."""

    def __init__(
        self,
        *,
        fail_times: int = 0,
        fail_on: set[int] | None = None,
        fail_code: str = ErrorCode.PROVIDER_FAILURE,
        probe_fails: bool = False,
    ) -> None:
        self.complete_calls = 0
        self.probe_calls = 0
        self._fail_on = fail_on or set()
        self._fail_times = fail_times
        self._fail_code = fail_code
        self._probe_fails = probe_fails

    def status(self) -> ProviderStatus:
        return ProviderStatus.OPERATIONAL

    def complete(
        self, model: ModelDescriptor, request: CompletionRequest
    ) -> CompletionResult:
        self.complete_calls += 1
        if self.complete_calls <= self._fail_times or self.complete_calls in self._fail_on:
            raise AppError("scripted failure", code=self._fail_code, http_status=503)
        return CompletionResult(
            text=f"ok from {model.model_id}",
            provider=model.provider,
            model_id=model.model_id,
            usage=UsageMetadata(prompt_tokens=1, completion_tokens=1),
            latency_ms=1,
        )

    def probe(self, model: ModelDescriptor) -> None:
        self.probe_calls += 1
        if self._probe_fails:
            raise AppError("scripted probe failure", code="rate_limited", http_status=503)


def _descriptor(mid: str, caps: frozenset[ModelCapability], priority: int = 10):
    return ModelDescriptor(
        model_id=mid,
        provider="stub",
        kind="zai_cli",
        capabilities=caps,
        free_tier=True,
        source="test fixture",
        priority=priority,
    )


_REASONING = _descriptor("stub-reason", frozenset({ModelCapability.REASONING}), 10)
_TOOLCALL = _descriptor(
    "stub-tools",
    frozenset({ModelCapability.REASONING, ModelCapability.TOOL_CALLING}),
    20,
)


def _router(provider: StubGovernanceProvider, *models: ModelDescriptor) -> AIRouter:
    roster = type("StubRoster", (), {"models": list(models or [_REASONING, _TOOLCALL])})
    return AIRouter(roster, {"zai_cli": provider})  # type: ignore[arg-type]


def _request(**kwargs: Any) -> CompletionRequest:
    return CompletionRequest(
        messages=[{"role": "user", "content": "hi"}],
        capabilities=frozenset({ModelCapability.REASONING}),
        **kwargs,
    )


# --------------------------------------------------------------------- #
# Circuit breaker
# --------------------------------------------------------------------- #


class TestCircuitBreaker:
    def test_consecutive_failures_open_circuit_and_fallback_takes_over(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = FakeClock()
        _patch_clock(monkeypatch, clock)
        failing = StubGovernanceProvider(fail_times=99)  # always fails
        healthy = StubGovernanceProvider()
        reason_a = _REASONING  # kind zai_cli -> failing provider
        tools_b = _TOOLCALL.model_copy(update={"kind": "openai_compat"})
        roster = type("StubRoster", (), {"models": [reason_a, tools_b]})
        router = AIRouter(
            roster, {"zai_cli": failing, "openai_compat": healthy}
        )  # type: ignore[arg-type]

        # Each turn: stub-reason fails (failing provider), fallback to
        # stub-tools succeeds via the healthy provider.
        for _ in range(3):
            result, _ = router.complete(_request())
            assert result.text == "ok from stub-tools"
        assert failing.complete_calls == 3
        assert healthy.complete_calls == 3

        # Circuit on stub-reason now open: the next routing skips it
        # ENTIRELY - the failing provider gets no 4th call.
        result, _ = router.complete(_request())
        assert result.text == "ok from stub-tools"
        assert failing.complete_calls == 3
        assert healthy.complete_calls == 4
        assert router.health_summary()["open_circuits"] == ["stub-reason"]

    def test_circuit_closes_after_cooldown_half_open_trial(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = FakeClock()
        _patch_clock(monkeypatch, clock)
        provider = StubGovernanceProvider(fail_times=3)  # fails 3, then heals
        router = _router(provider, _REASONING)
        for _ in range(3):
            with pytest.raises(AIUnavailableError):
                router.complete(_request())
        # Circuit open: still failing provider would be skipped - but
        # with no alternative the router fails honestly WITHOUT calling.
        with pytest.raises(AIUnavailableError):
            router.complete(_request())
        assert provider.complete_calls == 3

        clock.advance(61.0)  # beyond the 60s generic cooldown
        result, _ = router.complete(_request())  # half-open trial succeeds
        assert result.text == "ok from stub-reason"
        assert provider.complete_calls == 4
        # Circuit closed: consecutive failures reset.
        summary = router.health_summary()
        assert summary["open_circuits"] == []

    def test_rate_limit_failure_gets_longer_cooldown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = FakeClock()
        _patch_clock(monkeypatch, clock)
        provider = StubGovernanceProvider(fail_times=99, fail_code="rate_limited")
        router = _router(provider, _REASONING)
        for _ in range(3):
            with pytest.raises(AIUnavailableError):
                router.complete(_request())

        clock.advance(61.0)  # past the GENERIC cooldown - still open?
        with pytest.raises(AIUnavailableError):
            router.complete(_request())
        assert provider.complete_calls == 3, (
            "rate-limited circuit must stay open for the LONGER cooldown"
        )
        clock.advance(61.0)  # now past the rate-limit cooldown (120s)
        with pytest.raises(AIUnavailableError):
            router.complete(_request())
        assert provider.complete_calls == 4, "half-open trial after 120s"

    def test_success_resets_consecutive_failures(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        provider = StubGovernanceProvider(fail_on={1, 3})  # fails, heals, fails
        router = _router(provider, _REASONING)
        with pytest.raises(AIUnavailableError):
            router.complete(_request())  # failure #1
        router.complete(_request())  # success (call 2) resets the count
        with pytest.raises(AIUnavailableError):
            router.complete(_request())  # failure again - count back to 1
        # Only ONE consecutive failure: circuit never opened, so the
        # model is still the immediate candidate.
        result, _ = router.complete(_request())
        assert result.text == "ok from stub-reason"
        assert router.health_summary()["open_circuits"] == []
        assert router.health_summary()["consecutive_failures"] == {}


# --------------------------------------------------------------------- #
# Bounded active probes
# --------------------------------------------------------------------- #


class TestBoundedProbes:
    def test_probe_respects_cooldown_no_quota_burn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = FakeClock()
        _patch_clock(monkeypatch, clock)
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING)

        first = router.probe_providers()
        assert first["zai_cli"]["status"] == "succeeded"
        assert provider.probe_calls == 1

        second = router.probe_providers()  # within cooldown: cached, no call
        assert second["zai_cli"]["bounded"] == "cooldown"
        assert provider.probe_calls == 1

        clock.advance(301.0)  # past the 300s default cooldown
        third = router.probe_providers()
        assert third["zai_cli"]["status"] == "succeeded"
        assert provider.probe_calls == 2

    def test_force_bypasses_cooldown(self) -> None:
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING)
        router.probe_providers()
        router.probe_providers(force=True)
        assert provider.probe_calls == 2

    def test_probe_success_closes_open_circuit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        provider = StubGovernanceProvider(fail_times=99)  # complete always fails
        router = _router(provider, _REASONING)
        for _ in range(3):
            with pytest.raises(AIUnavailableError):
                router.complete(_request())
        assert router.health_summary()["open_circuits"] == ["stub-reason"]

        healed = StubGovernanceProvider()  # probe path now healthy
        router._providers["zai_cli"] = healed
        outcome = router.probe_providers(force=True)
        assert outcome["zai_cli"]["status"] == "succeeded"
        assert router.health_summary()["open_circuits"] == []

    def test_probe_failures_open_circuit_with_classified_code(self) -> None:
        """Probe outcomes feed the SAME learned-health counters: three
        consecutive probe failures open the circuit (threshold 3)."""
        provider = StubGovernanceProvider(probe_fails=True)
        router = _router(provider, _REASONING)
        for _ in range(3):
            outcome = router.probe_providers(force=True)
            assert outcome["zai_cli"]["status"] == "failed"
            assert outcome["zai_cli"]["error_code"] == "rate_limited"
        assert router.health_summary()["open_circuits"] == ["stub-reason"]
        # The classified code is operator-visible in the roster view.
        view = router.list_models()[0]
        assert view["last_error_code"] == "rate_limited"


# --------------------------------------------------------------------- #
# Stale roster detection
# --------------------------------------------------------------------- #


class TestStaleRoster:
    def test_default_roster_entries_carry_verification_evidence(self) -> None:
        for model in DEFAULT_ROSTER.models:
            assert model.verified_at is not None, (
                f"{model.model_id} must record when it was verified live"
            )
            assert model.observed_quota, (
                f"{model.model_id} must record observed quota behaviour"
            )

    def test_recent_verification_is_not_stale(self) -> None:
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING)
        view = {m["model_id"]: m for m in router.list_models()}
        assert view["stub-reason"]["stale"] is False
        assert view["stub-reason"]["verified_at"] is None  # fixture has none

    def test_old_verification_is_flagged_stale(self) -> None:
        import datetime

        provider = StubGovernanceProvider()
        ancient = _REASONING.model_copy(
            update={
                "verified_at": datetime.datetime.now(datetime.UTC)
                - datetime.timedelta(days=400)
            }
        )
        router = _router(provider, ancient)
        view = router.list_models()[0]
        assert view["stale"] is True

    def test_list_models_exposes_circuit_governance_fields(self) -> None:
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING)
        view = router.list_models()[0]
        for field in (
            "circuit_state", "last_error_code", "last_success_at",
            "observed_quota", "stale", "provider_status",
        ):
            assert field in view, f"operator visibility missing: {field}"


class TestNoPaidFallbackAnyPath:
    """Mission 07: no paid fallback exists in EVERY routing path - with
    a paid model present, negotiation, completion and probing all
    refuse it structurally."""

    PAID = _descriptor(
        "paid-model", frozenset({ModelCapability.REASONING}), 1
    ).model_copy(update={"free_tier": False, "priority": 1})

    def _paid_router(self, *extra) -> AIRouter:
        models = [self.PAID, *extra]
        roster = type("StubRoster", (), {"models": list(models)})
        return AIRouter(
            roster, {"zai_cli": StubGovernanceProvider()}
        )  # type: ignore[arg-type]

    def test_paid_only_roster_fails_every_path_honestly(self):
        router = self._paid_router()
        # negotiation: typed capability-unavailable with local fallback
        negotiation = router.negotiate(TaskKind.PLANNER)
        assert negotiation.satisfied is False
        assert negotiation.fallback == (
            "local_extraction_and_deterministic_tools_only"
        )
        assert negotiation.candidate_model_ids == []
        # completion: honest ai_unconfigured, never the paid model
        with pytest.raises(AIUnavailableError) as excinfo:
            router.complete(_request())
        assert excinfo.value.code == AIErrorCode.AI_UNCONFIGURED
        # probe: paid models are not probeable
        outcome = router.probe_providers(force=True)
        assert outcome["zai_cli"]["status"] == "skipped"
        # roster view: structurally not routing-eligible
        view = router.list_models()[0]
        assert view["routing_eligible"] is False
        assert view["free_tier"] is False

    def test_mixed_roster_never_selects_the_paid_model(self):
        free = _descriptor(
            "free-model", frozenset({ModelCapability.REASONING}), 50
        )
        router = self._paid_router(free)  # paid has BETTER priority
        for _ in range(3):
            result, decision = router.complete(_request())
            assert result.model_id == "free-model", (
                "the paid model must never be selected, even with a "
                "better priority value"
            )
            assert all(
                a.model_id != "paid-model" for a in decision.attempts
            )
        negotiation = router.negotiate(TaskKind.PLANNER)
        assert negotiation.candidate_model_ids == ["free-model"]


class TestFiveStateGovernance:
    """Mission 06: the roster must distinguish configured, reachable,
    verified-free, degraded and unavailable - explicitly."""

    def test_healthy_model_is_configured_verified_free_and_reachable(self):
        import datetime

        verified = _REASONING.model_copy(
            update={
                "verified_at": datetime.datetime.now(datetime.UTC),
            }
        )
        router = _router(StubGovernanceProvider(), verified)
        view = router.list_models()[0]
        assert view["configured"] is True
        assert view["verified_free"] is True
        assert view["reachable"] is True
        assert view["degraded"] is False
        assert view["unavailable"] is False
        assert view["governance_state"] == "reachable"

    def test_open_circuit_is_degraded_not_reachable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = FakeClock()
        _patch_clock(monkeypatch, clock)
        provider = StubGovernanceProvider(fail_times=3)
        router = _router(provider, _REASONING)
        for _ in range(3):
            with pytest.raises(AIUnavailableError):
                router.complete(_request())
        view = router.list_models()[0]
        assert view["provider_status"] == "operational"  # provider is up...
        assert view["circuit_state"] == "open"           # ...but the model tripped
        assert view["degraded"] is True
        assert view["reachable"] is False
        assert view["governance_state"] == "degraded"

    def test_unconfigured_provider_state(self):
        class UnconfiguredProvider(StubGovernanceProvider):
            def status(self) -> ProviderStatus:
                return ProviderStatus.UNCONFIGURED

        router = _router(UnconfiguredProvider(), _REASONING)
        view = router.list_models()[0]
        assert view["governance_state"] == "unconfigured"
        assert view["reachable"] is False
        assert view["unavailable"] is False  # distinct from provider-down

    def test_missing_provider_is_unavailable(self):
        router = _router(StubGovernanceProvider(), _REASONING)
        router._providers = {}  # no adapter for the model's kind
        view = router.list_models()[0]
        assert view["provider_status"] == "unavailable"
        assert view["unavailable"] is True
        assert view["governance_state"] == "unavailable"

    def test_stale_verification_is_not_verified_free(self):
        """Mission 07: verified-free requires RECENT evidence - a model
        whose live verification is older than the stale window is
        flagged stale and does NOT count as verified-free."""
        import datetime

        ancient = _REASONING.model_copy(
            update={
                "verified_at": datetime.datetime.now(datetime.UTC)
                - datetime.timedelta(days=400),
            }
        )
        router = _router(StubGovernanceProvider(), ancient)
        view = router.list_models()[0]
        assert view["stale"] is True
        assert view["verified_free"] is False, (
            "stale evidence must not back verified-free"
        )
        assert view["configured"] is True  # still in the roster
        assert view["reachable"] is True    # reachability is separate

    def test_unverified_model_is_configured_but_not_verified_free(self):
        router = _router(StubGovernanceProvider(), _REASONING)  # no verified_at
        view = router.list_models()[0]
        assert view["configured"] is True
        assert view["verified_free"] is False
        assert view["reachable"] is True  # reachable regardless of evidence debt

    def test_default_roster_both_models_verified_free(self):
        provider = StubGovernanceProvider()
        from moneypulator.ai.roster import DEFAULT_ROSTER

        roster = type("R", (), {"models": list(DEFAULT_ROSTER.models)})
        from moneypulator.ai.contracts import ProviderKind

        router = AIRouter(
            roster, {ProviderKind.ZAI_CLI: provider}
        )  # type: ignore[arg-type]
        for view in router.list_models():
            assert view["configured"] is True
            assert view["verified_free"] is True, (
                f"{view['model_id']} must carry live free-tier evidence"
            )
            assert view["governance_state"] in ("reachable", "unavailable")


# --------------------------------------------------------------------- #
# Capability negotiation + typed capability-unavailable
# --------------------------------------------------------------------- #


class TestCapabilityNegotiation:
    def test_every_task_kind_has_deterministic_requirements(self) -> None:
        from moneypulator.ai.contracts import TASK_REQUIREMENTS

        for kind in TaskKind:
            assert kind in TASK_REQUIREMENTS
            assert TASK_REQUIREMENTS[kind], f"{kind} needs requirements"

    def test_negotiation_satisfied_for_supported_kinds(self) -> None:
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING, _TOOLCALL)
        assert router.negotiate(TaskKind.PLANNER).satisfied
        assert router.negotiate(TaskKind.TOOL_CALLING).satisfied
        assert router.negotiate(TaskKind.DOCUMENT_SYNTHESIS).satisfied

    def test_long_context_negotiation_is_honestly_unavailable(self) -> None:
        """No roster model claims verified long-context support - the
        negotiation must say so instead of guessing a context window."""
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING, _TOOLCALL)
        negotiation = router.negotiate(TaskKind.LONG_CONTEXT)
        assert negotiation.satisfied is False
        assert negotiation.fallback == "local_extraction_and_deterministic_tools_only"
        assert "capabilities" in negotiation.reason

    def test_vision_negotiation_unavailable_without_vision_model(self) -> None:
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING, _TOOLCALL)  # no vision model
        negotiation = router.negotiate(TaskKind.VISION)
        assert negotiation.satisfied is False
        assert negotiation.fallback == "local_extraction_and_deterministic_tools_only"

    def test_service_run_turn_raises_typed_capability_unavailable(
        self, session_factory
    ) -> None:
        provider = StubGovernanceProvider()
        router = _router(provider, _REASONING, _TOOLCALL)
        service = AIService(router, EventBus())
        with session_factory() as db, pytest.raises(AIUnavailableError) as excinfo:
            service.run_turn(
                db,
                user_id="gov-test",
                messages=[{"role": "user", "content": "analyze this book"}],
                task_kind=TaskKind.LONG_CONTEXT,
            )
        assert excinfo.value.code == AIErrorCode.AI_CAPABILITY_UNAVAILABLE
        details = excinfo.value.details or {}
        assert details["fallback"] == "local_extraction_and_deterministic_tools_only"
        assert details["negotiation"]["task_kind"] == "long_context"
        # Negotiation failed fast: the provider was never called.
        assert provider.complete_calls == 0


# --------------------------------------------------------------------- #
# Probe endpoint contract (test app; no live provider is touched)
# --------------------------------------------------------------------- #


class TestProbeEndpointContract:
    """HTTP contract for the operator probe endpoint. The app is the real
    platform; only app.state.ai_router is swapped for a stub-governance
    router so NO live provider call happens."""

    def test_probe_endpoint_requires_auth(self, client, monkeypatch) -> None:
        response = client.post("/api/v1/ai/probe?force=true")
        assert response.status_code == 401

    def test_probe_endpoint_returns_bounded_result(
        self, client, alice, monkeypatch
    ) -> None:
        stub_router = _router(StubGovernanceProvider(), _REASONING)
        monkeypatch.setattr(
            client.app.state, "ai_router", stub_router, raising=False
        )
        response = client.post("/api/v1/ai/probe?force=true", headers=auth(alice))
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["providers"]["zai_cli"]["status"] == "succeeded"
        assert "cooldown" in payload["note"]
