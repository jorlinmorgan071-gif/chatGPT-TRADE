/**
 * InferenceNotice — the honest "AI unavailable" state, shown only when the
 * REAL model roster (GET /api/v1/ai/models) reports no eligible free model.
 * When a free model is healthy the composer offers the real multi-agent
 * flow instead and this notice stays hidden. Paid models are never offered
 * as a fallback.
 *
 * Unavailable ≠ empty (Mission 06 §2): the two honest failure modes are
 * distinguished explicitly —
 *   - roster reachable, no healthy free model  → "no eligible free model"
 *   - roster unreachable (network/error)       → "availability is unknown"
 */
export function InferenceNotice({
  compact = false,
  rosterUnreachable = false,
}: {
  compact?: boolean;
  /** True when the roster request itself failed (availability UNKNOWN —
   *  never reported as a definite "no models"). */
  rosterUnreachable?: boolean;
}) {
  if (compact) {
    return (
      <span
        className="chip chip-faint"
        title={
          rosterUnreachable
            ? "The model roster is unreachable — AI availability is unknown. It will be re-checked when the roster loads."
            : "No eligible free model is healthy on the platform roster. Paid models are never used as a fallback; deterministic research missions still run."
        }
      >
        AI replies: {rosterUnreachable ? "availability unknown" : "unavailable"}
      </span>
    );
  }
  return (
    <div className="banner banner-info inference-notice" role="note">
      <div className="banner-body">
        <strong>
          AI replies are {rosterUnreachable ? "in an unknown state" : "unavailable"} right now.
        </strong>
        <div>
          {rosterUnreachable
            ? "The platform's model roster cannot be reached, so whether a free model is healthy cannot be determined — this is reported as unknown, not as a definite absence."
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
