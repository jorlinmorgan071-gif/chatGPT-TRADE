"""Mission worker: executes queued mission jobs.

One worker process claims jobs from the ``mission_jobs`` table, runs the
orchestrator workflow on behalf of the job's owner, and records the
outcome. Correctness comes from the queue module (exactly-once claim,
lease recovery, bounded retries); this module adds the process:

- poll loop with configurable interval;
- lease heartbeat thread so long missions survive the lease window;
- graceful shutdown: SIGTERM/SIGINT stops claiming, finishes the job in
  flight, then exits 0;
- startup + periodic lease recovery so a crashed worker's jobs retry.

Entry points: ``python -m moneypulator.worker`` or the ``moneypulator-worker``
console script. Configuration via ``MONEYPULATOR_WORKER_*`` settings (see
docs/environment-variables.md).

The worker re-resolves the job owner's principal at execution time: a
user deactivated between enqueue and execution fails the job honestly
(code ``user_inactive``) instead of executing for a stale identity.
"""

from __future__ import annotations

import signal
import threading
from typing import TYPE_CHECKING, Any

from ..common import utcnow
from ..config import Settings
from ..db.models import User
from ..logging import configure_logging, get_logger
from ..observability.metrics import METRICS
from ..orchestration.models import MissionStatus
from ..security.auth import Principal
from ..security.permissions import resolve_permissions
from . import queue

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

log = get_logger("moneypulator.worker")


def _principal_for(session: Session, user_id: str) -> Principal | None:
    user = session.get(User, user_id)
    if user is None or not user.is_active:
        return None
    return Principal(
        user_id=user.id,
        username=user.username,
        role=user.role,
        permissions=resolve_permissions(user.role, None),
        via="mission_worker",
    )


