"""Orchestration engine.

Execution model:
1. Validate the request against the workflow's input model.
2. Persist a ``missions`` row (RUNNING) and emit MISSION_STARTED.
3. Plan tasks, then execute INDEPENDENT tasks in parallel (bounded thread
   pool). Each task owns its own DB session and transaction - concurrent
   agents can never corrupt shared state.
4. Route each task by capability to a discovered, operational agent
   (round-robin across candidates).
5. Aggregate results (including conflicting-result detection), persist the
   final mission state and emit MISSION_COMPLETED.

Task-level failures are recorded and isolated: a failed task can never fail
the whole mission process. Unexpected internal errors are logged and turned
into a failed outcome, never propagated raw to callers.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from ..common import new_id, new_trace_id, utcnow
from ..db.models import Mission, MissionTask
from ..errors import InvalidInputError, NotFoundError
from ..events.ambient import bind_session
from ..events.contracts import EventName
from ..logging import get_logger
from ..security.auth import Principal
from ..tools.types import ToolContext
from .models import MissionRecord, MissionStatus, TaskOutcome, TaskSpec, TaskStatus
from .workflows import Workflow

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from ..agents.registry import AgentRegistry
    from ..agents.types import AgentClient, RegisteredAgent
    from ..config import Settings
    from ..events.bus import EventBus
    from ..tools.registry import ToolRegistry

log = get_logger("moneypulator.orchestrator")


class Orchestrator:
    def __init__(
        self,
        *,
        workflows: dict[str, Workflow],
        agents: AgentRegistry,
        tools: ToolRegistry,
        session_factory: sessionmaker[Session],
        bus: EventBus,
        settings: Settings,
    ) -> None:
        self._workflows = workflows
        self._agents = agents
        self._tools = tools
        self._session_factory = session_factory
        self._bus = bus
        self._settings = settings
        self._rr_lock = threading.Lock()
        self._rr_index = 0

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def list_workflows(self) -> list[dict[str, Any]]:
        return [
            {"name": wf.name, "description": wf.description}
            for wf in self._workflows.values()
        ]

    def validate_mission_input(
        self, workflow_name: str, raw_input: dict[str, Any]
    ) -> Any:
        """Validate workflow name + input against the workflow's model.

        Shared by ``run`` and the async-job enqueue endpoint so invalid
        submissions fail fast (422) instead of failing later in the
        worker. Returns the validated model.
        """
        workflow = self._workflows.get(workflow_name)
        if workflow is None:
            raise NotFoundError(
                f"unknown workflow: {workflow_name}",
                details={"available": sorted(self._workflows)},
            )
        try:
            return workflow.input_model.model_validate(raw_input)
        except ValidationError as exc:
            errors = [
                {"loc": [str(p) for p in e["loc"]], "message": e["msg"], "type": e["type"]}
                for e in exc.errors()
            ]
            raise InvalidInputError(
                f"invalid input for workflow '{workflow_name}'", details=errors
            ) from exc

    def run(
        self,
        workflow_name: str,
        raw_input: dict[str, Any],
        principal: Principal,
    ) -> MissionRecord:
        validated = self.validate_mission_input(workflow_name, raw_input)
        workflow = self._workflows[workflow_name]

        mission_id = new_id("msn")
        trace_id = new_trace_id()
        created_at = utcnow()
        specs = workflow.plan(validated)

        with self._session_factory() as session:
            session.add(
                Mission(
                    id=mission_id,
                    trace_id=trace_id,
                    workflow=workflow_name,
                    requested_by_user_id=principal.user_id,
                    status=MissionStatus.RUNNING,
                    input=raw_input,
                    created_at=created_at,
                    started_at=utcnow(),
                )
            )
            session.commit()

        self._bus.publish_new(
            EventName.MISSION_STARTED,
            producer="orchestrator",
            correlation_id=trace_id,
            causation_id=mission_id,
            actor_user_id=principal.user_id,
            payload={"workflow": workflow_name, "task_count": len(specs)},
        )

        outcomes = self._execute_all(mission_id, trace_id, specs, principal)

        error_count = sum(1 for o in outcomes if o.status is TaskStatus.FAILED)
        if outcomes and error_count == 0:
            status = MissionStatus.SUCCEEDED
        elif error_count == len(outcomes):
            status = MissionStatus.FAILED
        else:
            status = MissionStatus.PARTIAL

        summary = workflow.aggregate(validated, outcomes)
        finished_at = utcnow()

        with self._session_factory() as session:
            mission = session.get(Mission, mission_id)
            if mission is not None:
                mission.status = str(status)
                mission.summary = summary
                mission.error_count = error_count
                mission.finished_at = finished_at
                session.commit()

        self._bus.publish_new(
            EventName.MISSION_COMPLETED,
            producer="orchestrator",
            correlation_id=trace_id,
            causation_id=mission_id,
            actor_user_id=principal.user_id,
            payload={
                "workflow": workflow_name,
                "status": str(status),
                "error_count": error_count,
                "detail": f"Mission '{workflow_name}' finished with status {status}",
            },
        )

        return MissionRecord(
            mission_id=mission_id,
            workflow=workflow_name,
            status=status,
            trace_id=trace_id,
            requested_by=principal.user_id,
            input=raw_input,
            outcomes=outcomes,
            summary=summary,
            error_count=error_count,
            created_at=created_at,
            finished_at=finished_at,
        )

    def get_mission(self, mission_id: str, *, user_id: str) -> Mission:
        """Load a mission owned by ``user_id`` (isolation enforced)."""
        with self._session_factory() as session:
            mission = session.get(Mission, mission_id)
            if mission is None or mission.requested_by_user_id != user_id:
                raise NotFoundError("mission not found")
            session.expunge(mission)
            return mission

    def list_missions(self, *, user_id: str, limit: int = 50, offset: int = 0) -> list[Mission]:
        from sqlalchemy import select

        with self._session_factory() as session:
            stmt = (
                select(Mission)
                .where(Mission.requested_by_user_id == user_id)
                .order_by(Mission.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            rows = list(session.scalars(stmt))
            for row in rows:
                session.expunge(row)
            return rows

    # ------------------------------------------------------------------ #
    # Task execution
    # ------------------------------------------------------------------ #

    def _execute_all(
        self,
        mission_id: str,
        trace_id: str,
        specs: list[TaskSpec],
        principal: Principal,
    ) -> list[TaskOutcome]:
        if not specs:
            return []
        outcomes: list[TaskOutcome] = []
        workers = max(1, min(self._settings.orchestrator_max_workers, len(specs)))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="mission") as pool:
            futures = {
                pool.submit(
                    self._execute_task, mission_id, trace_id, spec, principal
                ): spec.task_key
                for spec in specs
            }
            by_key: dict[str, TaskOutcome] = {}
            for future in as_completed(futures):
                task_key = futures[future]
                try:
                    by_key[task_key] = future.result()
                except Exception as exc:  # noqa: BLE001 - engine must not die
                    log.error(
                        "task execution crashed",
                        extra={"task": task_key, "exception": str(exc)},
                    )
                    by_key[task_key] = TaskOutcome(
                        task_key=task_key,
                        capability="unknown",
                        status=TaskStatus.FAILED,
                        error={"code": "internal_error", "message": "task execution crashed"},
                    )
            outcomes = [by_key[spec.task_key] for spec in specs if spec.task_key in by_key]
        return outcomes

    def _execute_task(
        self,
        mission_id: str,
        trace_id: str,
        spec: TaskSpec,
        principal: Principal,
    ) -> TaskOutcome:
        """Runs in a worker thread with its OWN session/transaction."""
        started_at = utcnow()
        task_row_id = new_id("tsk")
        assigned_agent: str | None = None
        attempts = 0
        output: dict[str, Any] | None = None
        error: dict[str, Any] | None = None
        status = TaskStatus.FAILED

        with self._session_factory() as session:
            session.add(
                MissionTask(
                    id=task_row_id,
                    mission_id=mission_id,
                    task_key=spec.task_key,
                    capability=spec.capability,
                    description=spec.description,
                    status=str(TaskStatus.RUNNING),
                    input=spec.input,
                    created_at=started_at,
                    started_at=started_at,
                )
            )
            session.commit()

        client: AgentClient | None = None
        candidates = self._agents.discover(spec.capability)
        if candidates:
            agent = self._pick_agent(candidates)
            assigned_agent = agent.definition.agent_id
            client = agent.client

        if client is None:
            reason = (
                f"agent '{assigned_agent}' has no execution client"
                if assigned_agent
                else f"no operational agent provides capability '{spec.capability}'"
            )
            error = {"code": "no_agent_available", "message": reason}
        else:
            attempts = 1
            with self._session_factory() as session:
                ctx = ToolContext(
                    user_id=principal.user_id,
                    permissions=principal.permissions,
                    trace_id=trace_id,
                    db=session,
                    bus=self._bus,
                    settings=self._settings,
                    mission_id=mission_id,
                )
                with bind_session(session):
                    try:
                        output = client.execute(spec.input, ctx)
                        status = TaskStatus.SUCCEEDED
                        self._agents.note_execution(assigned_agent, failed=False)
                    except Exception as exc:  # noqa: BLE001 - task isolation
                        status = TaskStatus.FAILED
                        message = str(exc) or exc.__class__.__name__
                        code = getattr(exc, "code", "internal_error")
                        error = {"code": str(code), "message": message}
                        self._agents.note_execution(assigned_agent, failed=True)
                        log.warning(
                            "mission task failed",
                            extra={"task": spec.task_key, "agent": assigned_agent,
                                   "code": str(code), "reason": message},
                        )
                    # Persist tool executions + task outcome atomically.
                    finished = utcnow()
                    task_row = session.get(MissionTask, task_row_id)
                    if task_row is not None:
                        task_row.status = str(status)
                        task_row.assigned_agent_id = assigned_agent
                        task_row.attempts = attempts
                        task_row.output = output
                        task_row.error = error
                        task_row.finished_at = finished
                        task_row.duration_ms = int((finished - started_at).total_seconds() * 1000)
                    session.commit()
                    finished_at = finished

        finished_at = utcnow() if client is None else finished_at
        if client is None:
            # No agent ran: record the failure on the task row directly.
            with self._session_factory() as session:
                task_row = session.get(MissionTask, task_row_id)
                if task_row is not None:
                    task_row.status = str(TaskStatus.FAILED)
                    task_row.error = error
                    task_row.finished_at = finished_at
                    task_row.duration_ms = int((finished_at - started_at).total_seconds() * 1000)
                    session.commit()

        return TaskOutcome(
            task_key=spec.task_key,
            capability=spec.capability,
            status=status,
            assigned_agent=assigned_agent,
            attempts=attempts,
            output=output,
            error=error,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=int((finished_at - started_at).total_seconds() * 1000),
        )

    def _pick_agent(self, candidates: list[RegisteredAgent]) -> RegisteredAgent:
        with self._rr_lock:
            agent = candidates[self._rr_index % len(candidates)]
            self._rr_index += 1
            return agent
