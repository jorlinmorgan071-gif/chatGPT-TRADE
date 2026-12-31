"""Agent registry: registration, discovery, lifecycle and health.

The in-memory registry is the source of truth for execution routing; a
snapshot of registrations is persisted to the ``agents`` table for
observability. All mutations happen under a lock - agents registered from
HTTP threads and orchestrator workers never corrupt shared state.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from sqlalchemy import select  # noqa: F401 (kept for future snapshot queries)

from ..common import utcnow
from ..db.models import AgentRecord
from ..errors import NotFoundError
from ..events.contracts import EventName
from ..logging import get_logger
from .types import AgentClient, AgentDefinition, AgentStatus, RegisteredAgent

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from ..events.bus import EventBus

log = get_logger("moneypulator.agents")

HEARTBEAT_TIMEOUT_SECONDS = 300.0


class AgentRegistry:
    def __init__(self, session_factory: sessionmaker[Session], bus: EventBus) -> None:
        self._agents: dict[str, RegisteredAgent] = {}
        self._lock = threading.RLock()
        self._session_factory = session_factory
        self._bus = bus

    # ------------------------------------------------------------------ #
    # Registration / lifecycle
    # ------------------------------------------------------------------ #

    def register(
        self,
        definition: AgentDefinition,
        *,
        client: AgentClient | None = None,
        builtin: bool = False,
    ) -> RegisteredAgent:
        with self._lock:
            agent = RegisteredAgent(
                definition=definition, client=client, is_builtin=builtin
            )
            agent.last_heartbeat_at = agent.registered_at
            self._agents[definition.agent_id] = agent
        self._persist(definition, builtin=builtin)
        self._bus.publish_new(
            EventName.AGENT_REGISTERED,
            producer="agent-registry",
            payload={
                "agent_id": definition.agent_id,
                "version": definition.version,
                "capabilities": [str(c) for c in definition.capabilities],
                "is_builtin": builtin,
            },
        )
        log.info("agent registered", extra={"agent": definition.agent_id})
        return agent

    def deregister(self, agent_id: str) -> None:
        with self._lock:
            agent = self._agents.pop(agent_id, None)
        if agent is None:
            raise NotFoundError(f"agent not found: {agent_id}")
        self._persist_delete(agent_id)
        self._bus.publish_new(
            EventName.AGENT_DEREGISTERED,
            producer="agent-registry",
            payload={"agent_id": agent_id},
        )
        log.info("agent deregistered", extra={"agent": agent_id})

    def heartbeat(self, agent_id: str) -> None:
        with self._lock:
            agent = self._agents.get(agent_id)
            if agent is None:
                raise NotFoundError(f"agent not found: {agent_id}")
            agent.last_heartbeat_at = utcnow()

    def note_execution(self, agent_id: str | None, *, failed: bool) -> None:
        if agent_id is None:
            return
        with self._lock:
            agent = self._agents.get(agent_id)
            if agent is None:
                return
            agent.execution_count += 1
            if failed:
                agent.failure_count += 1

    # ------------------------------------------------------------------ #
    # Discovery
    # ------------------------------------------------------------------ #

    def get(self, agent_id: str) -> RegisteredAgent:
        with self._lock:
            agent = self._agents.get(agent_id)
        if agent is None:
            raise NotFoundError(f"agent not found: {agent_id}")
        return agent

    def list_agents(self) -> list[RegisteredAgent]:
        with self._lock:
            agents = sorted(self._agents.values(), key=lambda a: a.definition.agent_id)
        return list(agents)

    def discover(self, capability: str) -> list[RegisteredAgent]:
        """Healthy, executable agents advertising the requested capability."""
        with self._lock:
            candidates = list(self._agents.values())
        result = []
        for agent in candidates:
            caps = {str(c) for c in agent.definition.capabilities}
            if capability in caps and agent.status(
                heartbeat_timeout_seconds=HEARTBEAT_TIMEOUT_SECONDS
            ) is AgentStatus.OPERATIONAL:
                result.append(agent)
        return result

    # ------------------------------------------------------------------ #
    # Persistence snapshot
    # ------------------------------------------------------------------ #

    def _persist(self, definition: AgentDefinition, *, builtin: bool) -> None:
        """Snapshot the registration (observability only - best effort).

        The in-memory registry is the source of truth; a degraded database
        must not block agent registration, and startup must not crash when
        the database is unavailable (health reporting shows that instead).
        """
        try:
            with self._session_factory() as session:
                row = session.get(AgentRecord, definition.agent_id)
                if row is None:
                    row = AgentRecord(id=definition.agent_id)
                    session.add(row)
                row.name = definition.name
                row.description = definition.description
                row.capabilities = [str(c) for c in definition.capabilities]
                row.version = definition.version
                row.status = "registered"
                row.is_builtin = builtin
                session.commit()
        except Exception as exc:  # noqa: BLE001 - snapshot is best-effort
            log.warning("agent snapshot persist failed",
                        extra={"agent": definition.agent_id, "exception": str(exc)})

    def _persist_delete(self, agent_id: str) -> None:
        try:
            with self._session_factory() as session:
                row = session.get(AgentRecord, agent_id)
                if row is not None:
                    session.delete(row)
                    session.commit()
        except Exception as exc:  # noqa: BLE001 - snapshot is best-effort
            log.warning("agent snapshot delete failed",
                        extra={"agent": agent_id, "exception": str(exc)})
