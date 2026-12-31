/**
 * System — honest live status: readiness components from /health/ready,
 * agent registry statuses and tool registry statuses. `unconfigured` is
 * rendered as exactly that, never as "working".
 */
import { useCallback, useEffect, useState } from "react";
import { agents, health, tools } from "@/api/endpoints";
import type { AgentStatus, Readiness, ToolStatus } from "@/api/types";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Loading, StatusChip, relativeTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

const STATUS_HINTS: Record<string, string> = {
  operational: "Working — verified by the registry.",
  unconfigured: "Not connected — the server has no provider/credentials configured for this tool.",
  unavailable: "Configured but not currently able to serve requests.",
};

export function SystemView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [agentList, setAgentList] = useState<AgentStatus[] | null>(null);
  const [toolList, setToolList] = useState<ToolStatus[] | null>(null);
  const [asOf, setAsOf] = useState<number | null>(null);

  const active = stage === "active";

  const load = useCallback(async () => {
    try {
      const [r, a, t] = await Promise.all([
        health.readiness(),
        agents.list(),
        tools.list(),
      ]);
      setReadiness(r);
      setAgentList(a);
      setToolList(t);
      setAsOf(Date.now());
      clear();
    } catch (err) {
      capture(err);
    }
  }, [capture, clear]);

  useEffect(() => {
    if (!active) return;
    void load();
    const id = setInterval(() => void load(), 30_000);
    return () => clearInterval(id);
  }, [active, load]);

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>System</h1>
          <p>
            Readiness, agents and tools — polled from the platform every 30
            seconds. Statuses are the server's own, never assumed.
          </p>
        </div>
        {asOf ? (
          <span className="freshness freshness-live">updated {relativeTime(new Date(asOf).toISOString())}</span>
        ) : null}
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void load()} />
        </div>
      ) : null}

      <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Readiness">
        <h3>Readiness</h3>
        {readiness === null ? (
          <Loading>Checking readiness…</Loading>
        ) : (
          <>
            <div style={{ display: "flex", alignItems: "center", gap: "var(--space-3)", marginBottom: "var(--space-4)" }}>
              <StatusChip status={readiness.status} />
              <span className="faint">/health/ready · per-component status below</span>
            </div>
            <table className="table">
              <thead>
                <tr>
                  <th>Component</th>
                  <th>Status</th>
                  <th>Detail</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(readiness.components ?? {}).map(([name, comp]) => (
                  <tr key={name}>
                    <td className="mono">{name}</td>
                    <td><StatusChip status={String(comp.status)} /></td>
                    <td className="faint" style={{ overflowWrap: "anywhere" }}>
                      {Object.entries(comp)
                        .filter(([k]) => k !== "status")
                        .map(([k, v]) => `${k}: ${String(v)}`)
                        .join(" · ") || "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>

      <div className="grid-2">
        <section className="panel panel-pad" aria-label="Agents">
          <h3>Agents</h3>
          <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
            Registered agents with live execution counters.
          </p>
          {agentList === null ? (
            <Loading>Loading agents…</Loading>
          ) : agentList.length === 0 ? (
            <p className="faint">No agents registered.</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Agent</th>
                  <th>Status</th>
                  <th>Exec / fail</th>
                  <th>Last heartbeat</th>
                </tr>
              </thead>
              <tbody>
                {agentList.map((a) => (
                  <tr key={a.agent_id}>
                    <td>
                      <strong>{a.name}</strong>
                      <div className="faint">{a.description}</div>
                    </td>
                    <td><StatusChip status={a.status} /></td>
                    <td className="tnum">{a.execution_count} / {a.failure_count}</td>
                    <td>{a.last_heartbeat_at ? relativeTime(a.last_heartbeat_at) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section className="panel panel-pad" aria-label="Tools">
          <h3>Tools</h3>
          <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
            Tool registry with honest operational states.
          </p>
          {toolList === null ? (
            <Loading>Loading tools…</Loading>
          ) : toolList.length === 0 ? (
            <p className="faint">No tools registered.</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>Tool</th>
                  <th>Status</th>
                  <th>Permissions</th>
                </tr>
              </thead>
              <tbody>
                {toolList.map((t) => (
                  <tr key={t.name}>
                    <td>
                      <span className="mono">{t.name}</span>
                      <div className="faint">{STATUS_HINTS[t.status] ?? t.description}</div>
                    </td>
                    <td><StatusChip status={t.status} /></td>
                    <td className="faint">{t.required_permissions.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      </div>
    </div>
  );
}
