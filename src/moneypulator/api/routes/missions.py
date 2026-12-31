"""Orchestration endpoints: run workflows, inspect missions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from ...db.models import MissionTask
from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, require
from ..schemas import (
    ListEnvelope,
    MissionOut,
    RunMissionRequest,
    TaskOutcomeOut,
    WorkflowOut,
)

router = APIRouter(
    prefix="/api/v1/missions",
    tags=["orchestrator"],
    dependencies=[Depends(require(Permission.ORCHESTRATOR_RUN))],
)


@router.get("/workflows", response_model=list[WorkflowOut])
async def list_workflows(request: Request) -> list[WorkflowOut]:
    orchestrator = request.app.state.orchestrator
    return [WorkflowOut(**wf) for wf in orchestrator.list_workflows()]


@router.post("", response_model=MissionOut, summary="Run a workflow synchronously")
async def run_mission(
    body: RunMissionRequest, request: Request, principal: PrincipalDep
) -> MissionOut:
    orchestrator = request.app.state.orchestrator
    record = orchestrator.run(body.workflow, body.input, principal)
    return _mission_out(record.model_dump(mode="json"), tasks_from=None)


@router.get("", response_model=ListEnvelope)
async def list_missions(
    request: Request,
    principal: PrincipalDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ListEnvelope:
    orchestrator = request.app.state.orchestrator
    rows = orchestrator.list_missions(user_id=principal.user_id, limit=limit, offset=offset)
    items = [_mission_out(_mission_to_dict(m), tasks_from=None) for m in rows]
    return ListEnvelope(items=items, limit=limit, offset=offset)


@router.get("/{mission_id}", response_model=MissionOut)
async def get_mission(
    mission_id: str, request: Request, principal: PrincipalDep, db: DbDep
) -> MissionOut:
    orchestrator = request.app.state.orchestrator
    mission = orchestrator.get_mission(mission_id, user_id=principal.user_id)
    task_rows = db.scalars(
        select(MissionTask)
        .where(MissionTask.mission_id == mission.id)
        .order_by(MissionTask.created_at.asc())
    ).all()
    tasks = [
        TaskOutcomeOut(
            task_key=t.task_key,
            capability=t.capability,
            status=t.status,
            assigned_agent=t.assigned_agent_id,
            attempts=t.attempts,
            output=t.output,
            error=t.error,
            duration_ms=t.duration_ms,
        )
        for t in task_rows
    ]
    return _mission_out(_mission_to_dict(mission), tasks_from=tasks)


def _mission_to_dict(m) -> dict:
    return {
        "mission_id": m.id,
        "workflow": m.workflow,
        "status": m.status,
        "trace_id": m.trace_id,
        "input": m.input,
        "summary": m.summary,
        "error_count": m.error_count,
        "created_at": m.created_at,
        "finished_at": m.finished_at,
    }


def _mission_out(data: dict, tasks_from) -> MissionOut:
    return MissionOut(
        mission_id=data["mission_id"],
        workflow=data["workflow"],
        status=data["status"],
        trace_id=data["trace_id"],
        input=data.get("input"),
        summary=data.get("summary"),
        error_count=data.get("error_count", 0),
        created_at=data.get("created_at"),
        finished_at=data.get("finished_at"),
        tasks=tasks_from or [
            TaskOutcomeOut(
                task_key=o["task_key"],
                capability=o["capability"],
                status=o["status"],
                assigned_agent=o.get("assigned_agent"),
                attempts=o.get("attempts", 0),
                output=o.get("output"),
                error=o.get("error"),
                duration_ms=o.get("duration_ms"),
            )
            for o in data.get("outcomes", [])
        ],
    )
