"""Conversation and message endpoints (memory engine, user-isolated)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import ValidationError

from ...errors import AppError, ErrorCode
from ...memory.service import MemoryService
from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, committing, require
from ..schemas import (
    AddMessageRequest,
    ConversationOut,
    CreateConversationRequest,
    ListEnvelope,
    MessageOut,
    SpecialistEvidence,
)

router = APIRouter(
    prefix="/api/v1/conversations",
    tags=["conversations"],
    dependencies=[Depends(require(Permission.CONVERSATIONS_READ))],
)


@router.post("", response_model=ConversationOut, status_code=201)
@committing
def create_conversation(
    body: CreateConversationRequest, db: DbDep, principal: PrincipalDep
) -> ConversationOut:
    _require_write(principal)
    conversation = MemoryService().create_conversation(
        db, user_id=principal.user_id, title=body.title
    )
    return _conversation_out(conversation)


@router.get("", response_model=ListEnvelope)
def list_conversations(
    db: DbDep,
    principal: PrincipalDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ListEnvelope:
    rows = MemoryService().list_conversations(
        db, user_id=principal.user_id, limit=limit, offset=offset
    )
    return ListEnvelope(
        items=[_conversation_out(c) for c in rows], limit=limit, offset=offset
    )


@router.get("/{conversation_id}", response_model=ConversationOut)
def get_conversation(
    conversation_id: str, db: DbDep, principal: PrincipalDep
) -> ConversationOut:
    conversation = MemoryService().get_conversation(
        db, user_id=principal.user_id, conversation_id=conversation_id
    )
    return _conversation_out(conversation)


@router.post("/{conversation_id}/messages", response_model=MessageOut, status_code=201)
@committing
def add_message(
    conversation_id: str,
    body: AddMessageRequest,
    db: DbDep,
    principal: PrincipalDep,
) -> MessageOut:
    _require_write(principal)
    message = MemoryService().add_message(
        db,
        user_id=principal.user_id,
        conversation_id=conversation_id,
        role=body.role,
        content=body.content,
        metadata=body.metadata,
    )
    return _message_out(message)


@router.get("/{conversation_id}/messages", response_model=ListEnvelope)
def list_messages(
    conversation_id: str,
    db: DbDep,
    principal: PrincipalDep,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> ListEnvelope:
    rows = MemoryService().list_messages(
        db, user_id=principal.user_id, conversation_id=conversation_id,
        limit=limit, offset=offset,
    )
    return ListEnvelope(items=[_message_out(m) for m in rows], limit=limit, offset=offset)


def _require_write(principal) -> None:
    if "conversations:write" not in principal.permissions:
        from ...errors import ForbiddenError

        raise ForbiddenError("missing permission: conversations:write")


def _conversation_out(c) -> ConversationOut:
    return ConversationOut(
        id=c.id, title=c.title, status=c.status,
        created_at=c.created_at, updated_at=c.updated_at,
    )


def _message_out(m) -> MessageOut:
    _validate_persisted_evidence(m)
    return MessageOut(
        id=m.id, conversation_id=m.conversation_id, role=m.role,
        content=m.content, metadata=m.metadata_json, created_at=m.created_at,
    )


def _validate_persisted_evidence(m) -> None:
    """Strict read-boundary for persisted specialist evidence (R8).

    The platform writes ``specialist_evidence`` into assistant message
    metadata on agent turns. On read, every entry must validate against
    the STRICT wire schema — a malformed or foreign-vocabulary row is
    rejected LOUDLY with an actionable message (which role, which
    fields), never silently passed through to consumers.
    """
    metadata = m.metadata_json
    if not metadata or "specialist_evidence" not in metadata:
        return
    evidence_map = metadata["specialist_evidence"]
    if not isinstance(evidence_map, dict):
        raise AppError(
            "persisted specialist_evidence must be a mapping of role_id "
            f"to evidence objects; message {m.id} holds "
            f"{type(evidence_map).__name__}",
            code=ErrorCode.EVIDENCE_SCHEMA_VIOLATION,
            http_status=500,
            details={"message_id": m.id},
        )
    for role_id, payload in evidence_map.items():
        try:
            SpecialistEvidence.model_validate(payload)
        except ValidationError as exc:
            raise AppError(
                f"persisted specialist evidence for role {role_id!r} "
                f"(message {m.id}) violates the strict evidence schema: "
                f"{exc.errors(include_url=False)}",
                code=ErrorCode.EVIDENCE_SCHEMA_VIOLATION,
                http_status=500,
                details={"message_id": m.id, "role_id": role_id},
            ) from exc
