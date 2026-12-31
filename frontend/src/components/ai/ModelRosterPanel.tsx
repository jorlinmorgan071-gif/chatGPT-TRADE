/**
 * ModelRosterPanel + TurnRecordsPanel — verified model roster from
 * GET /api/v1/ai/models and recent turn provenance from GET /api/v1/ai/turns.
 *
 * Honesty: only what the platform reports. Paid models are never offered as
 * fallback (the backend's free_tier gate is mirrored here); when every
 * eligible free model is down, the panel says AI is unavailable.
 */
import { useEffect, useState } from "react";
import { ai, type AITurnRecord } from "@/api/ai";
import { StatusChip } from "@/components/ui";
import { useAIStatus } from "./AIStatus";

export function ModelRosterPanel() {
  const { models, error, usable } = useAIStatus();

  return (
    <div className="agents-panel" aria-label="AI model roster">
      <div className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        AI models
        <span className="freshness freshness-none" title="Loaded once from the roster endpoint.">
          free tier only
        </span>
      </div>
      {error ? <p className="faint">Roster unavailable: {error}</p> : null}
      {models === null && !error ? <p className="faint">Loading roster…</p> : null}
      {models !== null && models.length === 0 ? (
        <p className="faint">No models are configured on the server.</p>
      ) : null}
      {models !== null && models.length > 0 ? (
        <>
          <ul className="agent-list">
            {models.map((m) => (
              <li key={`${m.provider}/${m.model_id}`} className="agent-row">
                <span className="agent-name mono">{m.model_id}</span>
                <StatusChip status={m.provider_status} />
                <span className="faint">{m.provider}</span>
                {m.capabilities.map((c) => (
                  <span key={c} className="tag">{c}</span>
                ))}
                {m.free_tier ? null : (
                  <span className="chip chip-faint" title="Never used: paid models are excluded by the platform's routing gate.">
                    paid — excluded
                  </span>
                )}
              </li>
            ))}
          </ul>
          {usable.length === 0 ? (
            <p className="faint" style={{ marginTop: "var(--space-2)" }}>
              AI replies are unavailable right now: no eligible free model is
              healthy. Paid models are never used as a fallback.
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  );
}

export function TurnRecordsPanel() {
  const [records, setRecords] = useState<AITurnRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    ai
      .turns(undefined, 10)
      .then((page) => {
        if (!cancelled) setRecords(Array.isArray(page.items) ? page.items : []);
      })
      .catch((err) => {
        if (!cancelled)
          setError(err instanceof Error ? err.message : "turn records unavailable");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="agents-panel" aria-label="Recent AI turns">
      <div className="section-title">Recent AI turns</div>
      {error ? <p className="faint">Turn records unavailable: {error}</p> : null}
      {records === null && !error ? <p className="faint">Loading turn records…</p> : null}
      {records !== null && records.length === 0 ? (
        <p className="faint">No AI turns recorded yet.</p>
      ) : null}
      {records !== null && records.length > 0 ? (
        <ul className="agent-list">
          {records.map((r) => (
            <li key={r.id} className="agent-row" title={`trace ${r.trace_id}${r.error_code ? ` · ${r.error_code}` : ""}`}>
              <span className="agent-name mono">{r.model_id}</span>
              <StatusChip status={r.status} />
              {r.latency_ms != null ? (
                <span className="faint">{Math.round(r.latency_ms)} ms</span>
              ) : null}
              {r.prompt_tokens != null && r.completion_tokens != null ? (
                <span className="faint">
                  {r.prompt_tokens}+{r.completion_tokens} tok
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
