"""Persistent autonomous demo missions.

Honesty model (mirrors the mission directive):
- missions persist configuration, strategy reference, state, checkpoints and
  an append-only journal (demo_missions / demo_mission_events);
- missions advance ONLY when explicitly driven (tick/resume tools or an
  orchestrator workflow). The platform has NO background scheduler: a stopped
  process runs no missions, and nothing here promises overnight autonomy;
- execution additionally requires (a) an operational demo broker adapter and
  (b) a registered strategy engine. No strategy engine ships with the
  platform (that is Zhimski's scope): the seam (StrategyEngine protocol +
  registry) is the documented integration contract, and a mission without
  an engine honestly reports the gap instead of inventing decisions;
- on resume after downtime, missions reconcile with the broker state before
  continuing (via the same demo.order.status reconciliation contract).
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..common import new_id, utcnow
from ..db.models import DemoMissionEventRow, DemoMissionRow

#: Mission lifecycle states.
MISSION_STATES = frozenset(
    {"paused", "running", "completed", "failed", "halted"}
)
#: Terminal states (no transitions out except informational events).
TERMINAL_MISSION_STATES = frozenset({"completed", "failed", "halted"})
#: Valid transitions between states.
MISSION_TRANSITIONS: dict[str, frozenset[str]] = {
    "paused": frozenset({"running", "completed", "failed", "halted"}),
    "running": frozenset({"paused", "completed", "failed", "halted"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "halted": frozenset(),
}


class StrategyDecision(BaseModel):
    """One decision produced by a strategy engine (Zhimski's contract).

    The platform records decisions verbatim; it never invents them."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(pattern=r"^(hold|buy|sell|pause_mission)$")
    quantity: float = Field(ge=0)
    rationale: str = Field(default="", max_length=2000)
    inputs_digest: dict[str, Any] = Field(default_factory=dict)


class StrategyEvaluation(BaseModel):
    """Result of evaluating a mission's strategy against observations."""

    model_config = ConfigDict(extra="forbid")

    decision: StrategyDecision
    engine: str


@runtime_checkable
class StrategyEngine(Protocol):
    """Integration seam for Zhimski's strategy/risk intelligence.

    Engines register in STRATEGY_ENGINES by name; a mission references one
    by (strategy_name, strategy_version). The platform calls evaluate() with
    the mission's persisted observations and executes nothing unless the
    decision says to — deterministic code only, no LLM arithmetic."""

    name: str

    def evaluate(
        self, mission: dict[str, Any], observations: list[dict[str, Any]]
    ) -> StrategyEvaluation: ...


#: Registry of strategy engines. EMPTY until Zhimski's engines integrate:
#: the platform never fabricates strategy decisions.
STRATEGY_ENGINES: dict[str, StrategyEngine] = {}


class MissionError(Exception):
    """Mission state-machine violation (mapped by the tool layer)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


# --------------------------------------------------------------------------- #
# Persistence helpers
# --------------------------------------------------------------------------- #


def create_mission(
    session: Any,
    *,
    user_id: str,
    demo_account_id: str,
    name: str,
    strategy_name: str,
    strategy_version: str,
    config: dict[str, Any],
) -> DemoMissionRow:
    """Create a mission in state 'paused' (never auto-started)."""
    if strategy_name not in STRATEGY_ENGINES:
        # Honest at creation time already: the mission is created paused and
        # records WHY it cannot run yet.
        note = (
            f"strategy engine {strategy_name!r} is not registered "
            "(Zhimski integration pending); mission stays paused"
        )
    else:
        note = ""
    row = DemoMissionRow(
        id=new_id("dmi"),
        user_id=user_id,
        demo_account_id=demo_account_id,
        name=name[:128],
        strategy_name=strategy_name[:128],
        strategy_version=strategy_version[:32],
        config=config,
        state="paused",
        state_reason=note[:255],
        started_at=None,
        ended_at=None,
        last_tick_at=None,
    )
    session.add(row)
    session.flush()
    _append_event(
        session, mission=row, user_id=user_id, kind="state_change",
        payload={"from": None, "to": "paused", "reason": "created"},
    )
    return row


def get_mission(session: Any, user_id: str, mission_id: str) -> DemoMissionRow | None:
    row = session.get(DemoMissionRow, mission_id)
    if row is None or row.user_id != user_id:
        return None
    return row


def list_missions(session: Any, user_id: str, *, limit: int = 100) -> list[DemoMissionRow]:
    return list(
        session.scalars(
            select(DemoMissionRow)
            .where(DemoMissionRow.user_id == user_id)
            .order_by(DemoMissionRow.created_at.desc())
            .limit(max(1, limit))
        )
    )


def transition(
    session: Any,
    mission: DemoMissionRow,
    to_state: str,
    *,
    reason: str = "",
) -> DemoMissionRow:
    """Validated state transition + journal entry."""
    if to_state not in MISSION_STATES:
        raise MissionError(f"unknown mission state {to_state!r}")
    if to_state == mission.state:
        raise MissionError(f"mission is already {to_state!r}")
    allowed = MISSION_TRANSITIONS.get(mission.state, frozenset())
    if to_state not in allowed:
        raise MissionError(
            f"invalid transition {mission.state!r} -> {to_state!r}"
        )
    previous_state = mission.state
    mission.state = to_state
    mission.state_reason = reason[:255]
    if to_state == "running" and mission.started_at is None:
        mission.started_at = utcnow()
    if to_state in TERMINAL_MISSION_STATES:
        mission.ended_at = utcnow()
    _append_event(
        session, mission=mission, user_id=mission.user_id, kind="state_change",
        payload={"from": previous_state, "to": to_state, "reason": reason},
    )
    return mission


def append_checkpoint(
    session: Any, mission: DemoMissionRow, note: str, payload: dict[str, Any] | None = None
) -> None:
    _append_event(
        session, mission=mission, user_id=mission.user_id, kind="checkpoint",
        payload={"note": note, **(payload or {})},
    )
    mission.last_tick_at = utcnow()


def mission_events(
    session: Any, mission_id: str, *, limit: int = 100
) -> list[DemoMissionEventRow]:
    return list(
        session.scalars(
            select(DemoMissionEventRow)
            .where(DemoMissionEventRow.mission_id == mission_id)
            .order_by(DemoMissionEventRow.occurred_at.desc())
            .limit(max(1, limit))
        )
    )


def _append_event(
    session: Any, *, mission: DemoMissionRow, user_id: str, kind: str, payload: dict[str, Any]
) -> None:
    session.add(
        DemoMissionEventRow(
            id=new_id("dme"),
            mission_id=mission.id,
            user_id=user_id,
            kind=kind,
            payload=payload,
            occurred_at=utcnow(),
        )
    )
    session.flush()


def mission_view(
    row: DemoMissionRow,
    *,
    broker_detail: str,
    strategy_available: bool,
) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "demo_account_id": row.demo_account_id,
        "strategy": {
            "name": row.strategy_name,
            "version": row.strategy_version,
            "engine_available": strategy_available,
        },
        "config": row.config or {},
        "state": row.state,
        "state_reason": row.state_reason,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "ended_at": row.ended_at.isoformat() if row.ended_at else None,
        "last_tick_at": row.last_tick_at.isoformat() if row.last_tick_at else None,
        "execution_gate": {
            "broker": broker_detail,
            "scheduler": (
                "none: missions advance only when explicitly driven "
                "(tick/resume); no background scheduler exists"
            ),
        },
        "created_at": row.created_at.isoformat(),
    }


def tick_mission(
    session: Any,
    mission: DemoMissionRow,
    *,
    broker_detail: str,
    latest_observation: dict[str, Any] | None,
) -> dict[str, Any]:
    """One explicit advance of a mission. Records the CURRENT observation
    (from persisted market data) and the honest gating state; a mission that
    cannot act gets a checkpoint saying exactly why."""
    notes: list[str] = []
    engine = STRATEGY_ENGINES.get(mission.strategy_name)
    if engine is None:
        notes.append(
            f"strategy engine {mission.strategy_name!r} not registered "
            "(Zhimski integration pending): no decision was made"
        )
    else:
        evaluation = engine.evaluate(mission.config or {}, [latest_observation or {}])
        _append_event(
            session, mission=mission, user_id=mission.user_id, kind="decision",
            payload=evaluation.model_dump(),
        )
        notes.append(f"engine {evaluation.engine} decided {evaluation.decision.action}")
    if "operational" not in broker_detail:
        notes.append(f"execution unavailable: {broker_detail}")
    if mission.state == "running":
        notes.append(
            "mission is running but no autonomous execution happens between ticks"
        )
    append_checkpoint(session, mission, "; ".join(notes) or "tick recorded")
    if latest_observation is not None:
        _append_event(
            session, mission=mission, user_id=mission.user_id, kind="observation",
            payload=latest_observation,
        )
    return {
        "mission_id": mission.id,
        "state": mission.state,
        "notes": notes,
        "observation_recorded": latest_observation is not None,
        "tick_at": mission.last_tick_at.isoformat() if mission.last_tick_at else None,
    }


def reconciliation_needed(mission: DemoMissionRow, *, broker_operational: bool) -> bool:
    """After downtime a resuming mission must reconcile broker state first
    (the demo.order.status contract does exactly that); gate resume on it."""
    return bool(broker_operational and mission.last_tick_at is not None)
