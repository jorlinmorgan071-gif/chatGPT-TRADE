"""AI router: free-model gating, selection, fallback, honest unavailability.

All deterministic - providers are test stubs (clearly named, test-only).
Live z-ai verification lives in test_ai_live.py behind the opt-in marker.
"""

from __future__ import annotations

import pytest

from moneypulator.ai.contracts import (
    AIErrorCode,
    CompletionRequest,
    CompletionResult,
    ModelCapability,
    ModelDescriptor,
    ProviderKind,
    ProviderStatus,
    UsageMetadata,
)
from moneypulator.ai.roster import DEFAULT_ROSTER, Roster
from moneypulator.ai.router import AIRouter, AIUnavailableError
from moneypulator.errors import AppError


class StubProvider:
    """TEST-ONLY provider stub (never production code)."""

    def __init__(
        self,
        *,
        status: ProviderStatus = ProviderStatus.OPERATIONAL,
        responders: dict[str, object] | None = None,
        fail_with: AppError | None = None,
    ) -> None:
        self.status_value = status
        self.responders = responders or {}
        self.fail_with = fail_with
        self.calls: list[str] = []

    def status(self) -> ProviderStatus:
        return self.status_value

    def complete(self, model, request) -> CompletionResult:
        self.calls.append(model.model_id)
        if self.fail_with is not None:
            raise self.fail_with
        responder = self.responders.get(model.model_id)
        if responder is None:
            text = f"response-from-{model.model_id}"
        elif callable(responder):
            text = responder(request)
        else:
            text = str(responder)
        return CompletionResult(
            text=text,
            provider=model.provider,
            model_id=model.model_id,
            usage=UsageMetadata(prompt_tokens=10, completion_tokens=5),
            latency_ms=5,
        )


def _model(model_id: str, capabilities: set, *, free: bool = True,
           priority: int = 10, context: int | None = None) -> ModelDescriptor:
    return ModelDescriptor(
        model_id=model_id,
        provider="stub",
        kind=ProviderKind.ZAI_CLI,  # any kind; the router is kind-agnostic
        capabilities=frozenset(capabilities),
        free_tier=free,
        context_limit_tokens=context,
        source="test fixture",
        priority=priority,
    )


class TestFreeTierHardGate:
    def test_paid_models_never_route(self):
        roster = Roster(models=[
            _model("paid-pro", {ModelCapability.REASONING}, free=False),
        ])
        router = AIRouter(roster, {ProviderKind.ZAI_CLI: StubProvider()})
        with pytest.raises(AIUnavailableError) as exc_info:
            router.complete(CompletionRequest(
                messages=[{"role": "user", "content": "hi"}],
                capabilities=frozenset({ModelCapability.REASONING}),
            ))
        assert exc_info.value.code == AIErrorCode.AI_UNCONFIGURED

    def test_mixed_roster_skips_paid_even_when_healthy(self):
        paid = _model("paid-pro", {ModelCapability.REASONING}, free=False,
                      priority=1)
        free = _model("free-mini", {ModelCapability.REASONING}, priority=50)
        router = AIRouter(
            Roster(models=[paid, free]),
            {ProviderKind.ZAI_CLI: StubProvider()},
        )
        result, decision = router.complete(CompletionRequest(
            messages=[{"role": "user", "content": "hi"}],
            capabilities=frozenset({ModelCapability.REASONING}),
        ))
        assert result.model_id == "free-mini"
        assert all(a.model_id != "paid-pro" for a in decision.attempts)


