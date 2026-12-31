/**
 * InferenceNotice — the honest state of conversational AI on this platform.
 *
 * The platform exposes no LLM inference API: no chat/completion endpoint,
 * no model configuration, no streaming transport. This notice states that
 * plainly instead of fabricating assistant replies, and points to the real
 * deterministic capabilities that DO answer in this conversation (math
 * research, strategy research — both executed by registered engines).
 *
 * When Lin ships an inference contract, this component is the seam: swap
 * the notice for the real reply flow behind the same composer.
 */
export function InferenceNotice({ compact = false }: { compact?: boolean }) {
  if (compact) {
    return (
      <span
        className="chip chip-faint"
        title="The platform exposes no LLM inference API. Deterministic research missions still run."
      >
        AI replies: not configured
      </span>
    );
  }
  return (
    <div className="banner banner-info inference-notice" role="note">
      <div className="banner-body">
        <strong>Conversational AI replies are not available on this platform.</strong>
        <div>
          No LLM inference is configured — there is no chat endpoint, no model
          (free or paid) and no streaming transport in the platform API. This
          app never fabricates assistant replies and never silently routes
          your text to any external model.
        </div>
        <div className="faint" style={{ marginTop: 4 }}>
          What does answer here: <strong>Note</strong> (persists to your
          history), <strong>Math</strong> and <strong>Strategy</strong> —
          deterministic research missions executed by the platform's
          registered engines, with full evidence and provenance.
        </div>
      </div>
    </div>
  );
}
