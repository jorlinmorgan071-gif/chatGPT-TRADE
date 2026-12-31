"""Tool contracts.

A tool is the ONLY sanctioned way for agents and the orchestrator to reach
the outside world or platform internals. Contracts enforced by the registry:
- declared input schema (Pydantic) is validated before the handler runs;
- required permissions are checked against the caller's principal;
- the tool's own availability status is checked - a tool that is not
  operational is NEVER invoked and NEVER advertised as operational;
- every invocation is recorded (``tool_executions``) and emits events.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..config import Settings
    from ..events.bus import EventBus


class ToolStatus(StrEnum):
    OPERATIONAL = "operational"
    UNCONFIGURED = "unconfigured"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


@dataclass
class ToolContext:
    """Per-invocation context bound to the calling principal."""

    user_id: str | None
    permissions: frozenset[str]
    trace_id: str
    db: Session
    bus: EventBus
    settings: Settings
    mission_id: str | None = None


InputT = TypeVar("InputT", bound=BaseModel)


class Tool[InputT: BaseModel](ABC):
    """Base class every tool must implement.

    Subclasses parameterise with their concrete input model
    (``class MyTool(Tool[MyInput])``) so ``invoke`` is fully typed.
    """

    name: str = ""               # namespaced: "<domain>.<action>", e.g. "math.evaluate"
    description: str = ""
    input_model: type[InputT]
    required_permissions: frozenset[str] = frozenset()
    #: None -> run inline (fast local tools); a number -> enforced wall-clock timeout.
    timeout_seconds: float | None = None
    #: Marks tools that touch external systems (used by health reporting).
    external: bool = False
    #: Operator-facing hint surfaced when this tool is not operational
    #: (which configuration to provide). Empty -> registry default.
    status_hint: str = ""

    @abstractmethod
    def status(self) -> ToolStatus:
        """Honest, current availability. Never claim operational when not."""

    @abstractmethod
    def invoke(self, payload: InputT, ctx: ToolContext) -> dict[str, Any]:
        """Execute with validated input. Raise AppError subclasses on failure."""


@dataclass
class ToolDescriptor:
    """Public discovery view of a tool."""

    name: str
    description: str
    status: ToolStatus
    required_permissions: list[str]
    input_schema: dict[str, Any] = field(default_factory=dict)
