/**
 * MissionResultCard — renders a real Mission record from the platform
 * (POST /missions → MissionOut) with every field drawn from the API:
 * status, answers, cross-check conflicts, memory hits and per-task
 * outcomes. Nothing here is synthesised; absent fields are not shown.
 */
import type { Mission } from "@/api/types";
import { StatusChip, formatTime } from "./ui";

export function MissionResultCard({ mission }: { mission: Mission }) {
  const answers = mission.summary?.answers ?? {};
  const answerKeys = Object.keys(answers);
  const conflicts = mission.summary?.cross_check_conflicts ?? [];
  const memory = mission.summary?.memory;
  const conflictCount = Array.isArray(conflicts) ? conflicts.length : 0;

  return (
    <article className="mission-card" aria-label="Research mission result">
      <header className="mission-card-head">
        <span className="mono faint">research_question</span>
        <StatusChip status={mission.status} />
        <span className="faint" style={{ marginLeft: "auto" }}>
          {formatTime(mission.finished_at ?? mission.created_at)}
        </span>
      </header>
      <div className="mission-card-body">
        {mission.summary?.question ? (
          <p style={{ fontWeight: 550 }}>{mission.summary.question}</p>
        ) : null}

        {answerKeys.length > 0 ? (
          <div>
            <div className="section-title">Computed by the platform (deterministic)</div>
            {answerKeys.map((expr) => (
              <div className="answer-row" key={expr}>
                <code className="answer-expr">{expr}</code>
                <span className="answer-val tnum">{String(answers[expr])}</span>
              </div>
            ))}
          </div>
        ) : null}

        {memory && memory.count > 0 ? (
          <div>
            <div className="section-title">Memory recalled ({memory.count})</div>
            <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>
              {memory.memories.slice(0, 5).map((m, i) => (
                <li key={i} style={{ marginBottom: 4 }}>
                  <strong>{m.title}</strong>{" "}
                  <span className="faint">— {m.content}</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {conflictCount > 0 ? (
          <div className="banner banner-warn" role="note">
            <div className="banner-body">
              <strong>{conflictCount} cross-check conflict{conflictCount > 1 ? "s" : ""}</strong>
              <pre
                className="mono"
                style={{ margin: "6px 0 0", whiteSpace: "pre-wrap", fontSize: "0.8rem" }}
              >
                {JSON.stringify(conflicts, null, 2)}
              </pre>
            </div>
          </div>
        ) : null}

        <details>
          <summary className="faint" style={{ cursor: "pointer" }}>
            {mission.tasks.length} task{mission.tasks.length === 1 ? "" : "s"} ·{" "}
            {mission.error_count} error{mission.error_count === 1 ? "" : "s"} · trace{" "}
            <code>{mission.trace_id}</code>
          </summary>
          <div style={{ overflowX: "auto", marginTop: "var(--space-3)" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Capability</th>
                  <th>Agent</th>
                  <th>Status</th>
                  <th>Duration</th>
                </tr>
              </thead>
              <tbody>
                {mission.tasks.map((t) => (
                  <tr key={t.task_key}>
                    <td className="mono">{t.task_key}</td>
                    <td>{t.capability}</td>
                    <td>{t.assigned_agent ?? "—"}</td>
                    <td>
                      <StatusChip status={t.status} />
                      {t.error?.message ? (
                        <div className="faint" style={{ maxWidth: "32ch" }}>
                          {t.error.message}
                        </div>
                      ) : null}
                    </td>
                    <td className="tnum">{t.duration_ms != null ? `${t.duration_ms} ms` : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      </div>
    </article>
  );
}
