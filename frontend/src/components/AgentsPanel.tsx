/**
 * AgentsPanel — the platform's REGISTERED agents with live statuses and
 * execution counters (GET /api/v1/agents, polled — labelled as polling).
 * This is who can actually act on requests; it is never a list of
 * fabricated AI personas.
 */
import { useEffect, useState } from "react";
import { agents } from "@/api/endpoints";
import type { AgentStatus } from "@/api/types";
import { useDocumentVisible } from "@/state/useDocumentVisible";
import { StatusChip, relativeTime } from "./ui";

const POLL_MS = 30_000;

export function AgentsPanel({ onStale }: { onStale?: () => void }) {
  const [list, setList] = useState<AgentStatus[] | null>(null);
  const [stale, setStale] = useState(false);
  // Battery-aware: suspend polling while the tab is hidden.
  const visible = useDocumentVisible();

  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    async function refresh() {
      try {
        const result = await agents.list();
        if (!cancelled) {
          if (Array.isArray(result)) {
            setList(result);
            setStale(false);
          } else {
            // Malformed/absent registry response — honest stale state.
            setStale(true);
          }
        }
      } catch {
        if (!cancelled) setStale(true);
      }
    }
    void refresh();
    const id = setInterval(refresh, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [visible]);

  useEffect(() => {
    if (stale) onStale?.();
  }, [stale, onStale]);

  return (
    <div className="agents-panel" aria-label="Registered agents">
      <div className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        Agents
        <span className="freshness freshness-none" title="Polled every 30 seconds — not a stream.">
          poll 30s
        </span>
      </div>
      {stale ? (
        <p className="faint">Status unavailable — showing the last known state.</p>
      ) : null}
      {list === null ? (
        <p className="faint">Loading agent registry…</p>
      ) : list.length === 0 ? (
        <p className="faint">No agents registered.</p>
      ) : (
        <ul className="agent-list">
          {list.map((a) => (
            <li key={a.agent_id} className="agent-row">
              <span className="agent-name">{a.name}</span>
              <StatusChip status={a.status} />
              <span className="faint tnum" title="executions / failures">
                {a.execution_count}/{a.failure_count}
              </span>
              <span className="faint">
                {a.last_heartbeat_at ? relativeTime(a.last_heartbeat_at) : "—"}
              </span>
            </li>
          ))}
        </ul>
      )}
      <p className="faint" style={{ marginTop: "var(--space-2)" }}>
        These are the platform's registered engines (deterministic tools) —
        not conversational AI personas.
      </p>
    </div>
  );
}
