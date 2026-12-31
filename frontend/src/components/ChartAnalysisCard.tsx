/**
 * ChartAnalysisCard — renders a SAVED chart-screenshot analysis (a tool
 * message with metadata.kind === "chart_analysis", persisted by the
 * ChartIntakePanel). Every field comes from the stored record; the
 * persistence boundary (file binary expires server-side) is stated on the
 * card itself so a future reader is never misled about what still exists.
 */
import type { ChartAnalysisRecord } from "./ChartIntake";
import type { Message } from "@/api/types";

export function parseChartAnalysisMessage(m: Message): ChartAnalysisRecord | null {
  if (m.role !== "tool" || m.metadata?.kind !== "chart_analysis") return null;
  try {
    const record = JSON.parse(m.content) as ChartAnalysisRecord;
    return record?.kind === "chart_analysis" ? record : null;
  } catch {
    return null;
  }
}

export function ChartAnalysisCard({ record }: { record: ChartAnalysisRecord }) {
  const o = record.observation;
  const match = record.market_data_match;

  return (
    <article className="mission-card" aria-label="Saved chart screenshot analysis">
      <header className="mission-card-head">
        <span className="mono faint">chart screenshot analysis</span>
        <span className="faint">{new Date(record.saved_at).toLocaleString()}</span>
      </header>

      <div className="mission-card-body" style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
        <div className="faint">
          Source file <strong>{record.file.name}</strong> · <code className="mono">{record.file.file_id}</code> ·
          sha256 <code className="mono">{record.file.sha256.slice(0, 16)}…</code> ·{" "}
          {record.image.width}×{record.image.height} {record.image.format.toUpperCase()} ·
          OCR {record.image.ocr_chars} chars
          {record.image.ocr_truncated ? " (excerpt stored)" : ""}
        </div>

        {o ? (
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <span className="chip chip-faint" title="OCR candidates at analysis time — unconfirmed.">
              instrument candidates: {o.instrument_candidates.length > 0 ? o.instrument_candidates.join(", ") : "none"}
            </span>
            <span className="chip chip-faint" title="OCR candidates at analysis time — unconfirmed.">
              timeframe candidates: {o.timeframe_candidates.length > 0 ? o.timeframe_candidates.join(", ") : "none"}
            </span>
          </div>
        ) : (
          <p className="faint" style={{ margin: 0 }}>
            Chart-intelligence parse was not available when this was saved
            {record.chart_tool_unavailable ? ` (${record.chart_tool_unavailable})` : ""}.
          </p>
        )}

        {record.confirmed ? (
          <div>
            <strong>Confirmed by the user:</strong> {record.confirmed.instrument} ·{" "}
            {record.confirmed.timeframe}
          </div>
        ) : (
          <p className="faint" style={{ margin: 0 }}>
            Instrument/timeframe were never confirmed for this analysis — candidates remained
            candidates.
          </p>
        )}

        {match ? (
          <div className="banner banner-info" role="note">
            <div className="banner-body">
              <strong>Market-data comparison at save time</strong>
              <div>
                {String(match.result ?? "unknown")} — {String(match.detail ?? "")}
              </div>
            </div>
          </div>
        ) : null}

        {record.image.visual_analysis ? (
          <details>
            <summary className="faint" style={{ cursor: "pointer" }}>
              Vision interpretation (model {record.image.vision_model})
            </summary>
            <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 200, overflow: "auto", whiteSpace: "pre-wrap" }}>
              {record.image.visual_analysis}
            </pre>
            <p className="faint">{record.image.uncertainty_note}</p>
          </details>
        ) : null}

        {record.image.ocr_excerpt ? (
          <details>
            <summary className="faint" style={{ cursor: "pointer" }}>
              Verbatim OCR excerpt — ground truth
            </summary>
            <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 200, overflow: "auto" }}>
              {record.image.ocr_excerpt}
            </pre>
          </details>
        ) : null}

        <p className="faint" style={{ margin: 0 }}>
          Persistence boundary: this message stores the analysis and the file reference; the file
          binary itself was retained by the platform only until{" "}
          {new Date(record.file.expires_at).toLocaleString()}.
        </p>
      </div>
    </article>
  );
}
