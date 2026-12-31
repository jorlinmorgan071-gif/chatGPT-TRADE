/**
 * AgentTimeline — visual activity timeline for a real mission's tasks.
 *
 * Every field is drawn from the platform's mission/task records
 * (assigned_agent, capability, status, attempts, duration_ms, error).
 * Nothing is invented: absent agents show as "unassigned", and task
 * failures render their actual server error message.
 */

interface TimelineTask {
  task_key: string;
  capability: string;
  status: string;
  assigned_agent: string | null;
  attempts: number;
  output: Record<string, unknown> | null;
  error: { message?: string; code?: string; [k: string]: unknown } | null;
  duration_ms: number | null;
}

function statusDot(status: string): string {
  const s = status.toLowerCase();
  if (s === "succeeded") return "var(--ok)";
  if (s === "failed" || s === "error") return "var(--danger)";
  if (s === "running" || s === "retrying") return "var(--warn)";
  return "var(--ink-faint)";
}

/** The tool a task drove, when the task input references one. */
function taskTool(output: Record<string, unknown> | null): string | null {
  return typeof output?.["tool"] === "string" ? (output["tool"] as string) : null;
}

export function AgentTimeline({
  tasks,
  compact = false,
}: {
  tasks: TimelineTask[];
  compact?: boolean;
}) {
  if (tasks.length === 0) return null;
  return (
    <ol className="agent-timeline" aria-label="Agent activity timeline">
      {tasks.map((t, i) => {
        const isLast = i === tasks.length - 1;
        const tool = taskTool(t.output);
        return (
          <li
            key={t.task_key}
            className={`timeline-item timeline-${t.status.toLowerCase()}`}
          >
            <span className="timeline-rail" aria-hidden="true">
              <span className="timeline-dot" style={{ background: statusDot(t.status) }} />
              {isLast ? null : <span className="timeline-line" />}
            </span>
            <div className="timeline-body">
              <div className="timeline-head">
                <span className="mono timeline-key">{t.task_key}</span>
                <span className="timeline-agent">
                  {t.assigned_agent ?? "unassigned"}
                </span>
                {tool ? <span className="mono faint timeline-tool">{tool}</span> : null}
                {t.attempts > 1 ? (
                  <span className="chip chip-warn" title="retry attempts">
                    ×{t.attempts}
                  </span>
                ) : null}
                <span
                  className={`timeline-status status-${t.status.toLowerCase()}`}
                >
                  {t.status}
                </span>
                {t.duration_ms != null ? (
                  <span className="faint tnum timeline-duration">{t.duration_ms} ms</span>
                ) : null}
              </div>
              {!compact && t.error?.message ? (
                <div className="timeline-error" role="note">
                  {t.error.code ? <span className="mono">{t.error.code}: </span> : null}
                  {t.error.message}
                </div>
              ) : null}
            </div>
          </li>
        );
      })}
    </ol>
  );
}
