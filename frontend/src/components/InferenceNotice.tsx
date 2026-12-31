/**
 * InferenceNotice — the honest "AI unavailable" state, shown only when the
 * REAL model roster (GET /api/v1/ai/models) reports no eligible free model
 * (or the roster itself is unreachable). When a free model is healthy the
 * composer offers the real multi-agent flow instead and this notice stays
 * hidden. Paid models are never offered as a fallback.
 */
export function InferenceNotice({ compact = false }: { compact?: boolean }) {
  if (compact) {
    return (
      <span
        className="chip chip-faint"
        title="No eligible free model is healthy on the platform roster. Paid models are never used as a fallback; deterministic research missions still run."
      >
        AI replies: unavailable
      </span>
    );
  }
  return (
    <div className="banner banner-info inference-notice" role="note">
      <div className="banner-body">
        <strong>AI replies are unavailable right now.</strong>
        <div>
          The platform's model roster reports no eligible free model — or the
          roster cannot be reached. This app never fabricates assistant
          replies and never falls back to a paid model.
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
