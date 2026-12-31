"""Memory endpoints: create, search, inspect, correct, delete, export."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from ...memory.service import MemoryService
from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, committing, require
from ..schemas import ListEnvelope, MemoryOut, SaveMemoryRequest, UpdateMemoryRequest

router = APIRouter(
    prefix="/api/v1/memories",
    tags=["memories"],
    dependencies=[Depends(require(Permission.MEMORY_READ))],
)


@router.post("", response_model=MemoryOut, status_code=201)
@committing
def save_memory(
    body: SaveMemoryRequest, db: DbDep, principal: PrincipalDep
) -> MemoryOut:
    _require_write(principal)
    memory = MemoryService().save_memory(
        db,
        user_id=principal.user_id,
        title=body.title,
        content=body.content,
        kind=body.kind,
        tags=body.tags,
        importance=body.importance,
        source="api",
    )
    return _out(memory)


@router.get("", response_model=ListEnvelope)
def search_memories(
    db: DbDep,
    principal: PrincipalDep,
    q: str | None = Query(default=None, max_length=255),
    kind: str | None = Query(default=None, max_length=32),
    tag: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ListEnvelope:
    rows = MemoryService().search_memories(
        db, user_id=principal.user_id, query=q, kind=kind, tag=tag,
        limit=limit, offset=offset,
    )
    return ListEnvelope(items=[_out(m) for m in rows], limit=limit, offset=offset)


@router.get("/export", summary="Export the caller's full memory store as JSON")
def export_memories(db: DbDep, principal: PrincipalDep) -> JSONResponse:
    rows = MemoryService().export_memories(db, user_id=principal.user_id)
    return JSONResponse(
        {
            "user_id": principal.user_id,
            "count": len(rows),
            "memories": [_out(m).model_dump(mode="json") for m in rows],
        }
    )


@router.get("/{memory_id}", response_model=MemoryOut)
def get_memory(memory_id: str, db: DbDep, principal: PrincipalDep) -> MemoryOut:
    memory = MemoryService().get_memory(db, user_id=principal.user_id, memory_id=memory_id)
    return _out(memory)


@router.patch("/{memory_id}", response_model=MemoryOut, summary="Correct a memory")
@committing
def update_memory(
    memory_id: str,
    body: UpdateMemoryRequest,
    db: DbDep,
    principal: PrincipalDep,
) -> MemoryOut:
    _require_write(principal)
    memory = MemoryService().update_memory(
        db,
        user_id=principal.user_id,
        memory_id=memory_id,
        title=body.title,
        content=body.content,
        kind=body.kind,
        tags=body.tags,
        importance=body.importance,
    )
    return _out(memory)


@router.delete("/{memory_id}", status_code=204)
@committing
def delete_memory(memory_id: str, db: DbDep, principal: PrincipalDep) -> None:
    _require_write(principal)
    MemoryService().delete_memory(db, user_id=principal.user_id, memory_id=memory_id)


def _require_write(principal) -> None:
    if "memory:write" not in principal.permissions:
        from ...errors import ForbiddenError

        raise ForbiddenError("missing permission: memory:write")


def _out(m) -> MemoryOut:
    return MemoryOut(
        id=m.id, kind=m.kind, title=m.title, content=m.content,
        tags=list(m.tags or []), importance=m.importance, source=m.source,
        created_at=m.created_at, updated_at=m.updated_at,
    )
