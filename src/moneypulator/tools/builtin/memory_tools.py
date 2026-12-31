"""Memory tools - give agents read/write access to the caller's OWN memory.

Cross-user access is impossible by construction: the user id comes from the
authenticated principal in the ToolContext, never from tool input.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ...errors import ForbiddenError
from ...memory.service import MemoryService
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus


class MemoryRecallInput(BaseModel):
    query: str = Field(min_length=1, max_length=255)
    kind: str | None = Field(default=None, max_length=32)
    limit: int = Field(default=10, ge=1, le=50)


class MemoryRecallTool(Tool[MemoryRecallInput]):
    name = "memory.recall"
    description = "Search the calling user's long-term memories by text query."
    input_model = MemoryRecallInput
    required_permissions = frozenset({Permission.MEMORY_READ, Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: MemoryRecallInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise ForbiddenError("memory.recall requires an authenticated user")
        service = MemoryService()
        memories = service.search_memories(
            ctx.db,
            user_id=ctx.user_id,
            query=payload.query,
            kind=payload.kind,
            limit=payload.limit,
        )
        return {
            "count": len(memories),
            "memories": [
                {
                    "id": m.id,
                    "kind": m.kind,
                    "title": m.title,
                    "content": m.content,
                    "tags": m.tags or [],
                    "importance": m.importance,
                    "created_at": m.created_at,
                }
                for m in memories
            ],
        }


class MemoryNoteInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=10000)
    kind: str = Field(default="note", max_length=32)
    tags: list[str] = Field(default_factory=list, max_length=16)


class MemoryNoteTool(Tool[MemoryNoteInput]):
    name = "memory.note"
    description = "Store a durable memory for the calling user (investigations, decisions, ...)."
    input_model = MemoryNoteInput
    required_permissions = frozenset({Permission.MEMORY_WRITE, Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: MemoryNoteInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise ForbiddenError("memory.note requires an authenticated user")
        service = MemoryService()
        memory = service.save_memory(
            ctx.db,
            user_id=ctx.user_id,
            title=payload.title,
            content=payload.content,
            kind=payload.kind,
            tags=payload.tags,
            source="tool",
        )
        return {"memory_id": memory.id, "kind": memory.kind, "title": memory.title}
