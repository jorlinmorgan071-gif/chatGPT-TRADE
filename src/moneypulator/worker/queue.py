"""Durable mission job queue (Mission 03 worker).

Database-backed queue for long-running missions, following the existing
modular-monolith + SQLAlchemy patterns. No Redis, no broker: the
``mission_jobs`` table is the single source of truth.

Correctness contracts (all tested):

- **Idempotent enqueue.** An ``idempotency_key`` unique per user makes
  duplicate submissions return the original job instead of creating a
  second one.
- **Exactly-once claim.** ``claim_next`` selects the oldest due job and
  flips it with a conditional UPDATE guarded by ``status='queued'``
  (select-then-CAS). SQLite serializes writers; PostgreSQL row-locks the
  updated row. A racing worker that lost the row simply tries the next
  candidate - two workers can never hold the same job.
- **Crash recovery.** ``recover_expired_leases`` requeues ``running``
  rows whose lease expired, so a dead worker's job is retried after the
  lease window - without touching jobs whose worker is alive (heartbeat
  extends the lease).
- **Bounded retries.** Infrastructure failures requeue with exponential
  backoff until ``max_attempts``; beyond that the job moves to the
  terminal ``dead`` state (dead-letter). A workflow that COMPLETED with
  a failed/partial mission is NOT retried - the workflow did its job;
  retrying a deterministic computation cannot change the outcome.
- **Non-idempotent external actions never enter this queue.** Queued
  workflows run deterministic research/analysis only; trading actions
  (order submission etc.) are interactive tool calls by design.

Concurrency note (SQLite): the claim is atomic under SQLite's
single-writer model, so multi-worker correctness holds; sustained
multi-worker THROUGHPUT is bounded by that single writer. For
production multi-worker deployments use PostgreSQL via
``MONEYPULATOR_DATABASE_URL`` - the claim statement is plain
SQLAlchemy Core and runs on both dialects.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..common import new_id, new_trace_id, utcnow
from ..db.models import MissionJob
from ..errors import ConflictError, InvalidInputError, NotFoundError

if TYPE_CHECKING:
    from sqlalchemy.orm import sessionmaker

#: Job states (closed set).
JOB_STATES = frozenset(
    {"queued", "running", "succeeded", "partial", "failed", "cancelled", "dead"}
)

#: States a user may cancel from.
CANCELLABLE_STATES = frozenset({"queued"})


def enqueue(
    session: Session,
    *,
    user_id: str,
    workflow: str,
    input_payload: dict[str, Any],
    idempotency_key: str | None = None,
    max_attempts: int = 3,
) -> MissionJob:
    """Create (or return the existing) queued job. Caller commits.

    Idempotency is enforced by a per-user UNIQUE constraint; two
    concurrent enqueues with the same key race past the SELECT, and the
    loser of the INSERT race recovers by re-reading the winner's row
    instead of surfacing an IntegrityError.
    """
    if idempotency_key:
        existing = session.scalar(
            select(MissionJob).where(
                MissionJob.user_id == user_id,
                MissionJob.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.status == "cancelled":
                raise ConflictError(
                    "a previous job with this idempotency key was cancelled; "
                    "choose a new key",
                    details={"idempotency_key": idempotency_key, "status": "cancelled"},
                )
            return existing  # idempotent: same key, same job

    job = MissionJob(
        id=new_id("mjb"),
        user_id=user_id,
        workflow=workflow,
        input=input_payload,
        idempotency_key=idempotency_key,
        status="queued",
        attempts=0,
        max_attempts=max_attempts,
        next_run_at=utcnow(),
        trace_id=new_trace_id(),
        created_at=utcnow(),
    )
    session.add(job)
    try:
        session.flush()
    except IntegrityError:
        # Lost the INSERT race for this (user, idempotency_key): the
        # winner's row is what idempotency means - return it.
        if idempotency_key is None:
            raise
        session.rollback()
        winner = session.scalar(
            select(MissionJob).where(
                MissionJob.user_id == user_id,
                MissionJob.idempotency_key == idempotency_key,
            )
        )
        if winner is None:
            raise
        return winner
    return job


def claim_next(
    session_factory: sessionmaker[Session],
    *,
    worker_id: str,
    lease_seconds: float,
    now=None,
    max_spin: int = 25,
) -> MissionJob | None:
    """Atomically claim the OLDEST due job, or None if the queue is empty.

    Select-then-CAS: pick the oldest candidate id, then flip it to
    ``running`` with a conditional UPDATE guarded by ``status='queued'``.
    The guard makes the claim exactly-once across concurrent workers on
    both SQLite (single writer) and PostgreSQL (row lock): if another
    worker won the row between SELECT and UPDATE, our UPDATE matches
    nothing and we retry with the next candidate. The short transaction
    never spans job execution.
    """
    now = now or utcnow()
    with session_factory() as session:
        for _ in range(max_spin):
            candidate_id = session.execute(
                select(MissionJob.id)
                .where(
                    MissionJob.status == "queued",
                    MissionJob.next_run_at <= now,
                )
                .order_by(MissionJob.next_run_at.asc(), MissionJob.created_at.asc())
                .limit(1)
            ).scalar_one_or_none()
            if candidate_id is None:
                return None
            claimed = session.execute(
                update(MissionJob)
                .where(
                    MissionJob.id == candidate_id,
                    MissionJob.status == "queued",
                )
                .values(
                    status="running",
                    leased_by=worker_id,
                    lease_expires_at=now + timedelta(seconds=lease_seconds),
                    started_at=now,
                )
                .returning(MissionJob.id)
            ).scalar_one_or_none()
            if claimed is not None:
                job = session.get(MissionJob, claimed)
                session.commit()
                session.expunge(job)
                return job
            # Lost the race for this candidate: try the next one.
        return None


def extend_lease(
    session_factory: sessionmaker[Session],
    *,
    job_id: str,
    worker_id: str,
    lease_seconds: float,
) -> bool:
    """Heartbeat: extend the lease of a job this worker still holds."""
    with session_factory() as session:
        rows = session.execute(
            update(MissionJob)
            .where(
                MissionJob.id == job_id,
                MissionJob.leased_by == worker_id,
                MissionJob.status == "running",
            )
            .values(lease_expires_at=utcnow() + timedelta(seconds=lease_seconds))
            .returning(MissionJob.id)
        ).scalar_one_or_none()
        session.commit()
        return rows is not None


def recover_expired_leases(
    session_factory: sessionmaker[Session],
    *,
    now=None,
) -> int:
    """Requeue ``running`` jobs whose lease expired (dead-worker recovery).

    The attempt counter is incremented: the crashed execution consumed
    an attempt, which bounds crash-loop retries via the same
    ``max_attempts`` dead-letter discipline.
    """
    now = now or utcnow()
    with session_factory() as session:
        recovered = session.execute(
            update(MissionJob)
            .where(
                MissionJob.status == "running",
                MissionJob.lease_expires_at.is_not(None),
                MissionJob.lease_expires_at <= now,
            )
            .values(
                status="queued",
                leased_by=None,
                lease_expires_at=None,
                attempts=MissionJob.attempts + 1,
                next_run_at=now,
                failure={
                    "code": "lease_expired",
                    "message": "worker lease expired; job requeued for recovery",
                },
            )
            .returning(MissionJob.id)
        ).scalars().all()
        session.commit()
        return len(recovered)


def complete(
    session_factory: sessionmaker[Session],
    *,
    job_id: str,
    worker_id: str,
    status: str,
    mission_id: str | None = None,
    failure: dict[str, Any] | None = None,
) -> None:
    """Record a completed execution outcome (succeeded/partial/failed)."""
    if status not in {"succeeded", "partial", "failed"}:
        raise InvalidInputError(f"invalid completion status: {status}")
    with session_factory() as session:
        job = session.get(MissionJob, job_id)
        if job is None:
            raise NotFoundError(f"job not found: {job_id}")
        if job.leased_by != worker_id or job.status != "running":
            raise ConflictError(
                "job is not held by this worker",
                details={"job_id": job_id, "status": job.status},
            )
        job.status = status
        job.mission_id = mission_id
        job.failure = failure
        job.leased_by = None
        job.lease_expires_at = None
        job.finished_at = utcnow()
        session.commit()


def fail_with_retry(
    session_factory: sessionmaker[Session],
    *,
    job_id: str,
    worker_id: str,
    reason: str,
    code: str = "execution_error",
    backoff_base_seconds: float,
) -> str:
    """Infrastructure failure: requeue with backoff or dead-letter.

    Returns the new status (``queued`` or ``dead``).
    """
    with session_factory() as session:
        job = session.get(MissionJob, job_id)
        if job is None:
            raise NotFoundError(f"job not found: {job_id}")
        attempts = job.attempts + 1
        failure = {"code": code, "message": reason, "attempt": attempts}
        job.attempts = attempts
        job.failure = failure
        job.leased_by = None
        job.lease_expires_at = None
        if attempts >= job.max_attempts:
            job.status = "dead"
            job.next_run_at = utcnow()
            job.finished_at = utcnow()
            new_status = "dead"
        else:
            # Exponential backoff, capped at 10x the base.
            delay = min(backoff_base_seconds * (2 ** (attempts - 1)), backoff_base_seconds * 10)
            job.status = "queued"
            job.next_run_at = utcnow() + timedelta(seconds=delay)
            new_status = "queued"
        session.commit()
        return new_status


def cancel(session: Session, *, job_id: str, user_id: str) -> MissionJob:
    """User-initiated cancel; only queued jobs are cancellable."""
    job = session.get(MissionJob, job_id)
    if job is None or job.user_id != user_id:
        raise NotFoundError("mission job not found")
    if job.status not in CANCELLABLE_STATES:
        raise ConflictError(
            f"job cannot be cancelled from state '{job.status}'",
            details={"job_id": job_id, "status": job.status},
        )
    job.status = "cancelled"
    job.finished_at = utcnow()
    session.flush()
    return job


def queue_depth(session_factory: sessionmaker[Session]) -> dict[str, int]:
    """Honest queue statistics for health/observability."""
    from sqlalchemy import func

    with session_factory() as session:
        rows = session.execute(
            select(MissionJob.status, func.count())
            .group_by(MissionJob.status)
        ).all()
        return {status: count for status, count in rows}
