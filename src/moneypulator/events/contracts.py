"""Validated, timestamped event contracts.

Every event published on the bus is an :class:`Event` instance; the schema is
enforced by Pydantic before any subscriber sees it. Event names are a closed
set - new names must be added here and documented in docs/architecture.md.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..common import new_id, utcnow


class EventName(StrEnum):
    """Closed catalogue of platform event names."""

    # Market & analysis (emitted by Eurelia / analysis agents once integrated)
    MARKET_DATA_UPDATED = "MARKET_DATA_UPDATED"
    CHART_ANALYSIS_REQUESTED = "CHART_ANALYSIS_REQUESTED"
    ANALYSIS_COMPLETED = "ANALYSIS_COMPLETED"

    # Tool executions (emitted by the tool registry)
    TOOL_EXECUTION_STARTED = "TOOL_EXECUTION_STARTED"
    TOOL_EXECUTION_COMPLETED = "TOOL_EXECUTION_COMPLETED"
    TOOL_EXECUTION_FAILED = "TOOL_EXECUTION_FAILED"

    # Demo trading lifecycle (emitted by Eurelia's broker adapters)
    DEMO_ORDER_SUBMITTED = "DEMO_ORDER_SUBMITTED"
    DEMO_ORDER_CONFIRMED = "DEMO_ORDER_CONFIRMED"
    RISK_LIMIT_REACHED = "RISK_LIMIT_REACHED"

    # Alerts (emitted by Eurelia when an alert rule triggers on real observations)
    ALERT_TRIGGERED = "ALERT_TRIGGERED"

    # Orchestration
    MISSION_STARTED = "MISSION_STARTED"
    MISSION_COMPLETED = "MISSION_COMPLETED"

    # AI core (Mission 04): per-turn lifecycle with full provenance
    AI_TURN_STARTED = "AI_TURN_STARTED"
    AI_TURN_COMPLETED = "AI_TURN_COMPLETED"
    AI_TURN_FAILED = "AI_TURN_FAILED"

    # File intake (Mission 04): signature-validated secure upload lifecycle
    FILE_INTAKE_ACCEPTED = "FILE_INTAKE_ACCEPTED"
    FILE_INTAKE_REJECTED = "FILE_INTAKE_REJECTED"

    # User-facing
    NOTIFICATION_CREATED = "NOTIFICATION_CREATED"

    # Registry lifecycle
    AGENT_REGISTERED = "AGENT_REGISTERED"
    AGENT_DEREGISTERED = "AGENT_DEREGISTERED"

    # Identity lifecycle
    USER_CREATED = "USER_CREATED"
    API_KEY_CREATED = "API_KEY_CREATED"
    API_KEY_REVOKED = "API_KEY_REVOKED"
    SESSION_CREATED = "SESSION_CREATED"
    SESSION_REVOKED = "SESSION_REVOKED"


class Event(BaseModel):
    """Envelope for every platform event."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: new_id("evt"))
    name: EventName
    version: int = Field(default=1, ge=1)
    occurred_at: datetime = Field(default_factory=utcnow)
    producer: str = Field(description="Component that emitted the event, e.g. 'tool-registry'")
    correlation_id: str | None = Field(
        default=None, description="Request or trace id this event correlates with"
    )
    causation_id: str | None = Field(
        default=None, description="Id of the entity causing this event (mission_id, ...)"
    )
    actor_user_id: str | None = Field(default=None, description="User on whose behalf it happened")
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_row(self) -> dict[str, Any]:
        """Flatten to the columns of the ``events`` table."""
        return {
            "id": self.event_id,
            "name": str(self.name),
            "version": self.version,
            "producer": self.producer,
            "occurred_at": self.occurred_at,
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "actor_user_id": self.actor_user_id,
            "payload": self.payload,
        }
