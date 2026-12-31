"""Provider-independent AI router: free models only, deterministic order.

Selection policy (fully deterministic, recorded in every decision):

1. HARD GATE: only models with ``free_tier=True`` are ever considered.
   A paid model in the roster is structurally un-routable. There is no
   paid fallback, by construction.
2. Capability filter: candidate must provide EVERY requested capability.
3. Context filter: models with a VERIFIED context limit smaller than the
   estimated prompt size are skipped (unknown limits are not guessed).
4. Health filter: providers whose adapter reports a non-operational
   status are skipped, as are models with an OPEN circuit breaker
   (Mission 05 §1: consecutive failures / rate limits open a circuit for
   a bounded cooldown; the next attempt after the cooldown is a real
   half-open trial). Unless unhealthy-only would leave nothing, in
   which case the router fails honestly with ``ai_unconfigured`` /
   ``ai_no_free_model``.
5. Order: capability-superset models first (fewest extras = most
   specialised), then lower ``priority`` value, then stable model id.
6. Fallback: candidates are tried in that exact order; a failed
   candidate moves the router to the NEXT FREE MODEL - never to a paid
   one - and every attempt is recorded in the RoutingDecision.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Protocol

from ..errors import AppError
from ..observability.metrics import METRICS
from .contracts import (
    TASK_REQUIREMENTS,
    AIErrorCode,
    CapabilityNegotiation,
    CompletionRequest,
    CompletionResult,
    ModelCapability,
    ModelDescriptor,
    ProviderStatus,
    RoutingAttempt,
    RoutingDecision,
    TaskKind,
)

if TYPE_CHECKING:
    from ..config import Settings
    from .roster import Roster


class ProviderAdapter(Protocol):
    """Structural type every provider adapter satisfies."""

    def status(self) -> ProviderStatus: ...

    def complete(
        self, model: ModelDescriptor, request: CompletionRequest
    ) -> CompletionResult: ...

    def probe(self, model: ModelDescriptor) -> None:
        """Optional active health probe (bounded, quota-consuming).

        Adapters without a real probe signal are skipped by the router;
        a probe never fabricates health - failures raise classified
        errors exactly like real completions.
        """
        ...


class AIUnavailableError(AppError):
    """Honest failure: no eligible free model / provider unavailable."""

    def __init__(self, code: str, message: str, details: dict | None = None) -> None:
        super().__init__(message, code=code, http_status=503, details=details)


#: Governance defaults used when no Settings are supplied (tests).
_DEFAULT_THRESHOLD = 3
_DEFAULT_CIRCUIT_S = 60.0
_DEFAULT_RATE_LIMIT_S = 120.0
_DEFAULT_PROBE_COOLDOWN_S = 300.0
_DEFAULT_STALE_DAYS = 30


class _ModelHealth:
    """Per-model learned health (passive traffic + bounded probes)."""

    __slots__ = (
        "consecutive_failures", "circuit_open_until", "last_error_code",
        "last_error_at", "last_success_at",
    )

    def __init__(self) -> None:
        self.consecutive_failures: int = 0
        #: Monotonic deadline while the circuit stays open (None = closed).
        self.circuit_open_until: float | None = None
        self.last_error_code: str | None = None
        self.last_error_at: float | None = None
        self.last_success_at: float | None = None


class AIRouter:
    def __init__(
        self,
        roster: Roster,
        providers: dict[str, ProviderAdapter],
        settings: Settings | None = None,
    ) -> None:
        self._models: list[ModelDescriptor] = list(roster.models)
        self._providers = providers
        self._lock = threading.Lock()
        # Health learned from real calls + bounded probes, per model id.
        self._health: dict[str, _ModelHealth] = {
            m.model_id: _ModelHealth() for m in self._models
        }
        # Bounded active probing: last probe time per provider kind.
        self._last_probe_at: dict[str, float] = {}
        self._last_probe_result: dict[str, dict] = {}
        s = settings
        self._threshold = (
            s.ai_circuit_failure_threshold if s else _DEFAULT_THRESHOLD
        )
        self._circuit_s = s.ai_circuit_open_seconds if s else _DEFAULT_CIRCUIT_S
        self._rate_limit_s = (
            s.ai_rate_limit_cooldown_seconds if s else _DEFAULT_RATE_LIMIT_S
        )
        self._probe_cooldown_s = (
            s.ai_probe_cooldown_seconds if s else _DEFAULT_PROBE_COOLDOWN_S
        )
        self._stale_days = s.ai_roster_stale_days if s else _DEFAULT_STALE_DAYS

    # ------------------------------------------------------------------ #
    # Discovery
    # ------------------------------------------------------------------ #

    def list_models(self) -> list[dict]:
        """Roster view for the API: descriptors + live governance status."""
        import datetime as _dt

        view = []
        stale_cutoff = (
            _dt.datetime.now(_dt.UTC)
            - _dt.timedelta(days=self._stale_days)
        )
        for model in self._models:
            provider = self._providers.get(model.kind)
            status = provider.status() if provider is not None else None
            with self._lock:
                health = self._health.get(model.model_id) or _ModelHealth()
                circuit_open = (
                    health.circuit_open_until is not None
                    and health.circuit_open_until > time.monotonic()
                )
                circuit_state = "open" if circuit_open else "closed"
                last_success = health.last_success_at
                last_error_code = health.last_error_code
                probe_result = self._last_probe_result.get(str(model.kind))
            stale = (
                model.verified_at is not None and model.verified_at < stale_cutoff
            )
            # Mission 06 governance states - explicit, deterministic:
            # configured (in the roster), verified_free (free-tier
            # evidence recorded), reachable (provider operational AND
            # circuit closed), degraded (operational but circuit open),
            # unavailable (provider down). Presence in the roster is
            # never treated as proof of health.
            status_value = str(status) if status else "unavailable"
            if status_value in ("unavailable", "unconfigured"):
                governance_state = status_value
            elif circuit_open:
                governance_state = "degraded"
            else:
                governance_state = "reachable"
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
                    "verified_at": (
                        model.verified_at.isoformat()
                        if model.verified_at else None
                    ),
                    "observed_quota": model.observed_quota,
                    "stale": stale,
                    "provider_status": status_value,
                    "circuit_state": circuit_state,
                    "last_error_code": last_error_code,
                    "last_success_at": last_success,
                    "last_probe": probe_result,
                    "routing_eligible": model.free_tier,
                    # Five-state governance (Mission 06):
                    "configured": True,
                    # Recent evidence REQUIRED: a free-tier entry whose
                    # live verification is older than the stale window is
                    # flagged stale and does NOT count as verified-free
                    # (Mission 07: verified-free is backed by RECENT
                    # evidence, never inferred from roster membership).
                    "verified_free": (
                        model.free_tier
                        and model.verified_at is not None
                        and not stale
                    ),
                    "reachable": governance_state == "reachable",
                    "degraded": governance_state == "degraded",
                    "unavailable": governance_state == "unavailable",
                    "governance_state": governance_state,
                }
            )
        return view

    # ------------------------------------------------------------------ #
    # Public introspection (governance/verification tooling)
    # ------------------------------------------------------------------ #

    def get_descriptor(self, model_id: str) -> ModelDescriptor:
        """Roster descriptor by exact model id (raises if absent)."""
        for model in self._models:
            if model.model_id == model_id:
                return model
        raise KeyError(f"model not in roster: {model_id}")

    @property
    def providers(self) -> dict[str, ProviderAdapter]:
        """The provider adapters by kind (read-only view for callers
        that pin a specific model, e.g. verification sweeps)."""
        return dict(self._providers)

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
            if not include_unhealthy and self._circuit_is_open(model.model_id):
                continue  # circuit breaker: skip until the cooldown passes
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
                self._note_failure(model.model_id, exc.code)
                METRICS.note_provider_attempt(
                    model_id=model.model_id, status="failed",
                    latency_ms=None, error_code=exc.code,
                )
                last_error = exc
                continue  # next FREE model - never a paid fallback
            attempt.status = "succeeded"
            attempt.latency_ms = result.latency_ms
            decision.attempts.append(attempt)
            self._note_success(model.model_id)
            METRICS.note_provider_attempt(
                model_id=model.model_id, status="succeeded",
                latency_ms=result.latency_ms, error_code=None,
            )
            METRICS.note_model_selection(model.model_id)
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
    # Capability negotiation (Mission 05 §1)
    # ------------------------------------------------------------------ #

    def negotiate(
        self,
        task_kind: TaskKind,
        *,
        estimated_prompt_tokens: int | None = None,
    ) -> CapabilityNegotiation:
        """Typed answer to 'can any FREE model satisfy this task kind?'

        Deterministic: same inputs, same answer. Never considers paid
        models. When unsatisfied the only sanctioned fallback is local
        extraction / deterministic tools - never a paid model.
        """
        required = TASK_REQUIREMENTS[task_kind]
        candidates = self._eligible(
            required, estimated_prompt_tokens, include_unhealthy=False
        )
        if candidates:
            return CapabilityNegotiation(
                task_kind=task_kind,
                required_capabilities=sorted(str(c) for c in required),
                satisfied=True,
                candidate_model_ids=[m.model_id for m in candidates],
                reason="free models available for this task kind",
            )
        # WHY unsatisfied - honest, typed, never a paid suggestion.
        any_free = any(m.free_tier for m in self._models)
        any_capable = any(
            required.issubset(m.capabilities) for m in self._models if m.free_tier
        )
        if not any_free:
            reason = "no free-tier model is configured in the roster"
        elif not any_capable:
            reason = (
                "no free model declares the capabilities this task kind "
                "requires: " + ", ".join(sorted(str(c) for c in required))
            )
        else:
            reason = (
                "free models with the required capabilities exist but are "
                "currently not operational or have open circuits"
            )
        return CapabilityNegotiation(
            task_kind=task_kind,
            required_capabilities=sorted(str(c) for c in required),
            satisfied=False,
            fallback="local_extraction_and_deterministic_tools_only",
            reason=reason,
        )

    # ------------------------------------------------------------------ #
    # Learned health + circuit breaker (Mission 05 §1)
    # ------------------------------------------------------------------ #

    def _circuit_is_open(self, model_id: str) -> bool:
        with self._lock:
            health = self._health.get(model_id)
            if health is None or health.circuit_open_until is None:
                return False
            if health.circuit_open_until <= time.monotonic():
                # Cooldown elapsed: half-open - the next real attempt
                # (which records success/failure) becomes the trial.
                health.circuit_open_until = None
                return False
            return True

    def _note_failure(self, model_id: str, error_code: str | None = None) -> None:
        with self._lock:
            health = self._health.setdefault(model_id, _ModelHealth())
            health.consecutive_failures += 1
            health.last_error_code = error_code
            health.last_error_at = time.time()
            if health.consecutive_failures >= self._threshold:
                # Rate-limited models cool down longer: no official reset
                # window is documented, so this is a conservative backoff.
                cooldown = (
                    self._rate_limit_s
                    if error_code == "rate_limited"
                    else self._circuit_s
                )
                health.circuit_open_until = time.monotonic() + cooldown

    def _note_success(self, model_id: str) -> None:
        with self._lock:
            health = self._health.setdefault(model_id, _ModelHealth())
            health.consecutive_failures = 0
            health.circuit_open_until = None
            health.last_success_at = time.time()

    # ------------------------------------------------------------------ #
    # Bounded active probes (Mission 05 §1)
    # ------------------------------------------------------------------ #

    def probe_providers(self, *, force: bool = False) -> dict:
        """Actively probe providers, cooldown-bounded (quota protection).

        Passive health from real traffic is primary; this is the
        operator-triggered recovery path. Within the cooldown window a
        cached result is returned and NO call is made (unless ``force``).
        Probe outcomes feed the circuit state: success closes circuits
        for that provider's models, failures open them.
        """
        results: dict[str, dict] = {}
        for kind, provider in self._providers.items():
            kind_key = str(kind)
            now = time.monotonic()
            cached = self._last_probe_result.get(kind_key)
            if (
                not force
                and cached is not None
                and (now - self._last_probe_at.get(kind_key, 0.0))
                < self._probe_cooldown_s
            ):
                results[kind_key] = {**cached, "bounded": "cooldown"}
                continue
            probe_model = next(
                (m for m in self._models if m.kind == kind and m.free_tier), None
            )
            if probe_model is None or not hasattr(provider, "probe"):
                results[kind_key] = {
                    "status": "skipped",
                    "reason": "no probeable free model for this provider",
                }
                continue
            self._last_probe_at[kind_key] = now
            started = time.monotonic()
            try:
                provider.probe(probe_model)
            except AppError as exc:
                outcome = {
                    "status": "failed",
                    "error_code": exc.code,
                    "error_message": (exc.message or "")[:200],
                    "latency_ms": int((time.monotonic() - started) * 1000),
                }
                for m in self._models:
                    if m.kind == kind:
                        self._note_failure(m.model_id, exc.code)
            except Exception as exc:  # noqa: BLE001 - honest classification
                outcome = {
                    "status": "failed",
                    "error_code": "provider_failure",
                    "error_message": str(exc)[:200],
                    "latency_ms": int((time.monotonic() - started) * 1000),
                }
                for m in self._models:
                    if m.kind == kind:
                        self._note_failure(m.model_id, "provider_failure")
            else:
                outcome = {
                    "status": "succeeded",
                    "latency_ms": int((time.monotonic() - started) * 1000),
                }
                for m in self._models:
                    if m.kind == kind:
                        self._note_success(m.model_id)
            with self._lock:
                self._last_probe_result[kind_key] = outcome
            results[kind_key] = dict(outcome)
        return results

    def health_summary(self) -> dict:
        provider_states = {
            str(kind): provider.status().value
            for kind, provider in self._providers.items()
        }
        with self._lock:
            failures = {
                mid: h.consecutive_failures
                for mid, h in self._health.items()
                if h.consecutive_failures
            }
            open_circuits = sorted(
                mid for mid, h in self._health.items()
                if h.circuit_open_until is not None
                and h.circuit_open_until > time.monotonic()
            )
        return {
            "roster_models": len(self._models),
            "free_models": sum(1 for m in self._models if m.free_tier),
            "providers": provider_states,
            "consecutive_failures": failures,
            "open_circuits": open_circuits,
        }
