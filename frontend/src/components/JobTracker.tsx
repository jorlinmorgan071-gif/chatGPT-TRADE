/**
 * JobTracker — live card for an async mission job (worker-executed).
 *
 * Real lifecycle against POST /api/v1/mission-jobs + polling GET
 * /{job_id} + POST /{job_id}/cancel:
 * - queued → running → succeeded | failed (attempts/max_attempts shown live)
 * - cancel is offered ONLY while queued (the API refuses running jobs)
 * - on success the full mission record is fetched and handed to the caller
 *   for persistence into the thread
 *
 * Honest notes rendered: execution requires the worker process to be
 * running (otherwise the job honestly stays queued); polling is labelled.
 * The card is ephemeral view state — the job itself is durable server-side
 * and visible under Missions → Async jobs even after a reload.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/api/client";
import { missionJobs, missions } from "@/api/endpoints";
import type { Mission, MissionJob } from "@/api/types";

const POLL_MS = 1500;

export function JobTracker({
  jobId,
  onCompleted,
  onFailed,
}: {
  jobId: string;
  /** Called once with the full mission record after success. */
  onCompleted: (mission: Mission) => void;
  /** Called when the job reaches a non-success terminal state. */
  onFailed: (job: MissionJob) => void;
}) {
  const [job, setJob] = useState<MissionJob | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const doneRef = useRef(false);
  const onCompletedRef = useRef(onCompleted);
  const onFailedRef = useRef(onFailed);
  onCompletedRef.current = onCompleted;
  onFailedRef.current = onFailed;

  const finish = useCallback((terminal: "succeeded" | "failed" | "cancelled", current: MissionJob) => {
    if (doneRef.current) return;
    doneRef.current = true;
    if (terminal === "succeeded" && current.mission_id) {
      // Fetch the full mission (tasks, trace, summary) for the thread card.
      missions
        .get(current.mission_id)
        .then((mission) => onCompletedRef.current(mission))
        .catch((err) => {
          setError(
            err instanceof ApiError
              ? err
              : new ApiError({ status: 0, code: "internal_error", message: "Could not load the finished mission." }),
          );
        });
    } else {
      onFailedRef.current(current);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    async function poll() {
      try {
        const current = await missionJobs.get(jobId);
        if (cancelled) return;
        setJob(current);
        setError(null);
        if (current.status === "succeeded") return finish("succeeded", current);
        if (current.status === "failed" || current.status === "cancelled") {
          return finish(current.status as "failed" | "cancelled", current);
        }
        timer = setTimeout(poll, POLL_MS);
      } catch (err) {
        if (cancelled) return;
        // Polling failure is transient: keep the card, show the last state,
        // retry on the next tick. The job is durable server-side.
        setError(
          err instanceof ApiError
            ? err
            : new ApiError({ status: 0, code: "network_error", message: "Poll failed." }),
        );
        timer = setTimeout(poll, POLL_MS * 2);
      }
    }

    void poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [jobId, finish]);

  async function cancel() {
    setCancelling(true);
    try {
      const updated = await missionJobs.cancel(jobId);
      setJob(updated);
      if (updated.status === "cancelled") finish("cancelled", updated);
    } catch (err) {
      if (err instanceof ApiError) setError(err);
    } finally {
      setCancelling(false);
    }
  }

  const status = job?.status ?? "starting";
  const canCancel = status === "queued" && !cancelling;
  // Honest overdue derivation: the worker's own next_run_at has passed and
  // the job is still queued/running. This is the platform's field, not a
  // client-side guess at a deadline.
  const overdue =
    job != null &&
    (job.status === "queued" || job.status === "running") &&
    job.next_run_at != null &&
    new Date(job.next_run_at).getTime() < Date.now();

  return (
    <article className="mission-card job-card" aria-label="Background mission job">
      <header className="mission-card-head">
        <span className="mono faint">{job?.workflow ?? "…"}</span>
        <span className={`timeline-status status-${status}`}>{status}</span>
        {overdue ? (
          <span
            className="timeline-status status-failed"
            title={`The worker's next_run_at (${new Date(job!.next_run_at).toLocaleString()}) has passed while this job is still ${job!.status}.`}
          >
            overdue
          </span>
        ) : null}
        {job ? (
          <span className="faint tnum">
            attempt {job.attempts}/{job.max_attempts}
          </span>
        ) : null}
        {canCancel ? (
          <button className="btn btn-sm btn-danger" onClick={() => void cancel()} disabled={cancelling}>
            {cancelling ? <span className="spinner" aria-hidden="true" /> : null}
            Cancel
          </button>
        ) : null}
        <span className="freshness freshness-none" style={{ marginLeft: "auto" }} title="This card polls the job every 1.5 seconds.">
          poll 1.5s
        </span>
      </header>
      <div className="mission-card-body">
        <p className="faint" style={{ margin: 0 }}>
          Background job <span className="mono">{jobId}</span> — executed by the
          mission worker process. If no worker is running, the job honestly
          stays queued; it is durable and visible under Missions → Async jobs.
        </p>
        {job?.failure ? (
          <div className="timeline-error" role="alert">
            {job.failure.code ? <span className="mono">{String(job.failure.code)}: </span> : null}
            {String(job.failure.message ?? "job failed")}
          </div>
        ) : null}
        {error ? (
          <div className="faint" role="status">
            Poll issue: {error.userMessage()} — retrying.
          </div>
        ) : null}
      </div>
    </article>
  );
}
