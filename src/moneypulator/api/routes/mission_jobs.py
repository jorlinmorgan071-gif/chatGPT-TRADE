"""Async mission job endpoints: non-blocking enqueue, polling, cancel.

Additive contract (Mission 03): the synchronous ``POST /api/v1/missions``
remains unchanged for short workflows. Long missions are enqueued here
and executed by the worker process; clients poll the job resource until
a terminal state, then read the mission via the existing mission API.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...db.models import Mission, MissionJob
from ...errors import NotFoundError
from ...security.permissions import Permission
from ...worker import queue
from ..deps import DbDep, PrincipalDep, committing, require

router = APIRouter(
    prefix="/api/v1/mission-jobs",
    tags=["mission-jobs"],
    dependencies=[Depends(require(Permission.ORCHESTRATOR_RUN))],
)


class EnqueueMissionJobRequest(BaseModel):
    workflow: str = Field(min_length=1, max_length=64)
    input: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=128)
    max_attempts: int | None = Field(default=None, ge=1, le=10)


class MissionJobOut(BaseModel):
    job_id: str
    workflow: str
    status: str
    attempts: int
    max_attempts: int
    idempotency_key: str | None
    trace_id: str | None
    mission_id: str | None
    failure: dict[str, Any] | None
    next_run_at: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    # Present once a linked mission exists (worker execution outcome).
    mission: dict[str, Any] | None = None


@router.post("", response_model=MissionJobOut, status_code=202,
             summary="Enqueue a long-running mission (non-blocking).")
@committing
def enqueue_job(
    body: EnqueueMissionJobRequest,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
) -> MissionJobOut:
    orchestrator = request.app.state.orchestrator
    # Validate the workflow AND its input NOW (fail fast at 422) instead of
    # letting the worker discover bad input after the fact.
    orchestrator.validate_mission_input(body.workflow, body.input)

    job = queue.enqueue(
        db,
        user_id=principal.user_id,
        workflow=body.workflow,
        input_payload=body.input,
        idempotency_key=body.idempotency_key,
        max_attempts=body.max_attempts
        or request.app.state.settings.worker_max_attempts,
    )
    return _out(job, mission=None)


@router.get("", response_model=dict)
def list_jobs(
    db: DbDep,
    principal: PrincipalDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    stmt = (
        select(MissionJob)
        .where(MissionJob.user_id == principal.user_id)
        .order_by(MissionJob.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = db.scalars(stmt).all()
    return {
        "items": [_out(job, mission=None) for job in rows],
        "limit": limit,
        "offset": offset,
    }


@router.get("/{job_id}", response_model=MissionJobOut,
            summary="Poll a job; includes the linked mission when executed.")
def get_job(
    job_id: str, db: DbDep, principal: PrincipalDep
) -> MissionJobOut:
    job = _own_job(db, job_id, principal.user_id)
    mission = None
    if job.mission_id:
        row = db.get(Mission, job.mission_id)
        if row is not None and row.requested_by_user_id == principal.user_id:
            mission = {
                "mission_id": row.id,
                "status": row.status,
                "summary": row.summary,
                "error_count": row.error_count,
                "finished_at": row.finished_at,
            }
    return _out(job, mission=mission)


@router.post("/{job_id}/cancel", response_model=MissionJobOut,
             summary="Cancel a queued job (running jobs cannot be cancelled).")
@committing
def cancel_job(
    job_id: str, db: DbDep, principal: PrincipalDep
) -> MissionJobOut:
    job = queue.cancel(db, job_id=job_id, user_id=principal.user_id)
    return _out(job, mission=None)


def _own_job(db: DbDep, job_id: str, user_id: str) -> MissionJob:
    job = db.get(MissionJob, job_id)
    if job is None or job.user_id != user_id:
        raise NotFoundError("mission job not found")
    return job


def _out(job: MissionJob, *, mission: dict[str, Any] | None) -> MissionJobOut:
    return MissionJobOut(
        job_id=job.id,
        workflow=job.workflow,
        status=job.status,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        idempotency_key=job.idempotency_key,
        trace_id=job.trace_id,
        mission_id=job.mission_id,
        failure=job.failure,
        next_run_at=job.next_run_at,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        mission=mission,
    )
