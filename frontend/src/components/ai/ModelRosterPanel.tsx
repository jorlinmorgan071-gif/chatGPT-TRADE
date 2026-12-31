/**
 * ModelRosterPanel + TurnRecordsPanel — verified model roster from
 * GET /api/v1/ai/models and recent turn provenance from GET /ai/turns.
 *
 * Honesty: only what the platform reports. Paid models are never offered as
 * fallback (the backend's free_tier gate is mirrored here); the five-state
 * governance view (Lin 99cf7e1) renders each model's LIVE routability —
 * reachable / degraded (circuit open) / unavailable / unconfigured — plus
 * free-tier verification evidence, exactly as the platform records it.
 */
import { useEffect, useState } from "react";
import { ai, modelRoutingState, type AITurnRecord } from "@/api/ai";
import { StatusChip } from "@/components/ui";
import { useAIStatus } from "./AIStatus";

/** Governance chip title — what each state actually means (platform terms). */
const GOVERNANCE_TITLES: Record<string, string> = {
  reachable:
    "Provider operational AND circuit closed — the backend router will route to this model.",
  degraded:
    "Provider operational but the circuit breaker is OPEN — the backend router skips it until the cooldown passes.",
  unavailable: "The provider is down — the backend router skips it.",
  unconfigured: "The provider is not configured on this platform build.",
};

export function ModelRosterPanel() {
  const { models, error, usable, blockedFree } = useAIStatus();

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
            {models.map((m) => {
              const state = modelRoutingState(m);
              return (
                <li
                  key={`${m.provider}/${m.model_id}`}
                  className="agent-row"
                  title={GOVERNANCE_TITLES[state] ?? undefined}
                >
                  <span className="agent-name mono">{m.model_id}</span>
                  <StatusChip status={state} />
                  {m.circuit_state === "open" ? (
                    <span className="chip chip-warn" title={GOVERNANCE_TITLES.degraded}>
                      circuit open
                    </span>
                  ) : null}
                  {m.free_tier ? (
                    // Stale is the more precise truth and is checked FIRST:
                    // the platform (Lin 5c5b768) reports verified_free=false
                    // for stale evidence too — a stale verification must not
                    // render as "never verified".
                    m.stale ? (
                      <span
                        className="chip chip-warn"
                        title="The platform's free-tier verification evidence is older than its staleness window — it does not count as verified-free."
                      >
                        free · stale evidence
                      </span>
                    ) : m.verified_free === false ? (
                      <span
                        className="chip chip-faint"
                        title="In the free tier but the platform has no recorded verification evidence for it yet."
                      >
                        free · unverified
                      </span>
                    ) : null
                  ) : (
                    <span
                      className="chip chip-faint"
                      title="Never used: paid models are excluded by the platform's routing gate."
                    >
                      paid — excluded
                    </span>
                  )}
                  <span className="faint">{m.provider}</span>
                  {m.capabilities.map((c) => (
                    <span key={c} className="tag">{c}</span>
                  ))}
                </li>
              );
            })}
          </ul>
          {usable.length === 0 ? (
            <p className="faint" style={{ marginTop: "var(--space-2)" }}>
              {blockedFree.length > 0
                ? `AI replies are blocked right now: ${blockedFree.length} free model${blockedFree.length === 1 ? "" : "s"} configured, none currently reachable (provider down or circuit open). This is the platform's own live state.`
                : "AI replies are unavailable right now: no eligible free model is configured."}{" "}
              Paid models are never used as a fallback.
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
