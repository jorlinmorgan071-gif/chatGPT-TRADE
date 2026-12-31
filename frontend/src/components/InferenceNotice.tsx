/**
 * InferenceNotice — the honest "AI unavailable" state, shown only when the
 * REAL model roster (GET /api/v1/ai/models) reports no routable free model.
 * When a free model is reachable the composer offers the real multi-agent
 * flow instead and this notice stays hidden. Paid models are never offered
 * as a fallback.
 *
 * Three honest failure modes, distinguished explicitly (Mission 06 §2 +
 * Mission 07 §1, five-state governance @ Lin 99cf7e1):
 *   - roster unreachable (network/error)              → "availability is unknown"
 *   - free models configured, none reachable now      → "blocked" (provider down
 *     or circuit open — the platform's own live state, re-checked on roster load)
 *   - roster reachable, no free model configured      → "no eligible free model"
 */
export function InferenceNotice({
  compact = false,
  rosterUnreachable = false,
  freeModelsBlocked = 0,
}: {
  compact?: boolean;
  /** True when the roster request itself failed (availability UNKNOWN —
   *  never reported as a definite "no models"). */
  rosterUnreachable?: boolean;
  /** Count of free models that are configured but not routable right now
   *  (degraded / unavailable / unconfigured) — drives the distinct
   *  "blocked" message; 0 when the roster lists no free model at all. */
  freeModelsBlocked?: number;
}) {
  const state = rosterUnreachable ? "unknown" : freeModelsBlocked > 0 ? "blocked" : "unavailable";
  if (compact) {
    return (
      <span
        className="chip chip-faint"
        title={
          rosterUnreachable
            ? "The model roster is unreachable — AI availability is unknown. It will be re-checked when the roster loads."
            : freeModelsBlocked > 0
              ? `${freeModelsBlocked} free model${freeModelsBlocked === 1 ? "" : "s"} configured on the platform roster, none currently reachable (provider down or circuit open). Re-checked when the roster loads.`
              : "No eligible free model is configured on the platform roster. Paid models are never used as a fallback; deterministic research missions still run."
        }
      >
        AI replies: {state === "unknown" ? "availability unknown" : state}
      </span>
    );
  }
  return (
    <div className="banner banner-info inference-notice" role="note">
      <div className="banner-body">
        <strong>AI replies are {state === "unknown" ? "in an unknown state" : state} right now.</strong>
        <div>
          {state === "unknown"
            ? "The platform's model roster cannot be reached, so whether a free model is healthy cannot be determined — this is reported as unknown, not as a definite absence."
            : state === "blocked"
              ? `The platform's roster lists ${freeModelsBlocked} free model${freeModelsBlocked === 1 ? "" : "s"}, but none is currently reachable (provider down or circuit open). This is the platform's own live governance state, not a guess; it is re-checked when the roster loads.`
              : "The platform's model roster reports no eligible free model."}{" "}
          This app never fabricates assistant replies and never falls back to
          a paid model.
        </div>
        <div className="faint" style={{ marginTop: 4 }}>
          What still answers here: <strong>Math</strong> and{" "}
          <strong>Strategy</strong> — deterministic research missions executed
          by the platform's registered engines, with full evidence and
          provenance.
        </div>
      </div>
    </div>
  );
}
