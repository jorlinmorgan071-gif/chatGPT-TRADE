"""Moneypulator relational schema.

Design notes:
- Every user-owned row carries ``user_id`` so cross-user isolation is enforced
  by a single filter in every query, and cannot be bypassed accidentally.
- Secrets (API key secrets, session tokens) are stored ONLY as SHA-256 hashes.
- JSON columns use SQLAlchemy's portable ``JSON`` type (works on SQLite and
  PostgreSQL alike).
- Money/quantities use ``Numeric`` - never floats.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..common import new_id, utcnow
from .base import Base, IdMixin, TimestampMixin


def _id(prefix: str):
    return mapped_column(String(44), primary_key=True, default=lambda: new_id(prefix))


# --------------------------------------------------------------------------- #
# Identity, authentication and authorization
# --------------------------------------------------------------------------- #


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[str] = _id("usr")
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AuthIdentity(IdMixin, Base):
    """Links an external identity (google, ...) or local credential to a user."""

    __tablename__ = "auth_identities"
    __table_args__ = (
        UniqueConstraint("provider", "provider_subject", name="uq_auth_identities_subject"),
    )

    id: Mapped[str] = _id("aid")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class ApiKey(IdMixin, Base):
    __tablename__ = "api_keys"

    id: Mapped[str] = _id("key")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    # Public, non-secret key identifier embedded in the token (``mpk_<key_id>``).
    key_id: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    # SHA-256 of the secret half. The raw secret is NEVER stored.
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    scopes: Mapped[list[Any] | None] = mapped_column(JSON(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class Session(IdMixin, Base):
    __tablename__ = "sessions"

    id: Mapped[str] = _id("ses")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


# --------------------------------------------------------------------------- #
# Memory engine: conversations, messages, memories
# --------------------------------------------------------------------------- #


class Conversation(IdMixin, TimestampMixin, Base):
    __tablename__ = "conversations"
    __table_args__ = (Index("ix_conversations_user_created", "user_id", "created_at"),)

    id: Mapped[str] = _id("cnv")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)


class Message(IdMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conversation_created", "conversation_id", "created_at"),)

    id: Mapped[str] = _id("msg")
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    # Denormalised for enforced isolation queries.
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text(), nullable=False)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class Memory(IdMixin, TimestampMixin, Base):
    __tablename__ = "memories"
    __table_args__ = (Index("ix_memories_user_created", "user_id", "created_at"),)

    id: Mapped[str] = _id("mem")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), default="note", nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text(), nullable=False)
    tags: Mapped[list[Any] | None] = mapped_column(JSON(), nullable=True)
    importance: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="user", nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(44), nullable=True)


# --------------------------------------------------------------------------- #
# AI core: agents, tool executions, orchestration missions
# --------------------------------------------------------------------------- #


class AgentRecord(IdMixin, TimestampMixin, Base):
    """Persisted snapshot of the agent registry (source of truth: the registry)."""

    __tablename__ = "agents"

    id: Mapped[str] = _id("agt")
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text(), default="", nullable=False)
    capabilities: Mapped[list[Any] | None] = mapped_column(JSON(), nullable=True)
    version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="operational", nullable=False)
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class Mission(IdMixin, Base):
    __tablename__ = "missions"

    id: Mapped[str] = _id("msn")
    trace_id: Mapped[str] = mapped_column(String(44), nullable=False, index=True)
    workflow: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_by_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class MissionTask(IdMixin, Base):
    __tablename__ = "mission_tasks"
    __table_args__ = (Index("ix_mission_tasks_mission", "mission_id", "task_key"),)

    id: Mapped[str] = _id("tsk")
    mission_id: Mapped[str] = mapped_column(
        ForeignKey("missions.id", ondelete="CASCADE"), nullable=False
    )
    task_key: Mapped[str] = mapped_column(String(64), nullable=False)
    capability: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str] = mapped_column(Text(), default="", nullable=False)
    assigned_agent_id: Mapped[str | None] = mapped_column(String(44), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ToolExecution(IdMixin, Base):
    __tablename__ = "tool_executions"
    __table_args__ = (Index("ix_tool_executions_tool_created", "tool_name", "created_at"),)

    id: Mapped[str] = _id("tex")
    trace_id: Mapped[str] = mapped_column(String(44), nullable=False, index=True)
    mission_id: Mapped[str | None] = mapped_column(String(44), nullable=True, index=True)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    principal_user_id: Mapped[str | None] = mapped_column(String(44), nullable=True)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class MissionJob(IdMixin, Base):
    """Durable asynchronous mission queue row (Mission 03 worker).

    States: queued -> running -> succeeded | partial | failed | dead,
    plus cancelled (user-initiated, only from queued). ``dead`` is the
    terminal dead-letter state after bounded retries.

    Claim safety: the claim is a single conditional UPDATE
    (``status='queued' AND next_run_at<=now`` -> running + lease). SQLite
    serializes writers and PostgreSQL row-locks the updated row, so two
    workers can never hold the same job. Crash recovery: a worker
    startup (and each poll) requeues ``running`` rows whose lease
    expired.
    """

    __tablename__ = "mission_jobs"
    __table_args__ = (
        Index("ix_mission_jobs_claim", "status", "next_run_at"),
        Index("ix_mission_jobs_user_created", "user_id", "created_at"),
        UniqueConstraint(
            "user_id", "idempotency_key",
            name="uq_mission_jobs_user_idempotency",
        ),
    )

    id: Mapped[str] = _id("mjb")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    workflow: Mapped[str] = mapped_column(String(64), nullable=False)
    input: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    status: Mapped[str] = mapped_column(String(16), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)

    leased_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)

    trace_id: Mapped[str | None] = mapped_column(String(44), nullable=True)
    mission_id: Mapped[str | None] = mapped_column(String(44), nullable=True, index=True)
    failure: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


# --------------------------------------------------------------------------- #
# Event infrastructure
# --------------------------------------------------------------------------- #


class EventRecord(IdMixin, Base):
    __tablename__ = "events"
    __table_args__ = (Index("ix_events_name_occurred", "name", "occurred_at"),)

    id: Mapped[str] = _id("evt")
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    producer: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    causation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String(44), nullable=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)


class AuditEvent(IdMixin, Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_occurred", "occurred_at"),)

    id: Mapped[str] = _id("aud")
    occurred_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String(44), nullable=True)
    actor_kind: Mapped[str] = mapped_column(String(16), default="user", nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource: Mapped[str] = mapped_column(String(128), nullable=False)
    result: Mapped[str] = mapped_column(String(16), nullable=False)  # allowed | denied | failure
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Notification(IdMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_created", "user_id", "created_at"),)

    id: Mapped[str] = _id("ntf")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text(), default="", nullable=False)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


# --------------------------------------------------------------------------- #
# Trading domain (schema established now; feature agents build on these)
# --------------------------------------------------------------------------- #


class MarketObservation(IdMixin, Base):
    __tablename__ = "market_observations"
    __table_args__ = (
        Index("ix_market_observations_lookup", "provider", "instrument", "observed_at"),
    )

    id: Mapped[str] = _id("mob")
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument: Mapped[str] = mapped_column(String(64), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class Strategy(IdMixin, TimestampMixin, Base):
    __tablename__ = "strategies"

    id: Mapped[str] = _id("str")
    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text(), default="", nullable=False)
    kind: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    parameters: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)


class DemoAccount(IdMixin, TimestampMixin, Base):
    __tablename__ = "demo_accounts"

    id: Mapped[str] = _id("dac")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    broker: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="USD", nullable=False)
    starting_balance: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    current_balance: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)


class Order(IdMixin, Base):
    __tablename__ = "orders"
    __table_args__ = (Index("ix_orders_user_idempotency", "user_id", "idempotency_key"),)

    id: Mapped[str] = _id("ord")
    demo_account_id: Mapped[str] = mapped_column(
        ForeignKey("demo_accounts.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    instrument: Mapped[str] = mapped_column(String(64), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    order_type: Mapped[str] = mapped_column(String(16), default="market", nullable=False)
    quantity: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    limit_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    broker_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Caller-supplied duplicate-order protection key (unique per user).
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class Position(IdMixin, Base):
    __tablename__ = "positions"

    id: Mapped[str] = _id("pos")
    demo_account_id: Mapped[str] = mapped_column(
        ForeignKey("demo_accounts.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    instrument: Mapped[str] = mapped_column(String(64), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    avg_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    realized_pnl: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class JournalEntry(IdMixin, TimestampMixin, Base):
    __tablename__ = "journal_entries"
    __table_args__ = (Index("ix_journal_entries_user_occurred", "user_id", "occurred_at"),)

    id: Mapped[str] = _id("jnl")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[str] = mapped_column(Text(), default="", nullable=False)
    tags: Mapped[list[Any] | None] = mapped_column(JSON(), nullable=True)
    trade_refs: Mapped[list[Any] | None] = mapped_column(JSON(), nullable=True)


class PerformanceMetric(IdMixin, Base):
    __tablename__ = "performance_metrics"

    id: Mapped[str] = _id("pmx")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    period_end: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    value: Mapped[float] = mapped_column(Numeric(24, 8), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class RiskLimitsRow(IdMixin, TimestampMixin, Base):
    """Server-enforced demo risk limits per user (conservative defaults).

    Eurelia: the RiskGuardian reads/writes this row immediately before any
    demo order submission; nothing bypasses it because all order routing is
    a tool that runs the check first. The emergency stop halts all demo
    order submission for the user until explicitly cleared.
    """

    __tablename__ = "risk_limits"

    id: Mapped[str] = _id("rsk")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    max_risk_per_trade_pct: Mapped[float] = mapped_column(
        Numeric(6, 4), default=1.0, nullable=False
    )
    max_position_value: Mapped[float] = mapped_column(
        Numeric(20, 8), default=5000, nullable=False
    )
    max_aggregate_exposure: Mapped[float] = mapped_column(
        Numeric(20, 8), default=20000, nullable=False
    )
    max_open_positions: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    max_daily_loss_pct: Mapped[float] = mapped_column(
        Numeric(6, 4), default=3.0, nullable=False
    )
    max_equity_drawdown_pct: Mapped[float] = mapped_column(
        Numeric(6, 4), default=10.0, nullable=False
    )
    min_trade_interval_seconds: Mapped[int] = mapped_column(
        Integer, default=60, nullable=False
    )
    allowed_instruments: Mapped[list[Any] | None] = mapped_column(JSON(), nullable=True)
    emergency_stop: Mapped[bool] = mapped_column(Boolean(), default=False, nullable=False)
    emergency_stop_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    emergency_stop_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)


class DemoMissionRow(IdMixin, TimestampMixin, Base):
    """Persistent autonomous demo mission (Eurelia).

    Stores configuration, strategy reference, state, checkpoints and the
    decision/observation journal. Missions advance ONLY when explicitly
    driven (tick/resume tools or an orchestrator workflow): the platform has
    no background scheduler, and nothing here promises overnight autonomy.
    Execution additionally requires an operational demo broker adapter and
    a registered strategy engine (Zhimski's interface — not yet available);
    both gaps gate the mission honestly instead of fabricating decisions.
    """

    __tablename__ = "demo_missions"

    id: Mapped[str] = _id("dmi")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    demo_account_id: Mapped[str] = mapped_column(
        ForeignKey("demo_accounts.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(128), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    state: Mapped[str] = mapped_column(String(16), default="paused", nullable=False)
    state_reason: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    last_tick_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)


class DemoMissionEventRow(IdMixin, Base):
    """Append-only mission journal: state changes, checkpoints, observations,
    decisions, errors. The audit trail of what the mission actually did."""

    __tablename__ = "demo_mission_events"
    __table_args__ = (Index("ix_demo_mission_events_mission", "mission_id", "occurred_at"),)

    id: Mapped[str] = _id("dme")
    mission_id: Mapped[str] = mapped_column(
        ForeignKey("demo_missions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow, nullable=False)


class AlertRuleRow(IdMixin, TimestampMixin, Base):
    """User-scoped market alert rule (Eurelia).

    Rules evaluate ONLY against persisted market observations (never invented
    prices) with per-rule cooldowns; triggering notifies the owning user via
    the platform's notification fanout (ALERT_TRIGGERED event).
    """

    __tablename__ = "alert_rules"
    __table_args__ = (Index("ix_alert_rules_user", "user_id", "status"),)

    id: Mapped[str] = _id("alr")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    instrument: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    threshold: Mapped[float] = mapped_column(Numeric(20, 8), nullable=False)
    window_minutes: Mapped[int] = mapped_column(Integer, default=60, nullable=False)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    last_triggered_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    last_value: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)


# --------------------------------------------------------------------------- #
# Forward observation & evaluation (Zhimski, Mission 03)
# --------------------------------------------------------------------------- #


class ForwardDecisionRow(IdMixin, TimestampMixin, Base):
    """Pre-registered forward strategy decision (Zhimski).

    Append-only and immutable: the row captures what a strategy decided BEFORE
    future candles were known, so later evaluation cannot leak look-ahead.
    No mutable status column exists on purpose - "pending vs evaluated" is
    derived from the presence of a ForwardEvaluationRow (unique per decision).
    """

    __tablename__ = "forward_decisions"
    __table_args__ = (
        Index("ix_forward_decisions_user_decided", "user_id", "decided_at"),
        Index("ix_forward_decisions_lookup", "instrument", "timeframe", "decided_at"),
    )

    id: Mapped[str] = _id("fwd")
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    instrument: Mapped[str] = mapped_column(String(32), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    strategy_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    action: Mapped[str] = mapped_column(String(8), nullable=False)  # BUY | SELL | WAIT
    decided_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    market_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    data_source: Mapped[str] = mapped_column(String(255), nullable=False)
    entry_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    stop_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    target_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    horizon_bars: Mapped[int] = mapped_column(Integer, nullable=False)
    horizon_end_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    evaluation_rules: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)


class ForwardEvaluationRow(IdMixin, Base):
    """Outcome of one forward decision, evaluated at its horizon (Zhimski).

    Written exactly once per decision (unique constraint): repeated evaluation
    ticks are idempotent no-ops. Only observations timestamped AFTER the
    decision time are used; the used range is recorded for audit.
    """

    __tablename__ = "forward_evaluations"
    __table_args__ = (
        UniqueConstraint("decision_id", name="uq_forward_evaluations_decision"),
        Index("ix_forward_evaluations_user", "user_id", "evaluated_at"),
    )

    id: Mapped[str] = _id("fev")
    decision_id: Mapped[str] = mapped_column(
        ForeignKey("forward_decisions.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    #: target_hit | invalidated | neither | unevaluable | abstained (WAIT)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False)
    terminal_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    mfe_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    mae_price: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    mfe_pct: Mapped[float | None] = mapped_column(Numeric(12, 8), nullable=True)
    mae_pct: Mapped[float | None] = mapped_column(Numeric(12, 8), nullable=True)
    elapsed_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    elapsed_seconds: Mapped[float | None] = mapped_column(Numeric(20, 8), nullable=True)
    first_observation_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    last_observation_at: Mapped[datetime | None] = mapped_column(DateTime(), nullable=True)
    observations_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON(), nullable=True)
