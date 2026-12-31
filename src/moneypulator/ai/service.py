"""AI service: turn lifecycle, provenance persistence and events.

Wraps the router with the platform's durability rules: every AI turn is
persisted to ``ai_turns`` (with routing decision, real usage metadata
and provider request id) and emits catalogue events. Failures are
persisted too - an honest ``AI_TURN_FAILED`` with the classified error
beats a fabricated success.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..common import new_trace_id
from ..db.models import AITurn
from ..errors import AppError
from ..events.ambient import bind_session
from ..events.contracts import EventName
from .contracts import (
    TASK_REQUIREMENTS,
    AIErrorCode,
    AITurnRecord,
    CompletionRequest,
    CompletionResult,
    ModelCapability,
    RoutingDecision,
    TaskKind,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..events.bus import EventBus
    from .router import AIRouter


def _capability_unavailable(negotiation) -> AppError:
    """Typed capability-unavailable error (Mission 05 §1)."""
    from .router import AIUnavailableError

    return AIUnavailableError(
        AIErrorCode.AI_CAPABILITY_UNAVAILABLE,
        (
            f"no free model can satisfy task kind '{negotiation.task_kind}': "
            f"{negotiation.reason}; sanctioned fallback: {negotiation.fallback}"
        ),
        details={
            "negotiation": negotiation.model_dump(mode="json"),
            "fallback": negotiation.fallback,
        },
    )


class AIService:
    def __init__(self, router: AIRouter, bus: EventBus) -> None:
        self._router = router
        self._bus = bus

    # ------------------------------------------------------------------ #
    # Turn execution with provenance
    # ------------------------------------------------------------------ #

    def run_turn(
        self,
        db: Session,
        *,
        user_id: str | None,
        messages: list[dict[str, str]],
        capabilities: frozenset[ModelCapability] = frozenset(),
        conversation_id: str | None = None,
        agent_id: str | None = None,
        timeout_seconds: float | None = None,
        task_kind: TaskKind | None = None,
    ) -> tuple[CompletionResult, AITurnRecord]:
        """Execute one AI turn; persist provenance either way.

        With ``task_kind`` set, capability negotiation runs FIRST and an
        unsatisfiable task fails fast with the typed
        ``ai_capability_unavailable`` code (details carry the
        negotiation record incl. the sanctioned local-only fallback).
        """
        if task_kind is not None:
            required = TASK_REQUIREMENTS[task_kind]
            if not required.issubset(capabilities):
                capabilities = capabilities | required
            negotiation = self._router.negotiate(
                task_kind,
                estimated_prompt_tokens=_estimate_tokens(messages),
            )
            if not negotiation.satisfied:
                raise _capability_unavailable(negotiation)
        trace_id = new_trace_id()
        record = AITurnRecord(
            trace_id=trace_id,
            user_id=user_id,
            conversation_id=conversation_id,
            agent_id=agent_id,
            status="started",
        )
        row = AITurn(**record.model_dump())
        db.add(row)
        # NO flush: an eager flush would hold the SQLite write lock across
        # the whole provider call. Events join this transaction via the
        # ambient binding and commit with it.
        with bind_session(db):
            self._bus.publish_new(
                EventName.AI_TURN_STARTED,
                producer="ai-core",
                correlation_id=trace_id,
                causation_id=conversation_id,
                actor_user_id=user_id,
                payload={"agent_id": agent_id, "row_id": row.id},
            )

        request = CompletionRequest(
            messages=messages,
            capabilities=capabilities,
            timeout_seconds=timeout_seconds,
        )
        try:
            result, decision = self._router.complete(
                request, estimated_prompt_tokens=_estimate_tokens(messages)
            )
        except AppError as exc:
            row.status = "failed"
            row.error_code = exc.code
            row.error_message = (exc.message or "")[:1000]
            with bind_session(db):
                self._bus.publish_new(
                    EventName.AI_TURN_FAILED,
                    producer="ai-core",
                    correlation_id=trace_id,
                    causation_id=conversation_id,
                    actor_user_id=user_id,
                    payload={"agent_id": agent_id, "error_code": exc.code},
                )
            raise

        record = _record_from_result(record, result, decision)
        row.provider = record.provider
        row.model_id = record.model_id
        row.routing = record.routing.model_dump(mode="json") if record.routing else None
        row.prompt_tokens = record.prompt_tokens
        row.completion_tokens = record.completion_tokens
        row.latency_ms = record.latency_ms
        row.status = "succeeded"
        row.provider_request_id = record.provider_request_id
        with bind_session(db):
            self._bus.publish_new(
                EventName.AI_TURN_COMPLETED,
                producer="ai-core",
                correlation_id=trace_id,
                causation_id=conversation_id,
                actor_user_id=user_id,
                payload={
                    "agent_id": agent_id,
                    "provider": result.provider,
                    "model_id": result.model_id,
                    "latency_ms": result.latency_ms,
                    "prompt_tokens": result.usage.prompt_tokens,
                    "completion_tokens": result.usage.completion_tokens,
                },
            )
        return result, record

    # ------------------------------------------------------------------ #
    # Read models
    # ------------------------------------------------------------------ #

    def turn_history(
        self, db: Session, *, user_id: str, conversation_id: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        """User-scoped provenance history (isolation enforced)."""
        from sqlalchemy import select

        stmt = select(AITurn).where(AITurn.user_id == user_id)
        if conversation_id:
            stmt = stmt.where(AITurn.conversation_id == conversation_id)
        stmt = stmt.order_by(AITurn.created_at.desc()).limit(limit).offset(offset)
        rows = db.scalars(stmt).all()
        return [
            {
                "id": row.id,
                "trace_id": row.trace_id,
                "conversation_id": row.conversation_id,
                "agent_id": row.agent_id,
                "provider": row.provider,
                "model_id": row.model_id,
                "routing": row.routing,
                "prompt_tokens": row.prompt_tokens,
                "completion_tokens": row.completion_tokens,
                "latency_ms": row.latency_ms,
                "status": row.status,
                "error_code": row.error_code,
                "provider_request_id": row.provider_request_id,
                "created_at": row.created_at,
            }
            for row in rows
        ]


def _record_from_result(
    record: AITurnRecord, result: CompletionResult, decision: RoutingDecision
) -> AITurnRecord:
    record.provider = result.provider
    record.model_id = result.model_id
    record.routing = decision
    record.prompt_tokens = result.usage.prompt_tokens
    record.completion_tokens = result.usage.completion_tokens
    record.latency_ms = result.latency_ms
    record.status = "succeeded"
    record.provider_request_id = result.provider_request_id
    return record


def _estimate_tokens(messages: list[dict[str, str]]) -> int | None:
    """Rough character-based estimate for context-fit filtering ONLY.

    Never persisted as usage - real usage comes from the provider.
    A ~4 chars/token heuristic is deliberately conservative.
    """
    total_chars = sum(len(m.get("content", "")) for m in messages)
    if total_chars == 0:
        return None
    return max(1, total_chars // 4)
