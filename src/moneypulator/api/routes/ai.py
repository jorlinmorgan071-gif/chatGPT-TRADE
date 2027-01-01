"""AI core endpoints: model roster, provenance history, agent turns."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ...memory.service import MemoryService
from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, committing, require
from ..schemas import SpecialistEvidence

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])


@router.get(
    "/models",
    dependencies=[Depends(require(Permission.TOOLS_READ))],
    summary="Free-model roster with honest provider statuses and provenance.",
)
def list_models(request: Request) -> list[dict[str, Any]]:
    return request.app.state.ai_router.list_models()


class ProbeOut(BaseModel):
    providers: dict[str, Any]
    note: str = (
        "Active probes are cooldown-bounded (MONEYPULATOR_AI_PROBE_COOLDOWN_"
        "SECONDS); within the window the cached result is returned and no "
        "quota-consuming call is made. Passive health from real traffic "
        "remains the primary signal."
    )


@router.post(
    "/probe",
    response_model=ProbeOut,
    dependencies=[Depends(require(Permission.TOOLS_INVOKE))],
    summary=(
        "Operator-triggered active provider probe (bounded: one minimal "
        "real request per provider, cooldown-enforced server-side)."
    ),
)
def probe_providers(request: Request, force: bool = Query(default=False)) -> ProbeOut:
    return ProbeOut(providers=request.app.state.ai_router.probe_providers(force=force))


@router.get(
    "/turns",
    dependencies=[Depends(require(Permission.TOOLS_READ))],
    summary="The caller's AI-turn provenance history (routing, usage, models).",
)
def list_turns(
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    conversation_id: str | None = Query(default=None, max_length=44),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    history = request.app.state.ai_service.turn_history(
        db,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        limit=limit,
        offset=offset,
    )
    return {"items": history, "limit": limit, "offset": offset}


class AgentTurnRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)


class SpecialistOut(BaseModel):
    role_id: str
    status: str
    answer: str = ""
    tool_calls: list[dict[str, Any]] = []
    error_code: str | None = None
    error_message: str | None = None
    model_id: str | None = None
    provider: str | None = None
    #: Typed structured evidence (observed facts, deterministic
    #: calculations, interpretations, hypotheses, missing inputs, tool
    #: references and a runtime-derived quality label). STRICT at this
    #: boundary (extra keys rejected — Mission 10 · R8): a foreign
    #: vocabulary is never silently accepted; translation happens only
    #: in the clearly named integration adapter. None when the
    #: specialist failed.
    evidence: SpecialistEvidence | None = None


class AgentTurnResponse(BaseModel):
    conversation_id: str
    response: str
    planner_reasoning: str
    roles_used: list[str]
    specialists: list[SpecialistOut]
    disagreement: list[str]
    partial_failures: list[str]
    trace_ids: list[str]
    assistant_message_id: str
    #: Concrete veto message when the risk guardian blocked a trade
    #: proposal in this turn (None otherwise).
    risk_veto: str | None = None


@router.post(
    "/conversations/{conversation_id}/agent-turn",
    response_model=AgentTurnResponse,
    status_code=201,
    dependencies=[Depends(require(Permission.CONVERSATIONS_WRITE))],
    summary=(
        "Run one multi-agent AI turn: plan -> specialists (with validated, "
        "permission-checked tool calls) -> evidence-aware answer. Stores "
        "both messages; full provenance lands in ai_turns."
    ),
)
@committing
def run_agent_turn(
    conversation_id: str,
    body: AgentTurnRequest,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
) -> AgentTurnResponse:
    memory = MemoryService()
    # Ownership check (404 for other users' conversations).
    memory.get_conversation(
        db, user_id=principal.user_id, conversation_id=conversation_id
    )
    memory.add_message(
        db,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        role="user",
        content=body.message,
    )
    # Lock discipline: commit the user message now so the request
    # transaction does NOT hold the SQLite write lock across the
    # (potentially slow) agent turn; specialists run on their own
    # sessions and commit incrementally.
    db.commit()
    history_rows = memory.list_messages(
        db, user_id=principal.user_id, conversation_id=conversation_id, limit=50
    )
    history = [
        {"role": row.role, "content": row.content}
        for row in history_rows[:-1]  # exclude the message just added
    ]

    result = request.app.state.agent_runtime.run_turn(
        db,
        principal=principal,
        conversation_id=conversation_id,
        message=body.message,
        history=history,
    )

    assistant = memory.add_message(
        db,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        role="assistant",
        content=result.response,
        metadata={
            "roles_used": result.roles_used,
            "planner_reasoning": result.planner_reasoning,
            "disagreement": result.disagreement,
            "partial_failures": result.partial_failures,
            "trace_ids": result.trace_ids,
            "risk_veto": result.risk_veto,
            "specialist_evidence": {
                s.role_id: s.evidence.model_dump(mode="json")
                for s in result.specialists if s.evidence is not None
            },
        },
    )
    return AgentTurnResponse(
        conversation_id=conversation_id,
        response=result.response,
        planner_reasoning=result.planner_reasoning,
        roles_used=result.roles_used,
        specialists=[
            SpecialistOut(
                role_id=s.role_id,
                status=s.status,
                answer=s.answer,
                tool_calls=s.tool_calls,
                error_code=s.error_code,
                error_message=s.error_message,
                model_id=s.model_id,
                provider=s.provider,
                evidence=(
                    s.evidence.model_dump(mode="json")
                    if s.evidence is not None else None
                ),
            )
            for s in result.specialists
        ],
        disagreement=result.disagreement,
        partial_failures=result.partial_failures,
        trace_ids=result.trace_ids,
        assistant_message_id=assistant.id,
        risk_veto=result.risk_veto,
    )
