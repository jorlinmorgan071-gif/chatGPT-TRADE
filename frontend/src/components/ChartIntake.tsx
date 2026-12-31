/**
 * Chart screenshot workflow — the complete Mission 05 §2 journey against
 * the platform's REAL contracts:
 *
 *   attach → POST /api/v1/files (signature-validated intake, user-isolated)
 *   → file.image.analyze (deterministic facts + verbatim OCR; optional
 *     vision layer is OPT-IN with an explicit external-routing disclosure)
 *   → chart.parse (Zhimski: instrument/timeframe CANDIDATES, ambiguity,
 *     unreadable fields, explicit uncertainty)
 *   → the user CONFIRMS ambiguous instrument/timeframe before any
 *     market-data comparison (match_market_data) — candidates never
 *     silently become confirmed symbols
 *   → save the analysis into a conversation as a tool message; the file
 *     binary expires server-side (expires_at) and that boundary is stated.
 *
 * Every layer is rendered separately and labelled for what it is:
 * ground truth (image facts, verbatim OCR), model observation (vision,
 * with its uncertainty note), candidate (unconfirmed), confirmed (user
 * declaration), hypothesis. Nothing is invented; when the running
 * platform build does not register a tool, that layer states its
 * prerequisite instead of degrading silently.
 */
import { useEffect, useMemo, useState } from "react";
import { ApiError } from "@/api/client";
import {
  files,
  fileTools,
  chartTools,
  type ChartObservation,
  type ImageAnalysis,
  type StoredFile,
} from "@/api/files";
import { conversations } from "@/api/endpoints";
import {
  research,
  type ResearchChartResponse,
  type ResearchChartStage,
} from "@/api/research";
import { ErrorBanner, UnavailableBanner } from "./ErrorBanner";
import { ResearchChartView } from "./ResearchChartView";

type Phase =
  | { step: "idle" }
  | { step: "uploading" }
  | { step: "ready"; upload: StoredFile }
  | { step: "analyzing"; upload: StoredFile }
  | { step: "parsed"; upload: StoredFile; via: "layered"; image: ImageAnalysis; observation: ChartObservation | null }
  /** Canonical path: Zhimski's research.chart vertical slice (chart-research-v1). */
  | { step: "parsed"; upload: StoredFile; via: "canonical" };

