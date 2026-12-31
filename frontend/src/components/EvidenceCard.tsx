/**
 * EvidenceCard — renders a real Zhimski Decision (strategy.evaluate output
 * or the signal inside a strategy_research mission summary).
 *
 * Honesty rules baked into the rendering:
 * - The no-calibrated-probability note is displayed verbatim; no confidence
 *   percentage is ever invented or implied.
 * - Evidence is separated by epistemic class: observed facts, calculations,
 *   interpretations, hypotheses, missing inputs, conflicting evidence.
 * - Provenance (symbol/timeframe/evaluated_at/source/catalog version) is
 *   shown when present; absent fields are not rendered.
 */
import type { StrategyDecision } from "@/api/types";
import { StatusChip } from "./ui";

const ACTION_STYLES: Record<string, { bg: string; label: string }> = {
  BUY: { bg: "var(--ok-soft)", label: "var(--ok)" },
  SELL: { bg: "var(--danger-soft)", label: "var(--danger)" },
  WAIT: { bg: "var(--warn-soft)", label: "var(--warn)" },
};

function ActionBadge({ action }: { action: string }) {
  const style = ACTION_STYLES[action] ?? ACTION_STYLES.WAIT;
  return (
    <span
      className="action-badge"
      style={{ background: style.bg, color: style.label }}
      aria-label={`Strategy action ${action}`}
    >
      {action}
    </span>
  );
}

function EvidenceSection({
  title,
  items,
  tone,
}: {
  title: string;
  items: string[];
  tone: "fact" | "calc" | "interp" | "hypo" | "missing" | "conflict";
}) {
  if (!items || items.length === 0) return null;
  return (
    <div className={`evidence-section evidence-${tone}`}>
      <div className="section-title">{title}</div>
      <ul>
        {items.map((item, i) => (
          <li key={i}>{item}</li>
        ))}
      </ul>
    </div>
  );
}

export function EvidenceCard({
  decision,
  provenance,
  compact = false,
}: {
  decision: StrategyDecision;
  provenance?: {
    symbol?: string | null;
    timeframe?: string | null;
    evaluated_at?: string | null;
    source?: string | null;
    catalog_version?: string | null;
  };
  compact?: boolean;
}) {
  const e = decision.evidence;
  return (
    <article className="evidence-card" aria-label="Strategy evaluation evidence">
      <header className="evidence-head">
        <ActionBadge action={decision.action} />
        <div className="evidence-id">
          <strong>{decision.strategy_kind}</strong>
          <span className="faint"> v{decision.strategy_version}</span>
          {decision.deterministic ? (
            <span className="chip chip-faint" style={{ marginLeft: 8 }}>deterministic</span>
          ) : null}
        </div>
        <span className="faint" style={{ marginLeft: "auto" }}>
          {decision.window.closed_candles} closed candles
        </span>
      </header>

      {decision.regime_assessment ? (
        <p className="evidence-regime">
          <span className="faint">Regime:</span> {decision.regime_assessment}
        </p>
      ) : null}

      {decision.action !== "WAIT" &&
      (decision.entry != null || decision.stop != null || decision.target != null) ? (
        <div className="level-row tnum">
          {decision.entry != null ? (
            <div>
              <span className="faint">entry</span> {decision.entry}
            </div>
          ) : null}
          {decision.stop != null ? (
            <div>
              <span className="faint">stop</span> {decision.stop}
            </div>
          ) : null}
          {decision.target != null ? (
            <div>
              <span className="faint">target</span> {decision.target}
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="evidence-strength">
        <span className="faint">Evidence strength:</span>{" "}
        <StatusChip
          status={
            e.evidence_strength === "strong"
              ? "strong"
              : e.evidence_strength === "moderate"
                ? "moderate"
                : "weak"
          }
        />
        {e.evidence_strength_reason ? (
          <span className="faint"> — {e.evidence_strength_reason}</span>
        ) : null}
      </div>

      {/* No calibrated probability exists — state that verbatim. */}
      <div className="no-probability" role="note">
        {e.probability_note}
      </div>

      {!compact ? (
        <div className="evidence-grid">
          <EvidenceSection title="Observed facts" items={e.observed_facts} tone="fact" />
          <EvidenceSection title="Calculations" items={e.calculations} tone="calc" />
          <EvidenceSection title="Interpretations" items={e.interpretations} tone="interp" />
          <EvidenceSection title="Hypotheses" items={e.hypotheses} tone="hypo" />
          <EvidenceSection title="Missing inputs" items={e.missing_inputs} tone="missing" />
          <EvidenceSection
            title="Conflicting evidence"
            items={e.conflicting_evidence}
            tone="conflict"
          />
        </div>
      ) : null}

      {decision.invalidation ? (
        <p className="evidence-invalidation">
          <span className="faint">Invalidation:</span> {decision.invalidation}
        </p>
      ) : null}

      {decision.notes && decision.notes.length > 0 ? (
        <ul className="evidence-notes">
          {decision.notes.map((n, i) => (
            <li key={i} className="faint">{n}</li>
          ))}
        </ul>
      ) : null}

      {provenance ? (
        <footer className="evidence-provenance faint">
          {[
            provenance.symbol,
            provenance.timeframe,
            provenance.evaluated_at ? `evaluated ${provenance.evaluated_at}` : null,
            provenance.source,
            provenance.catalog_version ? `catalog v${provenance.catalog_version}` : null,
          ]
            .filter(Boolean)
            .join(" · ")}
        </footer>
      ) : null}
    </article>
  );
}
