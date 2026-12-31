"""API request/response schemas (typed contracts for MORGÆN & other agents)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from ..agents.types import AgentDefinition

# --------------------------------------------------------------------------- #
# Shared
# --------------------------------------------------------------------------- #


class ListEnvelope(BaseModel):
    items: list[Any]
    limit: int
    offset: int


# --------------------------------------------------------------------------- #
# Auth & users
# --------------------------------------------------------------------------- #


class WhoAmI(BaseModel):
    user_id: str
    username: str
    role: str
    permissions: list[str]
    via: str
    expires_at: datetime | None = None


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    role: str = Field(default="user", pattern=r"^(admin|user|service)$")
    display_name: str = Field(default="", max_length=128)


class UserOut(BaseModel):
    id: str
    username: str
    role: str
    display_name: str
    created_at: datetime


class CreateApiKeyRequest(BaseModel):
    user_id: str = Field(min_length=4, max_length=44)
    label: str = Field(default="", max_length=128)
    scopes: list[str] | None = None


class ApiKeyCreated(BaseModel):
    key_id: str
    label: str
    token: str = Field(description="Shown ONCE - store it now")


class ApiKeyOut(BaseModel):
    id: str
    key_id: str
    label: str
    revoked_at: datetime | None
    created_at: datetime
    last_used_at: datetime | None


class SessionOut(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    last_seen_at: datetime | None


class SessionCreated(BaseModel):
    session_id: str
    token: str = Field(description="Shown ONCE - store it now")
    expires_at: datetime


# --------------------------------------------------------------------------- #
# Conversations & memories
# --------------------------------------------------------------------------- #


class CreateConversationRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class ConversationOut(BaseModel):
    id: str
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class AddMessageRequest(BaseModel):
    role: str = Field(pattern=r"^(user|assistant|system|tool)$")
    content: str = Field(min_length=1, max_length=50000)
    metadata: dict[str, Any] | None = None


class MessageOut(BaseModel):
    id: str
    conversation_id: str
    role: str
    content: str
    metadata: dict[str, Any] | None
    created_at: datetime


_MEMORY_KINDS = r"^(note|preference|investigation|analysis|decision|journal)$"


class SaveMemoryRequest(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1, max_length=50000)
    kind: str = Field(default="note", pattern=_MEMORY_KINDS)
    tags: list[str] = Field(default_factory=list, max_length=16)
    importance: int = Field(default=0, ge=0, le=10)


class UpdateMemoryRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    content: str | None = Field(default=None, min_length=1, max_length=50000)
    kind: str | None = Field(default=None, pattern=_MEMORY_KINDS)
    tags: list[str] | None = Field(default=None, max_length=16)
    importance: int | None = Field(default=None, ge=0, le=10)


class MemoryOut(BaseModel):
    id: str
    kind: str
    title: str
    content: str
    tags: list[str]
    importance: int
    source: str
    created_at: datetime
    updated_at: datetime


# --------------------------------------------------------------------------- #
# Agents & tools
# --------------------------------------------------------------------------- #


class AgentOut(BaseModel):
    agent_id: str
    name: str
    description: str
    capabilities: list[str]
    version: str
    status: str
    is_builtin: bool
    execution_count: int
    failure_count: int
    registered_at: datetime
    last_heartbeat_at: datetime | None


class RegisterAgentRequest(AgentDefinition):
    pass


class ToolOut(BaseModel):
    name: str
    description: str
    status: str
    required_permissions: list[str]
    input_schema: dict[str, Any]


class InvokeToolRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)


class InvokeToolResponse(BaseModel):
    tool: str
    status: str
    output: dict[str, Any]


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #


class RunMissionRequest(BaseModel):
    workflow: str = Field(min_length=1, max_length=64)
    input: dict[str, Any] = Field(default_factory=dict)


class TaskOutcomeOut(BaseModel):
    task_key: str
    capability: str
    status: str
    assigned_agent: str | None
    attempts: int
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    duration_ms: int | None


class MissionOut(BaseModel):
    mission_id: str
    workflow: str
    status: str
    trace_id: str
    input: dict[str, Any] | None
    summary: dict[str, Any] | None
    error_count: int
    created_at: datetime | None
    finished_at: datetime | None
    tasks: list[TaskOutcomeOut] = Field(default_factory=list)


class WorkflowOut(BaseModel):
    name: str
    description: str


# --------------------------------------------------------------------------- #
# Events, notifications, audit
# --------------------------------------------------------------------------- #


class EventOut(BaseModel):
    id: str
    name: str
    version: int
    producer: str
    occurred_at: datetime
    correlation_id: str | None
    causation_id: str | None
    actor_user_id: str | None
    payload: dict[str, Any] | None


class NotificationOut(BaseModel):
    id: str
    kind: str
    title: str
    body: str
    data: dict[str, Any] | None
    read_at: datetime | None
    created_at: datetime


class AuditEventOut(BaseModel):
    id: str
    occurred_at: datetime
    actor_user_id: str | None
    actor_kind: str
    action: str
    resource: str
    result: str
    reason: str | None
    correlation_id: str | None
