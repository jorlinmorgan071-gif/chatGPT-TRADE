"""AI provider and model contracts (Mission 04 §2).

Honesty rules encoded here:

- ``free_tier`` is a hard routing gate: the router never selects a model
  whose ``free_tier`` is false. Paid models cannot be configured into
  eligibility by accident.
- Model IDs exist in the roster ONLY with primary-source provenance
  (``source``): a live-observed response or official provider docs.
  Nothing is invented.
- ``context_limit_tokens`` may be ``None`` = not verified; the router
  treats that as "no context constraint claimed" rather than guessing.
- Usage metadata is whatever the provider actually returned - never
  estimated or fabricated.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..common import new_id, utcnow


class ModelCapability(StrEnum):
    REASONING = "reasoning"
    TOOL_CALLING = "tool_calling"   # supports the runtime's JSON tool protocol
    VISION = "vision"
    LONG_CONTEXT = "long_context"
    CODING = "coding"


class ProviderKind(StrEnum):
    ZAI_CLI = "zai_cli"             # Z.ai sandbox built-in (z-ai CLI / SDK)
    OPENAI_COMPAT = "openai_compat" # operator-wired OpenAI-compatible endpoint


class ProviderStatus(StrEnum):
    OPERATIONAL = "operational"
    UNCONFIGURED = "unconfigured"
    UNAVAILABLE = "unavailable"
    DEGRADED = "degraded"


class ModelDescriptor(BaseModel):
    """A routing-eligible model with verifiable provenance."""

    model_config = ConfigDict(extra="forbid")

    model_id: str
    provider: str
    kind: ProviderKind
    capabilities: frozenset[ModelCapability] = Field(default_factory=frozenset)
    free_tier: bool = True
    #: Verified maximum context window in tokens; None = not verified.
    context_limit_tokens: int | None = None
    #: Primary source: live-observed CLI/SDK response or official docs URL.
    source: str = Field(min_length=1)
    notes: str = ""
    priority: int = 100  # lower = preferred within equal capability matches
    #: When the model was last VERIFIED live (stale-roster detection).
    verified_at: datetime | None = None
    #: Observed quota/rate-limit behaviour, as witnessed - never invented
    #: or copied from marketing pages.
    observed_quota: str | None = None


class UsageMetadata(BaseModel):
    """Exactly what the provider reported - never estimated."""

    model_config = ConfigDict(extra="allow")

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class AIErrorCode:
    """Stable error codes for AI failures (honest, never fake success)."""

    AI_UNCONFIGURED = "ai_unconfigured"
    AI_NO_FREE_MODEL = "ai_no_free_model"
    #: Typed result when a task kind cannot be satisfied by any FREE
    #: model (capabilities/context) - callers may fall back to local
    #: extraction / deterministic tools only, never to a paid model.
    AI_CAPABILITY_UNAVAILABLE = "ai_capability_unavailable"
    AI_PROVIDER_FAILURE = "ai_provider_failure"
    AI_TIMEOUT = "ai_timeout"
    AI_RATE_LIMITED = "ai_rate_limited"
    AI_INVALID_RESPONSE = "ai_invalid_response"


class TaskKind(StrEnum):
    """What a caller needs a model FOR (capability negotiation, §1).

    Each kind maps to a deterministic minimum capability requirement;
    long-context/document-synthesis additionally rely on the router's
    verified-context-fit check rather than guessed limits.
    """

    PLANNER = "planner"
    TOOL_CALLING = "tool_calling"
    VISION = "vision"
    LONG_CONTEXT = "long_context"
    DOCUMENT_SYNTHESIS = "document_synthesis"


#: Deterministic per-task minimum requirements (provider-independent).
#: LONG_CONTEXT demands the explicit capability because context windows
#: are otherwise UNVERIFIED for the current roster - claiming long-context
#: support would be a guess, and negotiation says so honestly.
TASK_REQUIREMENTS: dict[TaskKind, frozenset[ModelCapability]] = {
    TaskKind.PLANNER: frozenset({ModelCapability.REASONING}),
    TaskKind.TOOL_CALLING: frozenset({ModelCapability.TOOL_CALLING}),
    TaskKind.VISION: frozenset({ModelCapability.VISION}),
    TaskKind.LONG_CONTEXT: frozenset({ModelCapability.LONG_CONTEXT}),
    TaskKind.DOCUMENT_SYNTHESIS: frozenset({ModelCapability.REASONING}),
}


class CapabilityNegotiation(BaseModel):
    """Typed answer to 'can any FREE model do this task?' (§1)."""

    task_kind: TaskKind
    required_capabilities: list[str]
    satisfied: bool
    candidate_model_ids: list[str] = Field(default_factory=list)
    #: When unsatisfied: the only sanctioned fallback - local
    #: extraction / deterministic tools. Never a paid model.
    fallback: str | None = None
    reason: str = ""


class CompletionRequest(BaseModel):
    messages: list[dict[str, str]] = Field(min_length=1)
    capabilities: frozenset[ModelCapability] = Field(default_factory=frozenset)
    max_output_tokens: int | None = None
    timeout_seconds: float | None = None


class CompletionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    provider: str
    model_id: str
    usage: UsageMetadata = Field(default_factory=UsageMetadata)
    latency_ms: int
    #: Provider-side request id when returned (provenance).
    provider_request_id: str | None = None
    finish_reason: str | None = None


class RoutingAttempt(BaseModel):
    """One candidate tried for a completion - full fallback history."""

    provider: str
    model_id: str
    status: str  # "selected" | "succeeded" | "failed"
    error_code: str | None = None
    error_message: str | None = None
    latency_ms: int | None = None


class RoutingDecision(BaseModel):
    """Provenance record persisted with every AI turn."""

    requested_capabilities: list[str]
    selected: RoutingAttempt | None = None
    attempts: list[RoutingAttempt] = Field(default_factory=list)
    #: Why this candidate order (deterministic policy summary).
    reason: str = ""


class AITurnRecord(BaseModel):
    """Persisted per-turn provenance (see the ai_turns table)."""

    id: str = Field(default_factory=lambda: new_id("ait"))
    trace_id: str
    user_id: str | None
    agent_id: str | None = None
    conversation_id: str | None = None
    provider: str | None = None
    model_id: str | None = None
    routing: RoutingDecision | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: int | None = None
    status: str = "started"   # started | succeeded | failed
    error_code: str | None = None
    error_message: str | None = None
    provider_request_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
