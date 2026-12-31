"""Provider-independent AI router: free models only, deterministic order.

Selection policy (fully deterministic, recorded in every decision):

1. HARD GATE: only models with ``free_tier=True`` are ever considered.
   A paid model in the roster is structurally un-routable. There is no
   paid fallback, by construction.
2. Capability filter: candidate must provide EVERY requested capability.
3. Context filter: models with a VERIFIED context limit smaller than the
   estimated prompt size are skipped (unknown limits are not guessed).
4. Health filter: providers whose adapter reports a non-operational
   status are skipped (unless unhealthy-only would leave nothing, in
   which case the router fails honestly with ``ai_unconfigured`` /
   ``ai_no_free_model``).
5. Order: capability-superset models first (fewest extras = most
   specialised), then lower ``priority`` value, then stable model id.
6. Fallback: candidates are tried in that exact order; a failed
   candidate moves the router to the NEXT FREE MODEL - never to a paid
   one - and every attempt is recorded in the RoutingDecision.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Protocol

from ..errors import AppError
from .contracts import (
    AIErrorCode,
    CompletionRequest,
    CompletionResult,
    ModelCapability,
    ModelDescriptor,
    ProviderStatus,
    RoutingAttempt,
    RoutingDecision,
)

if TYPE_CHECKING:
    from .roster import Roster


class ProviderAdapter(Protocol):
    """Structural type every provider adapter satisfies."""

    def status(self) -> ProviderStatus: ...

    def complete(
        self, model: ModelDescriptor, request: CompletionRequest
    ) -> CompletionResult: ...


class AIUnavailableError(AppError):
    """Honest failure: no eligible free model / provider unavailable."""

    def __init__(self, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(message, code=code, http_status=503, details=details)


class AIRouter:
    def __init__(self, roster: Roster, providers: dict[str, ProviderAdapter]) -> None:
        self._models: list[ModelDescriptor] = list(roster.models)
        self._providers = providers
        self._lock = threading.Lock()
        # Health learned from real calls (code -> consecutive failures).
        self._consecutive_failures: dict[str, int] = {}

    # ------------------------------------------------------------------ #
    # Discovery
    # ------------------------------------------------------------------ #

    def list_models(self) -> list[dict]:
        """Roster view for the API: descriptors + live provider status."""
        view = []
        for model in self._models:
            provider = self._providers.get(model.kind)
            status = provider.status() if provider is not None else None
            view.append(
                {
                    "model_id": model.model_id,
                    "provider": model.provider,
                    "kind": str(model.kind),
                    "capabilities": sorted(str(c) for c in model.capabilities),
                    "free_tier": model.free_tier,
                    "context_limit_tokens": model.context_limit_tokens,
                    "source": model.source,
                    "notes": model.notes,
                    "provider_status": str(status) if status else "unavailable",
                    "routing_eligible": model.free_tier,
                }
            )
        return view

    # ------------------------------------------------------------------ #
    # Routing
    # ------------------------------------------------------------------ #

    def _eligible(
        self,
        capabilities: frozenset[ModelCapability],
        estimated_prompt_tokens: int | None,
        include_unhealthy: bool,
    ) -> list[ModelDescriptor]:
        candidates: list[ModelDescriptor] = []
        for model in self._models:
            if not model.free_tier:
                continue  # hard gate - never route paid models
            if not capabilities.issubset(model.capabilities):
                continue
            if (
                estimated_prompt_tokens is not None
                and model.context_limit_tokens is not None
                and estimated_prompt_tokens > model.context_limit_tokens
            ):
                continue  # verified limit would be exceeded
            provider = self._providers.get(model.kind)
            if provider is None:
                continue
            status = provider.status()
            if status.value != "operational" and not include_unhealthy:
                continue
            candidates.append(model)

        def sort_key(model: ModelDescriptor):
            return (
                len(model.capabilities),   # most specialised first
                model.priority,            # then configured preference
                model.model_id,            # then stable tiebreak
            )

        return sorted(candidates, key=sort_key)

    def complete(
        self,
        request: CompletionRequest,
        *,
        estimated_prompt_tokens: int | None = None,
    ) -> tuple[CompletionResult, RoutingDecision]:
        """Run a completion with deterministic free-model fallback."""
        decision = RoutingDecision(
            requested_capabilities=sorted(str(c) for c in request.capabilities),
            reason=(
                "deterministic policy: free-tier hard gate -> capability "
                "superset match -> verified-context fit -> provider health "
                "-> (specialisation, priority, model id) -> fallback among "
                "free models only"
            ),
        )

        candidates = self._eligible(
            request.capabilities, estimated_prompt_tokens, include_unhealthy=False
        )
        if not candidates:
            # Honest state: distinguish "nothing configured" from
            # "configured but not free/capable/healthy".
            any_free = any(m.free_tier for m in self._models)
            any_capable = any(
                request.capabilities.issubset(m.capabilities)
                for m in self._models if m.free_tier
            )
            if not any_free:
                raise AIUnavailableError(
                    AIErrorCode.AI_UNCONFIGURED,
                    "no free-tier AI model is configured in the roster",
                )
            if not any_capable:
                raise AIUnavailableError(
                    AIErrorCode.AI_NO_FREE_MODEL,
                    "no free model provides the requested capabilities: "
                    + ", ".join(sorted(str(c) for c in request.capabilities)),
                )
            raise AIUnavailableError(
                AIErrorCode.AI_PROVIDER_FAILURE,
                "eligible free models exist but their providers are "
                "currently non-operational",
            )

        last_error: AppError | None = None
        for model in candidates:
            provider = self._providers[model.kind]
            attempt = RoutingAttempt(
                provider=model.provider, model_id=model.model_id, status="selected"
            )
            if decision.selected is None:
                decision.selected = attempt
            try:
                result = provider.complete(model, request)
            except AppError as exc:
                attempt.status = "failed"
                attempt.error_code = exc.code
                attempt.error_message = (exc.message or "")[:300]
                decision.attempts.append(attempt)
                self._note_failure(model.model_id)
                last_error = exc
                continue  # next FREE model - never a paid fallback
            attempt.status = "succeeded"
            attempt.latency_ms = result.latency_ms
            decision.attempts.append(attempt)
            self._note_success(model.model_id)
            return result, decision

        raise AIUnavailableError(
            (last_error.code if last_error else AIErrorCode.AI_PROVIDER_FAILURE),
            "all eligible free models failed: "
            + "; ".join(
                f"{a.model_id}({a.error_code})" for a in decision.attempts
            ),
            details={"attempts": [a.model_dump(mode="json") for a in decision.attempts]},
        )

    # ------------------------------------------------------------------ #
    # Learned health
    # ------------------------------------------------------------------ #

    def _note_failure(self, model_id: str) -> None:
        with self._lock:
            self._consecutive_failures[model_id] = (
                self._consecutive_failures.get(model_id, 0) + 1
            )

    def _note_success(self, model_id: str) -> None:
        with self._lock:
            self._consecutive_failures[model_id] = 0

    def health_summary(self) -> dict:
        provider_states = {
            str(kind): provider.status().value
            for kind, provider in self._providers.items()
        }
        return {
            "roster_models": len(self._models),
            "free_models": sum(1 for m in self._models if m.free_tier),
            "providers": provider_states,
            "consecutive_failures": dict(self._consecutive_failures),
        }
