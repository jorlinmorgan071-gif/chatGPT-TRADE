"""Persistent mission runner on Lin's database-backed worker queue.

Design (all states honest and observable):
- a RUNNING mission has AT MOST ONE queued tick job (idempotency key
  ``mission-tick:<mission_id>:<target_time>``); the job executes the
  ``demo_mission_tick`` workflow, which routes through the mission-runner
  agent to the demo.mission.tick tool (full platform pipeline);
- each completed tick schedules the NEXT tick: data-driven cadence (next
  candle close of the mission's timeframe + slack) or an explicit
  ``cadence_seconds``; ``stop_at``/``max_runtime_seconds`` end the mission;
- pause/cancel/emergency-stop remove the scheduled job; a paused mission's
  tick is a no-op with a recorded reason;
- restart recovery: worker lease expiry is Lin's queue contract; the tick
  itself is idempotent (keyed to the last closed candle), so a recovered
  job never duplicates observations, decisions or orders;
- RECONCILIATION (Mission 04): ``runner_status`` surfaces the executing
  worker and its lease (= the worker heartbeat: renewed every ~lease/3
  while executing; an expired lease on a running job means the worker
  died and lease recovery will requeue), the last successful tick, tick
  counters and the exact state reason - everything needed to judge a
  mission's health after a crash, restart or host sleep, without guessing;
- the runner NEVER claims a worker is alive: it reports the next scheduled
  run and an OVERDUE flag when a due job sits unclaimed — the exact
  operational prerequisite (a running worker process) is stated, not
  assumed. No overnight autonomy is promised.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ..common import utcnow
from ..db.models import DemoMissionRow, MissionJob, RiskLimitsRow
from .missions import MissionConfig, _pause_with_reason, transition

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Workflow name executed by the worker (registered in orchestration.workflows).
MISSION_TICK_WORKFLOW = "demo_mission_tick"

#: Slack after a candle close before its tick becomes due (seconds).
TICK_SLACK_SECONDS = 30.0

#: A queued job older than this many seconds past its due time is reported
#: OVERDUE (likely no worker running) — honest observation, not a guess.
OVERDUE_GRACE_SECONDS = 120.0


def _config(mission: DemoMissionRow) -> MissionConfig:
    return MissionConfig.model_validate(mission.config or {})


def next_tick_target(
    mission: DemoMissionRow, *, last_tick_id: str | None, now: datetime | None
) -> datetime | None:
    """When the next tick is due, or None if the mission should stop.

    Data-driven default: one tick per candle close of the mission's
    timeframe (next target = last closed candle open + 2x timeframe + slack);
    an explicit ``cadence_seconds`` overrides it (now + cadence)."""
    now = now or utcnow()
    config = _config(mission)
    if config.cadence_seconds is not None:
        return now + timedelta(seconds=config.cadence_seconds)
    from ..market_data.contracts import Timeframe

    timeframe = Timeframe(config.timeframe)
    if last_tick_id:
        try:
            last_open = datetime.fromisoformat(last_tick_id)
        except ValueError:
            return None
        return last_open + timedelta(
            seconds=2 * timeframe.seconds + TICK_SLACK_SECONDS
        )
    # No tick yet: due immediately (the first tick observes the current window).
    return now


def _stop_reached(mission: DemoMissionRow, now: datetime | None = None) -> str | None:
    """Reason the mission must stop now, or None."""
    now = now or utcnow()
    config = _config(mission)
    if config.stop_at:
        stop_at = datetime.fromisoformat(config.stop_at)
        if now >= stop_at:
            return f"stop_at reached ({config.stop_at})"
    if config.max_runtime_seconds is not None and mission.started_at is not None:
        runtime = (now - mission.started_at).total_seconds()
        if runtime >= config.max_runtime_seconds:
            return (
                f"max_runtime_seconds {config.max_runtime_seconds} reached "
                f"(ran {runtime:.0f}s)"
            )
    return None


def schedule_next_tick(
    session: Session,
    mission: DemoMissionRow,
    *,
    last_tick_id: str | None = None,
    now: datetime | None = None,
) -> MissionJob | None:
    """Schedule the mission's next tick job (idempotent). None + journal
    note when the mission must not continue (not running, emergency stop,
    stop conditions)."""
    from ..worker import queue

    now = now or utcnow()
    if mission.state != "running":
        _note(session, mission, f"no next tick scheduled: mission is {mission.state}")
        return None

    emergency = session.scalar(
        select(RiskLimitsRow).where(RiskLimitsRow.user_id == mission.user_id)
    )
    if emergency is not None and emergency.emergency_stop:
        _pause_with_reason(
            session, mission,
            "emergency stop active: mission runner halted by the risk guardian",
        )
        return None

    stop_reason = _stop_reached(mission, now)
    if stop_reason:
        transition(session, mission, "completed", reason=stop_reason)
        return None

    target = next_tick_target(mission, last_tick_id=last_tick_id, now=now)
    if target is None:
        _pause_with_reason(
            session, mission,
            f"runner could not compute the next tick target from {last_tick_id!r}",
        )
        return None

    idempotency_key = f"mission-tick:{mission.id}:{target.isoformat()}"
    job = queue.enqueue(
        session,
        user_id=mission.user_id,
        workflow=MISSION_TICK_WORKFLOW,
        input_payload={"mission_id": mission.id},
        idempotency_key=idempotency_key,
        max_attempts=3,
    )
    if job.next_run_at is None or job.next_run_at < target:
        job.next_run_at = target  # delayed schedule (additive use of Lin's queue)
        session.flush()
    return job


def start_mission(
    session: Session, mission: DemoMissionRow, *, reason: str = "started by user"
) -> dict[str, Any]:
    """Pause -> running + schedule the first tick (idempotent)."""
    from ..common import new_id
    from ..db.models import DemoMissionEventRow

    if mission.state == "running":
        # Already running: ensure exactly one scheduled job exists.
        job = scheduled_job(session, mission)
        if job is None:
            job = schedule_next_tick(session, mission)
        return {"mission_id": mission.id, "state": "running",
                "job_id": job.id if job else None, "already_running": True}
    transition(session, mission, "running", reason=reason)
    job = schedule_next_tick(session, mission)
    session.add(
        DemoMissionEventRow(
            id=new_id("dme"),
            mission_id=mission.id,
            user_id=mission.user_id,
            kind="runner",
            payload={
                "action": "started",
                "workflow": MISSION_TICK_WORKFLOW,
                "job_id": job.id if job else None,
                "next_run_at": job.next_run_at.isoformat() if job else None,
            },
            occurred_at=utcnow(),
        )
    )
    session.flush()
    return {
        "mission_id": mission.id, "state": "running",
        "job_id": job.id if job else None,
        "next_run_at": job.next_run_at.isoformat() if job else None,
    }


def scheduled_job(session: Session, mission: DemoMissionRow) -> MissionJob | None:
    """The mission's single QUEUED tick job, if any."""
    rows = list(
        session.scalars(
            select(MissionJob).where(
                MissionJob.workflow == MISSION_TICK_WORKFLOW,
                MissionJob.user_id == mission.user_id,
                MissionJob.status == "queued",
            ).order_by(MissionJob.next_run_at.asc())
        )
    )
    for row in rows:
        if (row.input or {}).get("mission_id") == mission.id:
            return row
    return None