export function ChartIntakePanel() {
  const [file, setFile] = useState<{ file: File; url: string } | null>(null);
  const [validation, setValidation] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const [phase, setPhase] = useState<Phase>({ step: "idle" });
  const [error, setError] = useState<ApiError | null>(null);
  const [vision, setVision] = useState(false);
  const [chartToolUnavailable, setChartToolUnavailable] = useState<string | null>(null);
  /** Canonical workflow probe: research.chart registered + operational? */
  const [canonical, setCanonical] = useState<boolean | null>(null);
  const [canonicalResult, setCanonicalResult] = useState<ResearchChartResponse | null>(null);

  // Confirmation state (gates the market-data comparison).
  const [instrument, setInstrument] = useState("");
  const [timeframe, setTimeframe] = useState("");
  const [comparing, setComparing] = useState(false);
  const [compared, setCompared] = useState<ChartObservation | null>(null);

  // Save-to-conversation state.
  const [convoList, setConvoList] = useState<{ id: string; title: string }[] | null>(null);
  const [targetConvo, setTargetConvo] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ conversationId: string; messageId: string } | null>(null);

  useEffect(() => {
    return () => {
      if (file) URL.revokeObjectURL(file.url);
    };
  }, [file]);

  // Load the conversation list as soon as there is something to save, so
  // the select is ready without requiring a focus/click first.
  useEffect(() => {
    if (phase.step === "parsed") void loadConversations();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase.step]);

  function accept(f: File | null | undefined) {
    setValidation(null);
    setError(null);
    if (!f) return;
    if (!IMAGE_TYPES.includes(f.type)) {
      setValidation(`Unsupported format “${f.type || "unknown"}”. Use PNG, JPEG or WebP.`);
      return;
    }
    if (f.size > IMAGE_MAX_BYTES) {
      setValidation(`File is ${(f.size / 1048576).toFixed(1)} MB — the limit is 5 MB.`);
      return;
    }
    if (file) URL.revokeObjectURL(file.url);
    setFile({ file: f, url: URL.createObjectURL(f) });
    setPhase({ step: "idle" });
    setChartToolUnavailable(null);
    setCompared(null);
    setSaved(null);
    setInstrument("");
    setTimeframe("");
  }

  function reset() {
    if (file) URL.revokeObjectURL(file.url);
    setFile(null);
    setPhase({ step: "idle" });
    setError(null);
    setChartToolUnavailable(null);
    setCanonical(null);
    setCanonicalResult(null);
    setCompared(null);
    setSaved(null);
    setInstrument("");
    setTimeframe("");
  }

  /** Step 1: upload through the platform's signature-validated intake. */
  async function upload() {
    if (!file || phase.step !== "idle") return;
    setError(null);
    setPhase({ step: "uploading" });
    try {
      const upload = await files.upload(file.file);
      // Probe the canonical workflow (Zhimski's research.chart @ 25eca0b):
      // it resolves Lin's file.image.analyze BY NAME at runtime, so it is
      // only operational on a build that registers both layers. A failed
      // probe means the layered fallback runs (file.image.analyze +
      // chart.parse) — honestly labelled, never silently.
      try {
        setCanonical(await research.toolAvailable("research.chart"));
      } catch {
        setCanonical(false);
      }
      setPhase({ step: "ready", upload });
    } catch (err) {
      // The local file is kept so the user can retry without re-choosing.
      setPhase({ step: "idle" });
      setError(err instanceof ApiError ? err : null);
    }
  }

  /**
   * Step 2+3: deterministic image facts + verbatim OCR (local extraction),
   * then the chart-intelligence parse. Vision is a separate opt-in layer.
   */
  async function analyze() {
    if (phase.step !== "ready") return;
    setError(null);
    setChartToolUnavailable(null);
    if (canonical) {
      // Canonical vertical slice (chart-research-v1): the workflow invokes
      // file.image.analyze THROUGH the registry, runs the typed
      // chart-observation contract and assembles the evidence classes.
      // Vision is consent-gated on the platform side (contract @ 6d2bc18:
      // default false); the user pressed this button under the disclosure
      // banner below, which is the explicit consent this passes on.
      setPhase({ step: "analyzing", upload: phase.upload });
      try {
        const result = await research.chart({
          file_id: phase.upload.file_id,
          vision_consent: true,
        });
        setCanonicalResult(result);
        setPhase({ step: "parsed", upload: phase.upload, via: "canonical" });
      } catch (err) {
        setPhase({ step: "ready", upload: phase.upload });
        setError(err instanceof ApiError ? err : null);
      }
      return;
    }
    setPhase({ step: "analyzing", upload: phase.upload });
    try {
      const image = await fileTools.imageAnalyze(phase.upload.file_id, { vision });
      try {
        const observation = await chartTools.parse({
          source: `screenshot:${phase.upload.name}`,
          ocr_text: image.ocr_text,
          image_sha256: phase.upload.sha256,
        });
        setPhase({ step: "parsed", upload: phase.upload, via: "layered", image, observation });
      } catch (err) {
        // The FILE layer succeeded; only the chart-intelligence layer is
        // unavailable on this platform build. Show facts + OCR honestly.
        setPhase({ step: "parsed", upload: phase.upload, via: "layered", image, observation: null });
        setChartToolUnavailable(
          err instanceof ApiError
            ? `${err.code}: ${err.message}`
            : "chart.parse is not available on this platform build.",
        );
      }
    } catch (err) {
      setPhase({ step: "ready", upload: phase.upload });
      setError(err instanceof ApiError ? err : null);
    }
  }

  /**
   * Step 4 (only after explicit confirmation): re-parse with the user's
   * declared instrument/timeframe and the platform's market-data match —
   * the only sanctioned comparison path (against PERSISTED observations,
   * never against a live quote as if equivalent).
   */
  async function compareConfirmed() {
    if (phase.step !== "parsed" || !instrument.trim() || !timeframe.trim()) return;
    setError(null);
    setComparing(true);
    try {
      if (phase.via === "canonical") {
        // Confirmed pair: the canonical workflow re-runs with the user's
        // declaration, the persisted-observations comparison AND the
        // deterministic TA stage (persisted candles only — never pixels).
        // The vision consent given under the disclosure banner carries to
        // the deeper stage of the SAME disclosed workflow.
        const result = await research.chart({
          file_id: phase.upload.file_id,
          declared_instrument: instrument.trim().toUpperCase(),
          declared_timeframe: timeframe.trim(),
          match_market_data: true,
          run_ta: true,
          vision_consent: true,
        });
        setCanonicalResult(result);
        return;
      }
      if (!phase.observation) return;
      const result = await chartTools.parse({
        source: `screenshot:${phase.upload.name}`,
        ocr_text: phase.image.ocr_text,
        image_sha256: phase.upload.sha256,
        declared_instrument: instrument.trim().toUpperCase(),
        declared_timeframe: timeframe.trim(),
        match_market_data: true,
      });
      setCompared(result);
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setComparing(false);
    }
  }

  /** Load the conversation list lazily when the user opens the save row. */
  async function loadConversations() {
    if (convoList) return;
    try {
      const result = await conversations.list(50, 0);
      setConvoList(result.items.map((c) => ({ id: c.id, title: c.title })));
      if (result.items.length > 0) setTargetConvo((cur) => cur || result.items[0].id);
    } catch {
      setConvoList([]);
    }
  }

  /** Step 5: persist the analysis as a tool message (file reference kept). */
  async function save() {
    if (phase.step !== "parsed" || !targetConvo) return;
    setError(null);
    setSaving(true);
    try {
      const record = buildAnalysisRecord(
        phase,
        {
          instrument: instrument.trim(),
          timeframe: timeframe.trim(),
          compared,
        },
        canonicalResult,
      );
      const message = await conversations.addMessage(
        targetConvo,
        "tool",
        JSON.stringify(record),
        {
          kind: "chart_analysis",
          file_id: phase.upload.file_id,
          sha256: phase.upload.sha256,
        },
      );
      setSaved({ conversationId: targetConvo, messageId: message.id });
    } catch (err) {
      setError(err instanceof ApiError ? err : null);
    } finally {
      setSaving(false);
    }
  }

  const instrumentOptions = useMemo(() => {
    const base =
      phase.step === "parsed" && phase.via === "layered" && phase.observation
        ? phase.observation.instrument_candidates
        : phase.step === "parsed" && canonicalResult
          ? canonicalResult.instrument_candidates
          : [];
    return Array.from(new Set(base.map((c) => c.toUpperCase()))).sort();
  }, [phase, canonicalResult]);

  const timeframeOptions = useMemo(() => {
    const base =
      phase.step === "parsed" && phase.via === "layered" && phase.observation
        ? phase.observation.timeframe_candidates
        : phase.step === "parsed" && canonicalResult
          ? canonicalResult.timeframe_candidates
          : [];
    return Array.from(new Set(base)).sort();
  }, [phase, canonicalResult]);

  return (
    <section className="panel panel-pad" aria-label="Chart screenshot workflow">
      <h3>Chart screenshot analysis</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Upload a chart screenshot to the platform's file intake, extract its
        facts and OCR locally, parse chart candidates, then — only after you
        confirm the ambiguous instrument/timeframe — compare against the
        platform's persisted market observations. Candidates stay candidates
        until confirmed; nothing here triggers trades.
      </p>

      {validation ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner error={new ApiError({ status: 422, code: "validation_failed", message: validation })} />
        </div>
      ) : null}
      {error ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner error={error} />
        </div>
      ) : null}

      {!file ? (
        <>
          <label
            className={`dropzone${dragOver ? " dragover" : ""}`}
            style={{ display: "block", cursor: "pointer" }}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              accept(e.dataTransfer.files?.[0]);
            }}
          >
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              style={{ display: "none" }}
              onChange={(e) => accept(e.target.files?.[0])}
            />
            <strong>Drop a chart screenshot or click to choose</strong>
            <div className="faint">PNG, JPEG or WebP · up to 5 MB</div>
          </label>

          <details className="quality-guide" style={{ marginTop: "var(--space-4)" }} open>
            <summary className="faint" style={{ cursor: "pointer" }}>
              Prepare the screenshot for a useful analysis (read this first)
            </summary>
            <ul className="faint" style={{ margin: "var(--space-3) 0 0", paddingLeft: "1.1rem" }}>
              <li>capture the full chart area — <strong>cropped axes cannot be read</strong></li>
              <li>keep the <strong>symbol and timeframe visible</strong> in the frame</li>
              <li>use a sharp, high-resolution capture — <strong>blur hides labels</strong></li>
              <li>make sure the <strong>price scale is not hidden or clipped</strong></li>
              <li>avoid dense indicator panels overlapping price — <strong>overlays obscure candles</strong></li>
              <li>include <strong>enough candles</strong> for structure (a handful of bars is not analysable)</li>
            </ul>
          </details>
        </>
      ) : (
        <>
          {/* ---------------- layer 0: the original image ---------------- */}
          <img className="chart-preview" src={file.url} alt={`Chart screenshot ${file.file.name}`} />
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            {file.file.name} · {(file.file.size / 1024).toFixed(0)} KB — original image, unmodified.
          </p>

          {phase.step === "idle" ? (
            <div style={{ display: "flex", gap: "var(--space-2)", marginTop: "var(--space-3)" }}>
              <button className="btn btn-primary" onClick={() => void upload()}>
                Upload to the platform
              </button>
              <button className="btn btn-sm" onClick={reset}>
                Remove
              </button>
            </div>
          ) : null}

          {phase.step === "uploading" ? <p className="faint">Uploading through the signed file intake…</p> : null}

          {phase.step === "ready" || phase.step === "analyzing" || phase.step === "parsed" ? (
            <div className="upload-facts" style={{ marginTop: "var(--space-3)" }}>
              <div className="faint">
                Uploaded · file <code className="mono">{phase.upload.file_id}</code> · sha256{" "}
                <code className="mono">{phase.upload.sha256.slice(0, 16)}…</code> · stored until{" "}
                {new Date(phase.upload.expires_at).toLocaleString()} (platform retention).
              </div>
            </div>
          ) : null}

          {phase.step === "ready" || phase.step === "analyzing" ? (
            <div style={{ marginTop: "var(--space-4)", display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
              {canonical ? (
                /* Canonical workflow: research.chart is consent-gated on the
                   platform side (vision_consent defaults false, contract @
                   6d2bc18) — pressing the button under THIS disclosure is
                   the explicit consent; the provider's own routing
                   disclosure comes back in the response and is rendered. */
                <div className="banner banner-info" role="note">
                  <div className="banner-body">
                    <strong>Canonical chart research is available on this build.</strong>
                    <div>
                      The platform's <code>research.chart</code> workflow
                      (chart-research-v1) will run the full pipeline: file
                      analysis, OCR, the typed chart observation, separate
                      evidence classes and — after you confirm the
                      instrument/timeframe — the persisted-market-data
                      comparison and deterministic TA.
                    </div>
                    <div className="faint" style={{ marginTop: 4 }}>
                      External routing, by your consent: running this workflow
                      sends your image to the platform's <strong>free</strong>{" "}
                      vision model (file.image.analyze). The platform's
                      contract keeps vision OFF unless you act here — pressing
                      “Run chart research (canonical)” is that consent. OCR
                      text is the ground truth; vision output is a separate,
                      labelled hypothesis layer, and the provider's routing
                      disclosure is shown with the results.
                    </div>
                  </div>
                </div>
              ) : (
              <label style={{ display: "flex", gap: 8, alignItems: "flex-start", cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={vision}
                  onChange={(e) => setVision(e.target.checked)}
                  disabled={phase.step === "analyzing"}
                />
                <span>
                  <strong>Also run vision-model analysis</strong> (optional)
                  <span className="faint" style={{ display: "block" }}>
                    External routing: the image's deterministic facts and verbatim OCR text are
                    sent to the platform's <strong>free</strong> vision model. Local extraction
                    (facts + OCR) runs either way and is the ground truth; model observations are
                    a separate, clearly-labelled layer. Leave this off for local extraction only.
                  </span>
                  {canonical === false ? (
                    <span className="faint" style={{ display: "block", marginTop: 4 }}>
                      The canonical <code>research.chart</code> workflow is not
                      registered on this platform build — the underlying file
                      and chart layers are used directly (labelled as such).
                    </span>
                  ) : null}
                </span>
              </label>
              )}
              <div style={{ display: "flex", gap: "var(--space-2)" }}>
                <button
                  className="btn btn-primary"
                  onClick={() => void analyze()}
                  disabled={phase.step === "analyzing"}
                >
                  {phase.step === "analyzing"
                    ? "Analyzing…"
                    : canonical
                      ? "Run chart research (canonical)"
                      : "Analyze (local extraction first)"}
                </button>
                <button className="btn btn-sm" onClick={reset} disabled={phase.step === "analyzing"}>
                  Remove
                </button>
              </div>
            </div>
          ) : null}

          {phase.step === "parsed" ? (
            <div style={{ marginTop: "var(--space-4)", display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
              {phase.via === "canonical" ? (
                canonicalResult ? (
                <>
                  {/* -------- canonical workflow: research.chart -------- */}
                  <ResearchChartView result={canonicalResult} />

                  {/* ------------- confirmation gate (canonical) --------- */}
                  <div className="analysis-layer">
                    <div className="section-title">Confirm instrument &amp; timeframe</div>
                    {canonicalResult.needs_confirmation.length > 0 ? (
                      <div className="banner banner-warn" role="note" style={{ marginBottom: "var(--space-3)" }}>
                        <div className="banner-body">
                          <strong>The analysis is ambiguous — confirmation required</strong>
                          <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                            {canonicalResult.needs_confirmation.map((n) => (
                              <li key={n}>{n}</li>
                            ))}
                          </ul>
                          <div className="faint" style={{ marginTop: 4 }}>
                            No market-data comparison or deterministic TA runs
                            until you confirm. An OCR candidate never becomes a
                            confirmed symbol by itself.
                          </div>
                        </div>
                      </div>
                    ) : (
                      <p className="faint">
                        No ambiguity was flagged. Declare the instrument/timeframe
                        to enable the persisted-market-data comparison and the
                        deterministic TA stage.
                      </p>
                    )}
                    <div style={{ display: "flex", gap: "var(--space-3)", flexWrap: "wrap", alignItems: "flex-end" }}>
                      <label>
                        <span className="faint">Instrument (declared by you)</span>
                        <input
                          className="input mono"
                          list="chart-instrument-options"
                          value={instrument}
                          onChange={(e) => setInstrument(e.target.value)}
                          placeholder="e.g. BTCUSDT"
                          aria-label="Declared instrument"
                        />
                      </label>
                      <label>
                        <span className="faint">Timeframe (declared by you)</span>
                        <input
                          className="input mono"
                          list="chart-timeframe-options"
                          value={timeframe}
                          onChange={(e) => setTimeframe(e.target.value)}
                          placeholder="e.g. 1h"
                          aria-label="Declared timeframe"
                        />
                      </label>
                      <button
                        className="btn"
                        onClick={() => void compareConfirmed()}
                        disabled={!instrument.trim() || !timeframe.trim() || comparing}
                        title="Re-run the canonical workflow with your declaration: persisted-observations comparison + deterministic TA (persisted candles only — never the screenshot)."
                      >
                        {comparing ? "Comparing…" : "Compare + run deterministic TA"}
                      </button>
                    </div>
                  </div>
                </>
                ) : (
                  <p className="faint">The canonical workflow returned no result.</p>
                )
              ) : (
              <>
              {/* ------------- layer 1: deterministic facts + OCR ---------- */}
              <div className="analysis-layer">
                <div className="section-title">Image facts · ground truth</div>
                <div className="faint">
                  {phase.image.format.toUpperCase()} · {phase.image.width}×{phase.image.height} px ·
                  mode {phase.image.mode}
                  {phase.image.ocr_available
                    ? " · OCR engine available"
                    : " · OCR engine NOT configured on the server — no text was read"}
                </div>
                {phase.image.ocr_text ? (
                  <details style={{ marginTop: "var(--space-2)" }}>
                    <summary className="faint" style={{ cursor: "pointer" }}>
                      Verbatim OCR text ({phase.image.ocr_text.length} chars) — ground truth
                    </summary>
                    <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 220, overflow: "auto" }}>
                      {phase.image.ocr_text}
                    </pre>
                  </details>
                ) : (
                  <p className="faint" style={{ marginTop: "var(--space-2)" }}>
                    OCR found no readable text — a screenshot without legible labels cannot
                    produce confirmed values.
                  </p>
                )}
              </div>

              {/* ------------- layer 2: vision interpretation -------------- */}
              <div className="analysis-layer">
                <div className="section-title">Vision interpretation · model observation</div>
                {phase.image.visual_analysis ? (
                  <>
                    <div className="faint">
                      Model <code className="mono">{phase.image.vision_model}</code> — its own
                      observations with its own uncertainty language:
                    </div>
                    <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 260, overflow: "auto", whiteSpace: "pre-wrap" }}>
                      {phase.image.visual_analysis}
                    </pre>
                    <p className="faint">{phase.image.uncertainty_note}</p>
                  </>
                ) : (
                  <p className="faint">
                    Not requested for this analysis ({vision ? "no free vision model was healthy" : "local extraction only"}).
                    {phase.image.uncertainty_note ? ` ${phase.image.uncertainty_note}` : ""}
                  </p>
                )}
                {phase.image.routing_disclosure ? (
                  <p className="faint" style={{ margin: "4px 0 0" }}>
                    <strong>Routing:</strong> {phase.image.routing_disclosure}
                  </p>
                ) : null}
              </div>

              {/* ------------- layer 3: chart candidates ------------------- */}
              {phase.observation ? (
                <div className="analysis-layer">
                  <div className="section-title">Chart parse · candidates &amp; ambiguity</div>
                  <ChartObservationView observation={phase.observation} />
                </div>
              ) : (
                <UnavailableBanner title="Chart-intelligence parse not available on this platform build">
                  The platform build this app is connected to does not register{" "}
                  <code>chart.parse</code> ({chartToolUnavailable ?? "tool not registered"}).
                  Image facts and verbatim OCR above are the platform's real output; the
                  candidate/ambiguity layer needs Zhimski's chart-intelligence module (branch{" "}
                  <code>agent/zhimski-intelligence</code>) integrated by the lead architect.
                </UnavailableBanner>
              )}

              {/* ------------- layer 4: confirmation gate ------------------- */}
              {phase.observation ? (
                <div className="analysis-layer">
                  <div className="section-title">Confirm instrument &amp; timeframe</div>
                  {phase.observation.needs_confirmation.length > 0 ? (
                    <div className="banner banner-warn" role="note" style={{ marginBottom: "var(--space-3)" }}>
                      <div className="banner-body">
                        <strong>The analysis is ambiguous — confirmation required</strong>
                        <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                          {phase.observation.needs_confirmation.map((n) => (
                            <li key={n}>{n}</li>
                          ))}
                        </ul>
                        <div className="faint" style={{ marginTop: 4 }}>
                          No sizing or market-data comparison runs until you confirm. An OCR
                          candidate never becomes a confirmed symbol by itself.
                        </div>
                      </div>
                    </div>
                  ) : (
                    <p className="faint">
                      No ambiguity was flagged. You can still declare the instrument/timeframe
                      explicitly before comparing.
                    </p>
                  )}
                  <div style={{ display: "flex", gap: "var(--space-3)", flexWrap: "wrap", alignItems: "flex-end" }}>
                    <label>
                      <span className="faint">Instrument (declared by you)</span>
                      <input
                        className="input mono"
                        list="chart-instrument-options"
                        value={instrument}
                        onChange={(e) => setInstrument(e.target.value)}
                        placeholder="e.g. BTCUSDT"
                        aria-label="Declared instrument"
                      />
                      <datalist id="chart-instrument-options">
                        {instrumentOptions.map((o) => (
                          <option key={o} value={o} />
                        ))}
                      </datalist>
                    </label>
                    <label>
                      <span className="faint">Timeframe (declared by you)</span>
                      <input
                        className="input mono"
                        list="chart-timeframe-options"
                        value={timeframe}
                        onChange={(e) => setTimeframe(e.target.value)}
                        placeholder="e.g. 1h"
                        aria-label="Declared timeframe"
                      />
                      <datalist id="chart-timeframe-options">
                        {timeframeOptions.map((o) => (
                          <option key={o} value={o} />
                        ))}
                      </datalist>
                    </label>
                    <button
                      className="btn"
                      onClick={() => void compareConfirmed()}
                      disabled={!instrument.trim() || !timeframe.trim() || comparing}
                      title="Re-parse with your declaration and compare against persisted market observations."
                    >
                      {comparing ? "Comparing…" : "Compare with persisted market data"}
                    </button>
                  </div>

                  {compared?.market_data_match ? (
                    <div
                      className={`banner ${compared.market_data_match.match === true ? "banner-ok" : "banner-info"}`}
                      role="note"
                      style={{ marginTop: "var(--space-3)" }}
                    >
                      <div className="banner-body">
                        <strong>Market-data comparison (persisted observations)</strong>
                        <div>
                          {String(compared.market_data_match.result)} —{" "}
                          {String(compared.market_data_match.detail)}
                        </div>
                        <div className="faint" style={{ marginTop: 4 }}>
                          Compared against the platform's persisted candle observations for{" "}
                          {String(compared.market_data_match.compared_instrument ?? instrument)}/
                          {String(compared.market_data_match.compared_timeframe ?? timeframe)}.
                          Screenshot estimates are never treated as authoritative market data;
                          a live quote is never compared as if equivalent.
                        </div>
                      </div>
                    </div>
                  ) : compared ? (
                    <p className="faint" style={{ marginTop: "var(--space-3)" }}>
                      The platform reported nothing comparable for {instrument}/{timeframe} —
                      estimates remain estimates.
                    </p>
                  ) : null}
                </div>
              ) : null}
              </>
              )}

              {/* ------------- save to a conversation (both paths) --------- */}
              <div className="analysis-layer">
                <div className="section-title">Save this analysis</div>
              <div style={{ display: "flex", gap: "var(--space-3)", flexWrap: "wrap", alignItems: "flex-end" }}>
                <label>
                  <span className="faint">Conversation</span>
                  <select
                    className="input"
                    value={targetConvo}
                    onChange={(e) => setTargetConvo(e.target.value)}
                    onFocus={() => void loadConversations()}
                    onClick={() => void loadConversations()}
                    aria-label="Conversation to save the analysis into"
                  >
                    {convoList === null ? <option value="">Loading…</option> : null}
                    {convoList?.length === 0 ? <option value="">(no conversations yet)</option> : null}
                    {convoList?.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.title}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  className="btn"
                  onClick={() => void save()}
                  disabled={!targetConvo || saving}
                >
                  {saving ? "Saving…" : "Save analysis to conversation"}
                </button>
              </div>
              {saved ? (
                <div className="banner banner-ok" role="status" style={{ marginTop: "var(--space-3)" }}>
                  <div className="banner-body">
                    Saved as message <code className="mono">{saved.messageId}</code>. Revisit it
                    in that conversation's history.
                    <div className="faint" style={{ marginTop: 4 }}>
                      Persistence boundary: the analysis JSON and the file reference
                      (<code className="mono">{phase.upload.file_id}</code>) are stored in the
                      message; the file binary itself is retained by the platform only until{" "}
                      {new Date(phase.upload.expires_at).toLocaleString()}. There is no separate
                      saved chart-analysis object in the platform API.
                    </div>
                  </div>
                </div>
              ) : (
                <p className="faint" style={{ marginTop: "var(--space-2)" }}>
                  Saves the layered analysis (facts, OCR, vision note, candidates, your
                  confirmation and comparison result) as a tool message with the file id and
                  hash. The platform has no dedicated chart-analysis persistence object — the
                  message + file reference is the boundary, stated plainly.
                </p>
              )}
              <div>
                <button className="btn btn-sm" onClick={reset}>
                  Analyse another screenshot
                </button>
              </div>
              </div>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}

/** The chart-intelligence layers: candidates, ambiguity, uncertainty. */
function ChartObservationView({ observation }: { observation: ChartObservation }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
      <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
        <span className="chip chip-faint" title="Candidates from OCR text — unconfirmed.">
          instrument: {observation.instrument_candidates.length > 0
            ? observation.instrument_candidates.join(", ")
            : "none detected"}
        </span>
        <span className="chip chip-faint" title="Candidates from OCR text — unconfirmed.">
          timeframe: {observation.timeframe_candidates.length > 0
            ? observation.timeframe_candidates.join(", ")
            : "none detected"}
        </span>
        {observation.chart_type ? (
          <span className="chip chip-faint">chart type: {observation.chart_type}</span>
        ) : null}
        {observation.indicators_visible.map((i) => (
          <span key={i} className="tag">indicator: {i}</span>
        ))}
        {observation.drawings_levels.map((d) => (
          <span key={d} className="tag">drawing: {d}</span>
        ))}
      </div>

      {observation.broker_ui_elements.length > 0 ? (
        <div className="banner banner-info" role="note">
          <div className="banner-body">
            <strong>Broker-UI elements detected</strong>
            <div>{observation.broker_ui_elements.join(", ")}</div>
            <div className="faint" style={{ marginTop: 4 }}>
              Recognised as interface elements only — never as chart content, never as orders.
            </div>
          </div>
        </div>
      ) : null}

      {observation.price_axis.labels_detected > 0 ? (
        <div className="faint">
          Price-axis labels seen: {observation.price_axis.sample.join(", ")} —{" "}
          {observation.price_axis.note}
        </div>
      ) : (
        <div className="faint">
          No price-axis labels were readable — the scale is unknown and pixel-to-price mapping is
          never guessed.
        </div>
      )}

      {observation.unreadable_fields.length > 0 ? (
        <div>
          <strong className="faint">Unreadable / missing:</strong>
          <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
            {observation.unreadable_fields.map((u) => (
              <li key={u}>{u}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="banner banner-info" role="note">
        <div className="banner-body">
          <strong>Uncertainty ({observation.uncertainty.level})</strong>
          <div>{observation.uncertainty.statement}</div>
        </div>
      </div>

      {observation.evidence.observed_facts.length > 0 ? (
        <details>
          <summary className="faint" style={{ cursor: "pointer" }}>
            Evidence ({observation.evidence.observed_facts.length} observed ·{" "}
            {observation.evidence.calculations.length} calculated ·{" "}
            {observation.evidence.interpretations.length} interpreted ·{" "}
            {observation.evidence.hypotheses.length} hypotheses)
          </summary>
          <ul className="faint" style={{ margin: "var(--space-2) 0 0", paddingLeft: "1.1rem" }}>
            {observation.evidence.observed_facts.map((f) => (
              <li key={f}>observed: {f}</li>
            ))}
            {observation.evidence.calculations.map((f) => (
              <li key={f}>calculated: {f}</li>
            ))}
            {observation.evidence.interpretations.map((f) => (
              <li key={f}>interpreted: {f}</li>
            ))}
            {observation.evidence.hypotheses.map((f) => (
              <li key={f}>hypothesis: {f}</li>
            ))}
          </ul>
        </details>
      ) : null}

      <p className="faint" style={{ margin: 0 }}>
        Platform guarantees: {observation.guarantees.join(" · ")}
      </p>
    </div>
  );
}

/** The persisted analysis record (tool message content). */
export interface ChartAnalysisRecord {
  kind: "chart_analysis";
  saved_at: string;
  file: { file_id: string; name: string; sha256: string; expires_at: string };
  image: {
    format: string;
    width: number;
    height: number;
    ocr_chars: number;
    ocr_excerpt: string;
    ocr_truncated: boolean;
    vision_model: string | null;
    visual_analysis: string | null;
    uncertainty_note: string;
  };
  observation: ChartObservation | null;
  chart_tool_unavailable?: string;
  confirmed: { instrument: string; timeframe: string } | null;
  market_data_match: Record<string, unknown> | null;
  /** Present when the analysis ran through Zhimski's canonical
   *  research.chart workflow (chart-research-v1). */
  canonical?: {
    workflow_id: string;
    stages: ResearchChartStage[];
    evidence: ResearchChartResponse["evidence"];
    deterministic_ta: ResearchChartResponse["deterministic_ta"];
    market_data_match: Record<string, unknown> | null;
    guarantees: string[];
    trace_id: string;
  };
}

function buildAnalysisRecord(
  phase:
    | { step: "parsed"; upload: StoredFile; via: "layered"; image: ImageAnalysis; observation: ChartObservation | null }
    | { step: "parsed"; upload: StoredFile; via: "canonical" },
  confirmed: { instrument: string; timeframe: string; compared: ChartObservation | null },
  canonicalResult: ResearchChartResponse | null,
): ChartAnalysisRecord {
  const OCR_STORE_LIMIT = 4000;

  if (phase.via === "canonical") {
    // The canonical workflow's own response carries everything; the
    // record keeps the full evidence classes, stages, TA and guarantees.
    const r = canonicalResult;
    const ocr = r?.ocr.text ?? "";
    return {
      kind: "chart_analysis",
      saved_at: new Date().toISOString(),
      file: {
        file_id: phase.upload.file_id,
        name: phase.upload.name,
        sha256: phase.upload.sha256,
        expires_at: phase.upload.expires_at,
      },
      image: {
        format: r?.file.format ?? "unknown",
        width: r?.file.dimensions?.[0] ?? 0,
        height: r?.file.dimensions?.[1] ?? 0,
        ocr_chars: ocr.length,
        ocr_excerpt: ocr.slice(0, OCR_STORE_LIMIT),
        ocr_truncated: ocr.length > OCR_STORE_LIMIT,
        vision_model: r?.vision_observations.model ?? null,
        visual_analysis: r?.vision_observations.text ?? null,
        uncertainty_note: r?.vision_observations.uncertainty_note ?? "",
      },
      observation: null,
      confirmed:
        confirmed.instrument && confirmed.timeframe
          ? { instrument: confirmed.instrument, timeframe: confirmed.timeframe }
          : null,
      market_data_match: r?.market_data_match ?? null,
      canonical: r
        ? {
            workflow_id: r.workflow.workflow_id,
            stages: r.stages,
            evidence: r.evidence,
            deterministic_ta: r.deterministic_ta,
            market_data_match: r.market_data_match,
            guarantees: r.guarantees,
            trace_id: r.trace_id,
          }
        : undefined,
    };
  }

  const ocr = phase.image.ocr_text;
  return {
    kind: "chart_analysis",
    saved_at: new Date().toISOString(),
    file: {
      file_id: phase.upload.file_id,
      name: phase.upload.name,
      sha256: phase.upload.sha256,
      expires_at: phase.upload.expires_at,
    },
    image: {
      format: phase.image.format,
      width: phase.image.width,
      height: phase.image.height,
      ocr_chars: ocr.length,
      ocr_excerpt: ocr.slice(0, OCR_STORE_LIMIT),
      ocr_truncated: ocr.length > OCR_STORE_LIMIT,
      vision_model: phase.image.vision_model,
      visual_analysis: phase.image.visual_analysis,
      uncertainty_note: phase.image.uncertainty_note,
    },
    observation: phase.observation ?? null,
    chart_tool_unavailable: phase.observation ? undefined : "chart.parse not registered",
    confirmed:
      confirmed.instrument && confirmed.timeframe
        ? { instrument: confirmed.instrument, timeframe: confirmed.timeframe }
        : null,
    market_data_match: confirmed.compared?.market_data_match ?? null,
  };
}

// Chart intake limits — client-side validation only, enforced before upload.
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
const IMAGE_MAX_BYTES = 5 * 1024 * 1024;