class TestSelectionPolicy:
    def test_capability_match_selects_vision_model(self):
        roster = Roster(models=[
            _model("text-only", {ModelCapability.REASONING}),
            _model("vision-flash", {ModelCapability.VISION,
                                    ModelCapability.REASONING}),
        ])
        router = AIRouter(roster, {ProviderKind.ZAI_CLI: StubProvider()})
        result, _ = router.complete(CompletionRequest(
            messages=[{"role": "user", "content": "see this"}],
            capabilities=frozenset({ModelCapability.VISION}),
        ))
        assert result.model_id == "vision-flash"

    def test_missing_capability_is_honest_no_free_model(self):
        roster = Roster(models=[
            _model("text-only", {ModelCapability.REASONING}),
        ])
        router = AIRouter(roster, {ProviderKind.ZAI_CLI: StubProvider()})
        with pytest.raises(AIUnavailableError) as exc_info:
            router.complete(CompletionRequest(
                messages=[{"role": "user", "content": "hi"}],
                capabilities=frozenset({ModelCapability.VISION}),
            ))
        assert exc_info.value.code == AIErrorCode.AI_NO_FREE_MODEL

    def test_verified_context_limit_filters_candidates(self):
        roster = Roster(models=[
            _model("small-ctx", {ModelCapability.REASONING}, context=100),
            _model("big-ctx", {ModelCapability.REASONING}, context=1_000_000),
        ])
        router = AIRouter(roster, {ProviderKind.ZAI_CLI: StubProvider()})
        result, _ = router.complete(
            CompletionRequest(
                messages=[{"role": "user", "content": "x" * 4_000}],
                capabilities=frozenset({ModelCapability.REASONING}),
            ),
            estimated_prompt_tokens=1000,
        )
        assert result.model_id == "big-ctx"

    def test_unhealthy_provider_excluded(self):
        roster = Roster(models=[
            _model("sick-model", {ModelCapability.REASONING}),
        ])
        router = AIRouter(
            roster,
            {ProviderKind.ZAI_CLI: StubProvider(status=ProviderStatus.UNAVAILABLE)},
        )
        with pytest.raises(AIUnavailableError) as exc_info:
            router.complete(CompletionRequest(
                messages=[{"role": "user", "content": "hi"}],
                capabilities=frozenset({ModelCapability.REASONING}),
            ))
        assert exc_info.value.code == AIErrorCode.AI_PROVIDER_FAILURE

    def test_list_models_reports_honest_statuses(self):
        roster = Roster(models=[
            _model("ok-model", {ModelCapability.REASONING}),
            _model("paid-model", {ModelCapability.REASONING}, free=False),
        ])
        router = AIRouter(
            roster,
            {ProviderKind.ZAI_CLI: StubProvider(status=ProviderStatus.DEGRADED)},
        )
        view = {m["model_id"]: m for m in router.list_models()}
        assert view["ok-model"]["provider_status"] == "degraded"
        assert view["paid-model"]["routing_eligible"] is False


class TestDeterministicFallback:
    def test_failure_falls_back_to_next_free_model(self):
        failing = _model("first-choice", {ModelCapability.REASONING}, priority=1)
        working = _model("second-choice", {ModelCapability.REASONING}, priority=2)
        providers = {
            ProviderKind.ZAI_CLI: StubProvider(fail_with=AppError(
                "boom", code="provider_failure", http_status=503
            )),
        }
        # Two kinds so the second model uses a different (working) provider.
        roster = Roster(models=[failing, working])
        working_provider = StubProvider()
        providers[ProviderKind.OPENAI_COMPAT] = working_provider
        working = working.model_copy(
            update={"kind": ProviderKind.OPENAI_COMPAT, "provider": "stub2"}
        )
        roster = Roster(models=[failing, working])
        router = AIRouter(roster, providers)

        result, decision = router.complete(CompletionRequest(
            messages=[{"role": "user", "content": "hi"}],
            capabilities=frozenset({ModelCapability.REASONING}),
        ))
        assert result.model_id == "second-choice"
        assert [a.status for a in decision.attempts] == ["failed", "succeeded"]
        assert decision.attempts[0].error_code == "provider_failure"

    def test_all_fail_is_honest_with_history(self):
        roster = Roster(models=[
            _model("a", {ModelCapability.REASONING}, priority=1),
            _model("b", {ModelCapability.REASONING}, priority=2),
        ])
        router = AIRouter(roster, {
            ProviderKind.ZAI_CLI: StubProvider(fail_with=AppError(
                "down", code="provider_failure", http_status=503
            )),
        })
        with pytest.raises(AIUnavailableError) as exc_info:
            router.complete(CompletionRequest(
                messages=[{"role": "user", "content": "hi"}],
                capabilities=frozenset({ModelCapability.REASONING}),
            ))
        details = exc_info.value.details or {}
        assert len(details["attempts"]) == 2

    def test_default_roster_only_contains_verified_free_models(self):
        for model in DEFAULT_ROSTER.models:
            assert model.free_tier is True
            assert model.source  # provenance is mandatory
            assert "observed live" in model.source or "docs" in model.source


class TestRoutingDecisionShape:
    def test_decision_records_requested_capabilities_and_reason(self):
        router = AIRouter(DEFAULT_ROSTER, {
            ProviderKind.ZAI_CLI: StubProvider(),
            ProviderKind.OPENAI_COMPAT: StubProvider(
                status=ProviderStatus.UNCONFIGURED
            ),
        })
        _, decision = router.complete(CompletionRequest(
            messages=[{"role": "user", "content": "hi"}],
            capabilities=frozenset({ModelCapability.REASONING}),
        ))
        assert decision.requested_capabilities == ["reasoning"]
        assert "free" in decision.reason
        assert decision.selected is not None
        assert decision.attempts[-1].status == "succeeded"