class MissionWorker:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker[Session],
        orchestrator: Any,
        worker_id: str | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._orchestrator = orchestrator
        self.worker_id = worker_id or f"worker-{utcnow().strftime('%Y%m%d%H%M%S')}-{id(self):x}"
        self._stop = threading.Event()
        self._stop_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def request_stop(self) -> None:
        """Idempotent, signal-safe: stop claiming; finish the job in flight."""
        with self._stop_lock:
            self._stop.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def run_forever(self) -> int:
        """Poll loop. Returns an exit code (0 on graceful shutdown)."""
        recovered = queue.recover_expired_leases(self._session_factory)
        if recovered:
            log.info("recovered expired leases on startup",
                     extra={"worker": self.worker_id, "recovered": recovered})
        log.info("worker started", extra={
            "worker": self.worker_id,
            "poll_interval_s": self._settings.worker_poll_interval_seconds,
            "lease_seconds": self._settings.worker_lease_seconds,
        })
        try:
            while not self.stopping:
                self._recover_periodically()
                self._note_queue_metrics()
                worked = self.run_once()
                if not worked and not self._stop.wait(
                    timeout=self._settings.worker_poll_interval_seconds
                ):
                    continue
        finally:
            log.info("worker stopped", extra={"worker": self.worker_id})
        return 0

    _last_recovery: Any = None

    def _note_queue_metrics(self) -> None:
        """Per-poll observability: queue depth by state + oldest queued
        job age (worker lag). Counts only - never job content."""
        from sqlalchemy import select

        from ..db.models import MissionJob

        try:
            with self._session_factory() as session:
                depths = queue.queue_depth(self._session_factory)
                oldest = session.scalar(
                    select(MissionJob.created_at)
                    .where(MissionJob.status == "queued")
                    .order_by(MissionJob.created_at.asc())
                    .limit(1)
                )
            age_s = (
                (utcnow() - oldest).total_seconds() if oldest is not None else None
            )
            METRICS.note_worker_poll(
                queue_depth_by_status=depths, oldest_pending_age_s=age_s
            )
        except Exception:  # noqa: BLE001 - observability must never kill the loop
            pass

    def _recover_periodically(self) -> None:
        """Recover dead workers' leases once per lease window."""
        import time

        now = time.monotonic()
        window = max(5.0, self._settings.worker_lease_seconds / 2)
        if self._last_recovery is None or (now - self._last_recovery) >= window:
            self._last_recovery = now
            recovered = queue.recover_expired_leases(self._session_factory)
            if recovered:
                log.info("recovered expired leases", extra={
                    "worker": self.worker_id, "recovered": recovered})

    # ------------------------------------------------------------------ #
    # Execution
    # ------------------------------------------------------------------ #

    def run_once(self) -> bool:
        """Claim and execute at most one job. True if a job was processed."""
        job = queue.claim_next(
            self._session_factory,
            worker_id=self.worker_id,
            lease_seconds=self._settings.worker_lease_seconds,
        )
        if job is None:
            return False

        log.info("job claimed", extra={
            "worker": self.worker_id, "job_id": job.id,
            "workflow": job.workflow, "attempt": job.attempts + 1,
            "trace_id": job.trace_id,
        })
        heartbeat = _Heartbeat(
            session_factory=self._session_factory,
            job_id=job.id,
            worker_id=self.worker_id,
            lease_seconds=self._settings.worker_lease_seconds,
            # Extend at ~1/3 of the lease window; small floor so short
            # leases (tests) still beat the expiry.
            interval=max(0.05, self._settings.worker_lease_seconds / 3),
        )
        heartbeat.start()
        try:
            self._execute(job)
        finally:
            heartbeat.stop()
        return True

    def _execute(self, job: Any) -> None:
        from ..errors import AppError

        # Resolve the owner's principal NOW (not at enqueue time).
        with self._session_factory() as session:
            principal = _principal_for(session, job.user_id)
        if principal is None:
            queue.complete(
                self._session_factory,
                job_id=job.id,
                worker_id=self.worker_id,
                status="failed",
                mission_id=None,
                failure={
                    "code": "user_inactive",
                    "message": "job owner is inactive or missing; refusing to execute",
                },
            )
            log.warning("job refused: owner inactive", extra={
                "worker": self.worker_id, "job_id": job.id})
            return

        try:
            record = self._orchestrator.run(job.workflow, job.input or {}, principal)
        except AppError as exc:
            # Workflow-level expected failure (bad workflow name etc.) -
            # deterministic; do not retry, record as failed.
            queue.complete(
                self._session_factory,
                job_id=job.id,
                worker_id=self.worker_id,
                status="failed",
                mission_id=None,
                failure={"code": exc.code, "message": exc.message},
            )
            return
        except Exception as exc:  # noqa: BLE001 - infrastructure failure
            new_status = queue.fail_with_retry(
                self._session_factory,
                job_id=job.id,
                worker_id=self.worker_id,
                reason=str(exc) or exc.__class__.__name__,
                backoff_base_seconds=self._settings.worker_backoff_base_seconds,
            )
            log.warning("job infrastructure failure", extra={
                "worker": self.worker_id, "job_id": job.id,
                "new_status": new_status, "reason": str(exc)})
            return

        status = {
            MissionStatus.SUCCEEDED: "succeeded",
            MissionStatus.PARTIAL: "partial",
            MissionStatus.FAILED: "failed",
        }[record.status]
        failure = None
        if status == "failed":
            failure = {
                "code": "mission_failed",
                "message": "workflow completed with all tasks failed",
                "error_count": record.error_count,
            }
        queue.complete(
            self._session_factory,
            job_id=job.id,
            worker_id=self.worker_id,
            status=status,
            mission_id=record.mission_id,
            failure=failure,
        )
        log.info("job completed", extra={
            "worker": self.worker_id, "job_id": job.id,
            "status": status, "mission_id": record.mission_id,
        })


class _Heartbeat:
    """Background lease extension while a job runs."""

    def __init__(
        self, *, session_factory, job_id: str, worker_id: str,
        lease_seconds: float, interval: float,
    ) -> None:
        self._session_factory = session_factory
        self._job_id = job_id
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name=f"lease-heartbeat-{self._job_id}", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self._interval + 1.0)

    def _loop(self) -> None:
        while not self._stop.wait(timeout=self._interval):
            queue.extend_lease(
                self._session_factory,
                job_id=self._job_id,
                worker_id=self._worker_id,
                lease_seconds=self._lease_seconds,
            )


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - CLI entry
    """Console entry point: ``moneypulator-worker`` / ``python -m moneypulator.worker``."""
    settings = Settings()
    configure_logging(settings.log_level)

    # Standalone worker: build the app wiring without the HTTP server.
    from ..app import build_platform

    platform = build_platform(settings)
    worker = MissionWorker(
        settings=settings,
        session_factory=platform.session_factory,
        orchestrator=platform.orchestrator,
        worker_id=settings.worker_id or None,
    )

    def _handle_signal(signum, _frame):  # noqa: ANN001
        log.info("signal received", extra={"worker": worker.worker_id, "signum": signum})
        worker.request_stop()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    return worker.run_forever()
