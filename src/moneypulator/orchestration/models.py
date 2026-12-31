"""Orchestration data structures.

Standard task/result records with identifiers, status, input validation,
assignment, metadata, payloads, errors, timing and trace identifiers - the
contract every workflow, agent and integration must comply with.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..common import new_trace_id


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class MissionStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"   # some tasks failed
    FAILED = "failed"     # all tasks failed


class TaskSpec(BaseModel):
    """A unit of work: routed by capability to a discovered agent."""

    model_config = ConfigDict(extra="forbid")

    task_key: str = Field(min_length=1, max_length=64)
    capability: str = Field(min_length=1, max_length=32)
    description: str = Field(default="", max_length=2000)
    input: dict[str, Any] = Field(default_factory=dict)


class TaskOutcome(BaseModel):
    """Result of executing one TaskSpec."""

    model_config = ConfigDict(extra="forbid")

    task_key: str
    capability: str
    status: TaskStatus
    assigned_agent: str | None = None
    attempts: int = 0
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_ms: int | None = None


class MissionRecord(BaseModel):
    """Complete, replayable record of one orchestrated mission."""

    model_config = ConfigDict(extra="forbid")

    mission_id: str
    workflow: str
    status: MissionStatus
    trace_id: str = Field(default_factory=new_trace_id)
    requested_by: str
    input: dict[str, Any] = Field(default_factory=dict)
    outcomes: list[TaskOutcome] = Field(default_factory=list)
    summary: dict[str, Any] = Field(default_factory=dict)
    error_count: int = 0
    created_at: datetime | None = None
    finished_at: datetime | None = None