def cancel_scheduled_ticks(session: Session, mission: DemoMissionRow) -> int:
    """Cancel the mission's queued tick jobs (pause/cancel/stop)."""
    from ..worker import queue

    cancelled = 0
    rows = list(
        session.scalars(
            select(MissionJob).where(
                MissionJob.workflow == MISSION_TICK_WORKFLOW,
                MissionJob.user_id == mission.user_id,
                MissionJob.status == "queued",
            )
        )
    )
    for row in rows:
        if (row.input or {}).get("mission_id") == mission.id:
            queue.cancel(session, job_id=row.id, user_id=mission.user_id)
            cancelled += 1
    return cancelled


def _mission_jobs(session: Session, mission: DemoMissionRow, status: str) -> list[MissionJob]:
    """The mission's tick jobs in a given queue state."""
    rows = list(
        session.scalars(
            select(MissionJob).where(
                MissionJob.workflow == MISSION_TICK_WORKFLOW,
                MissionJob.user_id == mission.user_id,
                MissionJob.status == status,
            )
        )
    )
    return [row for row in rows if (row.input or {}).get("mission_id") == mission.id]


def runner_status(session: Session, mission: DemoMissionRow) -> dict[str, Any]:
    """Honest runner state for mission views: next scheduled run, overdue
    flag, the exact operational prerequisites, and the RECONCILIATION
    block (executing worker + lease heartbeat, last successful tick, tick
    counters, exact state reason) - everything needed to judge a
    mission's health after a crash, restart or host sleep without guessing.

    The worker heartbeat is the job LEASE: while a worker executes a tick
    it renews ``lease_expires_at`` every ~lease/3, so a running job with a
    future lease means a live heartbeat; an expired lease on a running job
    means the worker died and lease recovery will requeue the tick."""
    job = scheduled_job(session, mission)
    overdue = False
    overdue_seconds = None
    next_run_at = None
    if job is not None:
        next_run_at = job.next_run_at
        if job.next_run_at is not None:
            delay = (utcnow() - job.next_run_at).total_seconds()
            if delay > OVERDUE_GRACE_SECONDS:
                overdue = True
                overdue_seconds = round(delay, 1)

    running_jobs = _mission_jobs(session, mission, "running")
    executing = None
    lease_remaining = None
    if running_jobs:
        executing = running_jobs[0]
        if executing.lease_expires_at is not None:
            lease_remaining = round(
                (executing.lease_expires_at - utcnow()).total_seconds(), 1
            )
    if executing is not None and lease_remaining is not None and lease_remaining > 0:
        liveness = (
            f"tick executing on worker {executing.leased_by!r}; lease is "
            f"fresh ({lease_remaining}s remaining) - the worker's heartbeat "
            "thread renews it while the job runs"
        )
    elif executing is not None:
        liveness = (
            "tick job is running but its lease expired - the worker stopped "
            "heartbeating (crashed or the host slept); lease recovery will "
            "requeue the tick and the tick itself is idempotent"
        )
    elif job is not None:
        liveness = (
            "tick job queued but not claimed: no worker heartbeat exists "
            "until a worker claims it"
        )
    else:
        liveness = "no queued or executing tick job (mission paused/stopped)"

    from ..db.models import DemoMissionEventRow

    tick_rows = list(
        session.scalars(
            select(DemoMissionEventRow)
            .where(
                DemoMissionEventRow.mission_id == mission.id,
                DemoMissionEventRow.kind == "tick",
            )
            .order_by(DemoMissionEventRow.occurred_at.asc())
        )
    )
    last_tick_payload = (tick_rows[-1].payload or {}) if tick_rows else {}
    reconciliation = {
        "state": mission.state,
        "state_reason": mission.state_reason or None,
        "last_successful_tick": (
            mission.last_tick_at.isoformat() if mission.last_tick_at else None
        ),
        "last_tick_id": last_tick_payload.get("tick_id"),
        "last_tick_outcome": last_tick_payload.get("outcome"),
        "ticks_recorded": len(tick_rows),
        "executing": {
            "job_id": executing.id if executing else None,
            "worker": executing.leased_by if executing else None,
            "lease_expires_at": (
                executing.lease_expires_at.isoformat()
                if executing and executing.lease_expires_at is not None
                else None
            ),
            "lease_remaining_seconds": lease_remaining,
        },
        "worker_heartbeat": liveness,
    }
    return {
        "mode": "worker-scheduled (Lin's durable mission_jobs queue)",
        "workflow": MISSION_TICK_WORKFLOW,
        "next_run_at": next_run_at.isoformat() if next_run_at else None,
        "job_id": job.id if job else None,
        "overdue": overdue,
        "overdue_seconds": overdue_seconds,
        "reconciliation": reconciliation,
        "prerequisites": (
            "worker process running (moneypulator-worker), provider "
            "operational, account enabled, no risk halt; no in-process "
            "scheduler exists and nothing runs while the host sleeps"
        ),
    }


def _note(session: Session, mission: DemoMissionRow, note: str) -> None:
    from ..common import new_id
    from ..db.models import DemoMissionEventRow

    session.add(
        DemoMissionEventRow(
            id=new_id("dme"),
            mission_id=mission.id,
            user_id=mission.user_id,
            kind="runner",
            payload={"note": note},
            occurred_at=utcnow(),
        )
    )
    session.flush()
