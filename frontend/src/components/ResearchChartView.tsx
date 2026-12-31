/**
 * ResearchChartView — renders Zhimski's canonical `research.chart`
 * response (chart-research-v1, branch agent/zhimski-intelligence @
 * 25eca0b). The four provenance classes are displayed STRICTLY separate,
 * exactly as the workflow returns them:
 *
 *   1. OCR text — verbatim ground truth from the file-intelligence layer;
 *   2. vision observations — model output, labelled with the model id and
 *      its own uncertainty note; hypotheses, never data;
 *   3. caller-confirmed estimates — user values, still estimates;
 *   4. deterministic values — computed ONLY from persisted market
 *      observations (the TA stage), never from the screenshot.
 *
 * Stages, evidence classes (observed / market-data facts / calculations /
 * interpretations / hypotheses / missing inputs / disagreements), the
 * deterministic TA result (or its honest not-ran reason), the agent
 * workflow contract and the platform's guarantees all render from the
 * response — nothing is invented, deduplicated or averaged.
 */
import type { ResearchChartResponse } from "@/api/research";

function EvidenceList({
  label,
  items,
  tone,
}: {
  label: string;
  items: string[];
  tone: "fact" | "calc" | "interp" | "hyp" | "missing" | "disagree";
}) {
  if (items.length === 0) return null;
  const cls =
    tone === "disagree"
      ? "banner-warn"
      : tone === "missing"
        ? "banner-info"
        : "";
  return (
    <div className={cls ? `banner ${cls}` : ""} role="note" style={{ marginBottom: "var(--space-2)" }}>
      <div className="banner-body">
        <strong>
          {label} ({items.length})
        </strong>
        <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
          {items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export function ResearchChartView({ result }: { result: ResearchChartResponse }) {
  const ta = result.deterministic_ta;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
      {/* ---------------- workflow + stages ----------------------------- */}
      <div className="analysis-layer">
        <div className="section-title" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          Chart research · canonical workflow
          <span className="chip chip-faint">{result.workflow.workflow_id}</span>
          <span className="chip chip-faint" title="The platform's own hard rule for this workflow.">
            {result.workflow.hard_rule}
          </span>
        </div>
        <details style={{ marginTop: "var(--space-2)" }}>
          <summary className="faint" style={{ cursor: "pointer" }}>
            Pipeline stages ({result.stages.length}) · agent workflow contract
          </summary>
          <ul className="faint" style={{ margin: "var(--space-2) 0 0", paddingLeft: "1.1rem" }}>
            {result.stages.map((stage) => (
              <li key={stage.stage}>
                <strong>{stage.stage}</strong> — {stage.tool} ({stage.status})
              </li>
            ))}
          </ul>
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            Division of responsibility:{" "}
            {result.workflow.roles.map((r) => `${r.role} (${r.responsibility})`).join(" · ")}
          </p>
        </details>
        <div className="faint" style={{ marginTop: "var(--space-2)" }}>
          Source file <strong>{result.file.file_name ?? result.file.file_id}</strong> ·{" "}
          {result.file.format ?? "?"} ·{" "}
          {result.file.dimensions[0] != null && result.file.dimensions[1] != null
            ? `${result.file.dimensions[0]}×${result.file.dimensions[1]} px`
            : "dimensions unknown"}{" "}
          — {result.file.note}
        </div>
      </div>

      {/* ---------------- layer 1: OCR (ground truth) -------------------- */}
      <div className="analysis-layer">
        <div className="section-title">OCR text · verbatim ground truth</div>
        <div className="faint">{result.ocr.classification}</div>
        {result.ocr.text ? (
          <details style={{ marginTop: "var(--space-2)" }} open>
            <summary className="faint" style={{ cursor: "pointer" }}>
              Verbatim OCR ({result.ocr.text.length} chars)
            </summary>
            <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 220, overflow: "auto" }}>
              {result.ocr.text}
            </pre>
          </details>
        ) : (
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            No readable text — a screenshot without legible labels cannot
            produce confirmed values.
          </p>
        )}
        {result.ocr.ocr_available === false ? (
          <p className="faint">OCR engine NOT configured on the server — no text was read.</p>
        ) : null}
      </div>

      {/* ---------------- layer 2: vision (model observation) ------------ */}
      <div className="analysis-layer">
        <div className="section-title">Vision observations · model output (hypothesis, never data)</div>
        {result.vision_observations.text ? (
          <>
            <div className="faint">
              Model <code className="mono">{result.vision_observations.model ?? "unknown"}</code> —{" "}
              {result.vision_observations.classification}
            </div>
            {result.vision_observations.routing_disclosure ? (
              <p className="faint" style={{ marginBottom: "var(--space-2)" }}>
                Provider routing disclosure (verbatim):{" "}
                {result.vision_observations.routing_disclosure}
              </p>
            ) : null}
            <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 260, overflow: "auto", whiteSpace: "pre-wrap" }}>
              {result.vision_observations.text}
            </pre>
            {result.vision_observations.uncertainty_note ? (
              <p className="faint">{result.vision_observations.uncertainty_note}</p>
            ) : null}
          </>
        ) : (
          <p className="faint">
            No vision observation was produced (no healthy free vision model at
            analysis time, or the caller did not consent to vision routing).
            Conclusions rely on the OCR ground truth above.
          </p>
        )}
      </div>

      {/* ---------------- layer 3: candidates & ambiguity ---------------- */}
      <div className="analysis-layer">
        <div className="section-title">Chart observation · candidates &amp; ambiguity</div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <span className="chip chip-faint" title="Candidates from OCR text — unconfirmed.">
            instrument:{" "}
            {result.instrument_candidates.length > 0
              ? result.instrument_candidates.join(", ")
              : "none detected"}
          </span>
          <span className="chip chip-faint" title="Candidates from OCR text — unconfirmed.">
            timeframe:{" "}
            {result.timeframe_candidates.length > 0
              ? result.timeframe_candidates.join(", ")
              : "none detected"}
          </span>
          {result.chart_type ? (
            <span className="chip chip-faint">chart type: {result.chart_type}</span>
          ) : null}
          {result.indicators_visible.map((i) => (
            <span key={i} className="tag">indicator: {i}</span>
          ))}
        </div>
        {result.price_axis.labels_detected > 0 ? (
          <div className="faint" style={{ marginTop: "var(--space-2)" }}>
            Price-axis labels: {result.price_axis.sample.join(", ")} — {result.price_axis.note}
          </div>
        ) : (
          <div className="faint" style={{ marginTop: "var(--space-2)" }}>
            No price-axis labels readable — the scale is unknown; pixel-to-price
            mapping is never guessed.
          </div>
        )}
        {result.unreadable_fields.length > 0 ? (
          <div style={{ marginTop: "var(--space-2)" }}>
            <strong className="faint">Unreadable / missing:</strong>
            <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {result.unreadable_fields.map((u) => (
                <li key={u}>{u}</li>
              ))}
            </ul>
          </div>
        ) : null}
        <div className="banner banner-info" role="note" style={{ marginTop: "var(--space-2)" }}>
          <div className="banner-body">
            <strong>Uncertainty ({result.uncertainty.level})</strong>
            <div>{result.uncertainty.statement}</div>
          </div>
        </div>
      </div>

      {/* ---------------- layer 4: deterministic TA (persisted data) ----- */}
      <div className="analysis-layer">
        <div className="section-title">Deterministic TA · persisted market observations only</div>
        {ta ? (
          ta.ran ? (
            <div>
              <div className="faint">
                Computed from {String(ta.provenance?.candles ?? "?")} persisted closed candles
                {Array.isArray(ta.provenance?.providers)
                  ? ` (providers: ${(ta.provenance.providers as string[]).join(", ")})`
                  : ""}
                {ta.provenance?.first_opened_at && ta.provenance?.last_opened_at
                  ? ` · ${String(ta.provenance.first_opened_at)} → ${String(ta.provenance.last_opened_at)}`
                  : ""}
                {typeof ta.last_close === "number" ? ` · last close ${ta.last_close}` : ""}
                {ta.atr_14 != null ? ` · ATR(14) ${ta.atr_14}` : ""}
              </div>
              {ta.structure ? (
                <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 180, overflow: "auto" }}>
                  {JSON.stringify(ta.structure, null, 2)}
                </pre>
              ) : null}
              <p className="faint" style={{ margin: 0 }}>
                {ta.note ?? "structure and indicators computed ONLY from persisted candles; the screenshot contributed nothing here"}
              </p>
            </div>
          ) : (
            <p className="faint" style={{ margin: 0 }}>
              Not run: {ta.reason ?? "no reason recorded"}. No deterministic TA is
              fabricated from the screenshot.
            </p>
          )
        ) : (
          <p className="faint" style={{ margin: 0 }}>
            The TA stage was not requested. Confirm the instrument/timeframe below
            to run it over persisted observations.
          </p>
        )}
      </div>

      {/* ---------------- evidence classes ------------------------------- */}
      <div className="analysis-layer">
        <div className="section-title">Evidence · four provenance classes, kept separate</div>
        <EvidenceList label="Observed facts" items={result.evidence.observed_facts} tone="fact" />
        <EvidenceList label="Market-data facts (persisted)" items={result.evidence.market_data_facts} tone="fact" />
        <EvidenceList label="Calculations" items={result.evidence.calculations} tone="calc" />
        <EvidenceList label="Interpretations" items={result.evidence.interpretations} tone="interp" />
        <EvidenceList label="Hypotheses" items={result.evidence.hypotheses} tone="hyp" />
        <EvidenceList label="Missing inputs" items={result.evidence.missing_inputs} tone="missing" />
        <EvidenceList label="Disagreements" items={result.evidence.disagreements} tone="disagree" />
        {result.evidence.observed_facts.length === 0 &&
        result.evidence.market_data_facts.length === 0 &&
        result.evidence.calculations.length === 0 ? (
          <p className="faint" style={{ margin: 0 }}>
            No evidence was recorded for this analysis.
          </p>
        ) : null}
      </div>

      {/* ---------------- guarantees -------------------------------------- */}
      <p className="faint" style={{ margin: 0 }}>
        Platform guarantees: {result.guarantees.join(" · ")}
      </p>
    </div>
  );
}
