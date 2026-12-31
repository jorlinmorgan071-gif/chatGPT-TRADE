"""Agent contracts.

An agent is a named, addressable executor that handles tasks requiring one or
more capabilities. Built-in agents are deterministic service components; the
registry equally accepts descriptors for future external agents (which cannot
execute tasks until a client is attached - they are never advertised as
operational executors).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..common import utcnow

if TYPE_CHECKING:
    from ..tools.types import ToolContext


class AgentCapability(StrEnum):
    """Capabilities agents can advertise. Workflows request tasks by capability."""

    ORCHESTRATION = "orchestration"
    MATH = "math"
    MEMORY = "memory"
    MARKET_DATA = "market_data"
    CHART_ANALYSIS = "chart_analysis"
    STRATEGY = "strategy"
    BACKTESTING = "backtesting"
    TRADING = "trading"
    NOTIFICATIONS = "notifications"


class AgentStatus(StrEnum):
    OPERATIONAL = "operational"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNREGISTERED = "unregistered"


class AgentDefinition(BaseModel):
    """Serializable description of an agent (registration contract)."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(min_length=3, max_length=44, pattern=r"^[a-z][a-z0-9_-]*$")
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    capabilities: list[AgentCapability] = Field(default_factory=list)
    version: str = Field(default="1.0.0", max_length=32)
    metadata: dict[str, Any] = Field(default_factory=dict)


class AgentClient(Protocol):
    """Execution seam: built-ins provide one; descriptor-only agents do not."""

    def execute(self, task_input: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        ...  # pragma: no cover - protocol


@dataclass
class RegisteredAgent:
    definition: AgentDefinition
    client: AgentClient | None
    is_builtin: bool
    registered_at: datetime = field(default_factory=utcnow)
    last_heartbeat_at: datetime | None = None
    execution_count: int = 0
    failure_count: int = 0

    def status(self, *, heartbeat_timeout_seconds: float = 300.0) -> AgentStatus:
        if self.client is None:
            # Descriptor without an execution client cannot run tasks.
            return AgentStatus.UNAVAILABLE
        if self.last_heartbeat_at is not None:
            age = (utcnow() - self.last_heartbeat_at).total_seconds()
            if age > heartbeat_timeout_seconds:
                return AgentStatus.DEGRADED
        return AgentStatus.OPERATIONAL

    def descriptor(self, *, heartbeat_timeout_seconds: float = 300.0) -> dict[str, Any]:
        return {
            "agent_id": self.definition.agent_id,
            "name": self.definition.name,
            "description": self.definition.description,
            "capabilities": [str(c) for c in self.definition.capabilities],
            "version": self.definition.version,
            "status": str(self.status(heartbeat_timeout_seconds=heartbeat_timeout_seconds)),
            "is_builtin": self.is_builtin,
            "execution_count": self.execution_count,
            "failure_count": self.failure_count,
            "registered_at": self.registered_at,
            "last_heartbeat_at": self.last_heartbeat_at,
        }
