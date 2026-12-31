"""Memory engine: conversations, messages and long-term memories.

Isolation invariant: EVERY query filters by ``user_id``. A resource owned by
another user is indistinguishable from a nonexistent one (404, never 403 and
never data).
"""

from __future__ import annotations

from sqlalchemy import String, select, type_coerce
from sqlalchemy.orm import Session

from ..common import utcnow
from ..db.models import Conversation, Memory, Message
from ..errors import InvalidInputError, NotFoundError

MEMORY_KINDS = {"note", "preference", "investigation", "analysis", "decision", "journal"}
MESSAGE_ROLES = {"user", "assistant", "system", "tool"}


class MemoryService:
    # ------------------------------------------------------------------ #
    # Conversations
    # ------------------------------------------------------------------ #

    def create_conversation(self, db: Session, *, user_id: str, title: str) -> Conversation:
        conversation = Conversation(user_id=user_id, title=title)
        db.add(conversation)
        db.flush()
        return conversation

    def list_conversations(
        self, db: Session, *, user_id: str, limit: int = 50, offset: int = 0
    ) -> list[Conversation]:
        stmt = (
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(stmt))

    def get_conversation(self, db: Session, *, user_id: str, conversation_id: str) -> Conversation:
        conversation = db.get(Conversation, conversation_id)
        if conversation is None or conversation.user_id != user_id:
            raise NotFoundError("conversation not found")
        return conversation

    def add_message(
        self,
        db: Session,
        *,
        user_id: str,
        conversation_id: str,
        role: str,
        content: str,
        metadata: dict | None = None,
    ) -> Message:
        if role not in MESSAGE_ROLES:
            raise InvalidInputError(f"invalid message role: {role}",
                                    details={"allowed": sorted(MESSAGE_ROLES)})
        self.get_conversation(db, user_id=user_id, conversation_id=conversation_id)
        message = Message(
            conversation_id=conversation_id,
            user_id=user_id,
            role=role,
            content=content,
            metadata_json=metadata,
        )
        db.add(message)
        conversation = db.get(Conversation, conversation_id)
        if conversation is not None:
            conversation.updated_at = utcnow()
        db.flush()
        return message

    def list_messages(
        self, db: Session, *, user_id: str, conversation_id: str,
        limit: int = 200, offset: int = 0,
    ) -> list[Message]:
        self.get_conversation(db, user_id=user_id, conversation_id=conversation_id)
        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id, Message.user_id == user_id)
            .order_by(Message.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(stmt))

    # ------------------------------------------------------------------ #
    # Memories (long-term store)
    # ------------------------------------------------------------------ #

    def save_memory(
        self,
        db: Session,
        *,
        user_id: str,
        title: str,
        content: str,
        kind: str = "note",
        tags: list[str] | None = None,
        importance: int = 0,
        source: str = "user",
    ) -> Memory:
        if kind not in MEMORY_KINDS:
            raise InvalidInputError(f"invalid memory kind: {kind}",
                                    details={"allowed": sorted(MEMORY_KINDS)})
        memory = Memory(
            user_id=user_id,
            title=title,
            content=content,
            kind=kind,
            tags=tags or [],
            importance=importance,
            source=source,
        )
        db.add(memory)
        db.flush()
        return memory

    def _scoped(self, db: Session, user_id: str, memory_id: str) -> Memory:
        memory = db.get(Memory, memory_id)
        if memory is None or memory.user_id != user_id:
            raise NotFoundError("memory not found")
        return memory

    def get_memory(self, db: Session, *, user_id: str, memory_id: str) -> Memory:
        return self._scoped(db, user_id, memory_id)

    def update_memory(
        self,
        db: Session,
        *,
        user_id: str,
        memory_id: str,
        title: str | None = None,
        content: str | None = None,
        kind: str | None = None,
        tags: list[str] | None = None,
        importance: int | None = None,
    ) -> Memory:
        memory = self._scoped(db, user_id, memory_id)
        if kind is not None and kind not in MEMORY_KINDS:
            raise InvalidInputError(f"invalid memory kind: {kind}",
                                    details={"allowed": sorted(MEMORY_KINDS)})
        if title is not None:
            memory.title = title
        if content is not None:
            memory.content = content
        if kind is not None:
            memory.kind = kind
        if tags is not None:
            memory.tags = tags
        if importance is not None:
            memory.importance = importance
        memory.updated_by = user_id
        db.flush()
        return memory

    def delete_memory(self, db: Session, *, user_id: str, memory_id: str) -> None:
        memory = self._scoped(db, user_id, memory_id)
        db.delete(memory)
        db.flush()

    def search_memories(
        self,
        db: Session,
        *,
        user_id: str,
        query: str | None = None,
        kind: str | None = None,
        tag: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Memory]:
        stmt = select(Memory).where(Memory.user_id == user_id)
        if query:
            like = f"%{query.replace('%', r'\%').replace('_', r'\_')}%"
            stmt = stmt.where(Memory.title.like(like) | Memory.content.like(like))
        if kind:
            stmt = stmt.where(Memory.kind == kind)
        if tag:
            # JSON-array containment across dialects: match the quoted tag
            # inside the serialized JSON ('"tag"' boundaries are exact).
            safe_tag = tag.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_")
            stmt = stmt.where(
                type_coerce(Memory.tags, String).like(f'%"{safe_tag}"%', escape="\\")
            )
        stmt = (
            stmt.order_by(Memory.importance.desc(), Memory.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(stmt))

    def export_memories(self, db: Session, *, user_id: str) -> list[Memory]:
        stmt = (
            select(Memory)
            .where(Memory.user_id == user_id)
            .order_by(Memory.created_at.asc())
        )
        return list(db.scalars(stmt))
