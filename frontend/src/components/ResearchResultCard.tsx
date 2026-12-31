/**
 * ResearchResultCard — renders a persisted strategy_research mission
 * (summary + tasks) with the evidence card, backtest summary, honest
 * failure/conflict surfacing and provenance. Used in the Research view and
 * inside conversation threads (persisted tool messages).
 */
import type { StrategyResearchMission } from "@/api/endpoints";
import { EvidenceCard } from "./EvidenceCard";
import { StatusChip, formatTime } from "./ui";

export function ResearchResultCard({ mission }: { mission: StrategyResearchMission }) {
  const s = mission.summary;
  const backtest = s?.backtest ?? null;
  const finalEq =
    backtest?.final_equity != null ? Number(backtest.final_equity) : null;
  const initialEq =
    backtest?.initial_equity != null ? Number(backtest.initial_equity) : null;
  const pnl =
    finalEq != null && initialEq != null && initialEq !== 0
      ? ((finalEq - initialEq) / initialEq) * 100
      : null;

  return (
    <article className="mission-card" aria-label="Strategy research result">
      <header className="mission-card-head">
        <span className="mono faint">strategy_research</span>
        {s ? <span className="mono">{s.kind}</span> : null}
        <StatusChip status={mission.status} />
        {s?.deterministic_consistency === false ? (
          <span className="chip chip-danger">inconsistent re-evaluation</span>
        ) : null}
        <span className="faint" style={{ marginLeft: "auto" }}>
          {formatTime(mission.finished_at ?? mission.created_at)}
        </span>
      </header>

      <div className="mission-card-body">
        {s?.signal ? (
          <EvidenceCard decision={s.signal} />
        ) : (
          <div className="banner banner-warn" role="note">
            <div className="banner-body">
              No signal was produced — see task results below. Nothing is
              substituted for a failed analysis.
            </div>
          </div>
        )}

        {backtest ? (
          <div>
            <div className="section-title">Backtest (same deterministic engine)</div>
            <div className="stat-row" style={{ marginBottom: "var(--space-3)" }}>
              <div className="stat">
                <div className="stat-value tnum">{backtest.trade_count ?? "—"}</div>
                <div className="stat-label">trades</div>
              </div>
              <div className="stat">
                <div className="stat-value tnum">{backtest.rejected_orders}</div>
                <div className="stat-label">rejected orders</div>
              </div>
              <div className="stat">
                <div className="stat-value tnum">{finalEq != null ? finalEq.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}</div>
                <div className="stat-label">final equity</div>
              </div>
              {pnl != null ? (
                <div className="stat">
                  <div
                    className="stat-value tnum"
                    style={{ color: pnl >= 0 ? "var(--ok)" : "var(--danger)" }}
                  >
                    {pnl >= 0 ? "+" : ""}
                    {pnl.toFixed(2)}%
                  </div>
                  <div className="stat-label">return</div>
                </div>
              ) : null}
              {backtest.benchmark_buy_hold_pct != null ? (
                <div className="stat">
                  <div className="stat-value tnum">
                    {backtest.benchmark_buy_hold_pct.toFixed(2)}%
                  </div>
                  <div className="stat-label">buy &amp; hold</div>
                </div>
              ) : null}
            </div>
            {backtest.metrics && Object.keys(backtest.metrics).length > 0 ? (
              <details>
                <summary className="faint" style={{ cursor: "pointer" }}>
                  All metrics
                </summary>
                <table className="table">
                  <tbody>
                    {Object.entries(backtest.metrics).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td className="tnum">{String(v)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            ) : null}
          </div>
        ) : null}

        {s?.limitations && s.limitations.length > 0 ? (
          <div>
            <div className="section-title">Limitations (from the platform)</div>
            <ul className="evidence-notes">
              {s.limitations.map((l, i) => (
                <li key={i} className="faint">{l}</li>
              ))}
            </ul>
          </div>
        ) : null}

        {s?.task_failures && s.task_failures.length > 0 ? (
          <div className="banner banner-danger" role="alert">
            <div className="banner-body">
              <strong>{s.task_failures.length} task failure(s)</strong>
              <ul style={{ margin: "6px 0 0", paddingLeft: "1.1rem" }}>
                {s.task_failures.map((f, i) => (
                  <li key={i}>
                    <span className="mono">{f.task}</span>: {f.code ?? "error"}
                    {f.detail ? ` — ${f.detail}` : ""}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        ) : null}

        <details>
          <summary className="faint" style={{ cursor: "pointer" }}>
            {mission.tasks.length} task{mission.tasks.length === 1 ? "" : "s"} · trace{" "}
            <code>{mission.trace_id}</code>
          </summary>
          <div style={{ overflowX: "auto", marginTop: "var(--space-3)" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Capability</th>
                  <th>Status</th>
                  <th>Duration</th>
                </tr>
              </thead>
              <tbody>
                {mission.tasks.map((t) => (
                  <tr key={t.task_key}>
                    <td className="mono">{t.task_key}</td>
                    <td>{t.capability}</td>
                    <td>
                      <StatusChip status={t.status} />
                      {t.error?.message ? (
                        <div className="faint">{t.error.message}</div>
                      ) : null}
                    </td>
                    <td className="tnum">
                      {t.duration_ms != null ? `${t.duration_ms} ms` : "—"}
                    </td>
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
