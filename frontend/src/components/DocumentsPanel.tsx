/**
 * Document intelligence (Mission 05 §3) — the full user workflow against
 * Lin's real file contracts (POST/GET /api/v1/files + file.pdf.extract +
 * file.document.extract) and Zhimski's dataset validation
 * (dataset.csv / dataset.xlsx, verified read-only on branch
 * agent/zhimski-intelligence).
 *
 * Honesty rules:
 * - Extraction output is rendered SEPARATELY from any AI interpretation:
 *   the anchored text/rows below are the platform's own extraction
 *   (ground truth), never mixed with model output.
 * - Asking a question about a file runs a REAL agent turn: the platform's
 *   document_research specialist extracts with its own tools and cites
 *   anchors. The external-routing disclosure states plainly that document
 *   content goes to the platform's FREE models. No content is routed
 *   anywhere by this panel itself.
 * - Dataset validation runs Zhimski's real tools when the connected build
 *   registers them; otherwise the exact prerequisite is stated. Imported
 *   datasets are never treated as live market data.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/api/client";
import {
  files,
  fileTools,
  type DocumentExtraction,
  type PdfExtraction,
  type StoredFile,
} from "@/api/files";
import { tools } from "@/api/endpoints";
import { ai } from "@/api/ai";
import { conversations } from "@/api/endpoints";
import { ErrorBanner, UnavailableBanner } from "./ErrorBanner";
import { AgentTurnCard, } from "@/components/ai/AgentTurnCard";
import {
  research,
  type DocumentsResearchResponse,
} from "@/api/research";
import { DocumentsResearchView } from "./DocumentsResearchView";
import type { AgentTurnResponse } from "@/api/ai";

const DOC_MIMES = [
  "application/pdf",
  "text/plain",
  "text/markdown",
  "text/csv",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
];
const DOC_MAX_BYTES = 10 * 1024 * 1024; // platform intake limit

export function DocumentsPanel() {
  const [stored, setStored] = useState<StoredFile[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<ApiError | null>(null);
  const [validation, setValidation] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const result = await files.list();
      setStored(result.items.filter((f) => !f.purged));
      setListError(null);
    } catch (err) {
      setListError(err instanceof ApiError ? err.message : "file list unavailable");
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function accept(f: File | null | undefined) {
    setValidation(null);
    setUploadError(null);
    if (!f) return;
    if (!DOC_MIMES.includes(f.type)) {
      setValidation(
        `Unsupported type “${f.type || "unknown"}”. Supported: PDF, TXT, Markdown, CSV, DOCX, XLSX.`,
      );
      return;
    }
    if (f.size > DOC_MAX_BYTES) {
      setValidation(
        `File is ${(f.size / 1048576).toFixed(1)} MB — the platform intake limit is 10 MB.`,
      );
      return;
    }
    setUploading(true);
    try {
      const uploaded = await files.upload(f);
      await refresh();
      // Open the fresh file immediately.
      setViewing({ file: uploaded, localFile: f });
    } catch (err) {
      setUploadError(err instanceof ApiError ? err : null);
    } finally {
      setUploading(false);
    }
  }

  const [viewing, setViewing] = useState<{ file: StoredFile; localFile: File | null } | null>(null);

  return (
    <section className="panel panel-pad" aria-label="Document intelligence">
      <h3>Documents</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Upload PDFs (incl. scanned OCR), text, Markdown, CSV, DOCX or XLSX to
        the platform's signed intake. Extract with source anchors, ask the AI
        document-research specialist about a file, and validate CSV/XLSX as
        OHLCV datasets. Extracted text is always shown separately from any AI
        interpretation.
      </p>

      {uploadError ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner error={uploadError} />
        </div>
      ) : null}
      {validation ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner
            error={new ApiError({ status: 422, code: "validation_failed", message: validation })}
          />
        </div>
      ) : null}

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
          void accept(e.dataTransfer.files?.[0]);
        }}
      >
        <input
          type="file"
          accept={DOC_MIMES.join(",")}
          style={{ display: "none" }}
          onChange={(e) => void accept(e.target.files?.[0])}
        />
        <strong>{uploading ? "Uploading…" : "Drop a document or click to choose"}</strong>
        <div className="faint">
          PDF · TXT · MD · CSV · DOCX · XLSX · up to 10 MB — signed intake, user-isolated
        </div>
      </label>

      {listError ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <UnavailableBanner title="File list unavailable">
            The platform file list could not be loaded ({listError}). Upload still works; the list
            refreshes on the next upload. Prerequisite: the platform's files module (branch{" "}
            <code>agent/lin-platform</code>).
          </UnavailableBanner>
        </div>
      ) : null}

      {stored !== null && stored.length > 0 ? (
        <div style={{ marginTop: "var(--space-4)" }}>
          <div className="section-title">Your stored files ({stored.length})</div>
          <ul className="agent-list" style={{ marginTop: "var(--space-2)" }}>
            {stored.map((f) => (
              <li key={f.file_id} className="agent-row">
                <span className="agent-name mono">{f.name}</span>
                <span className="faint">{f.mime_type.replace("application/", "").replace("text/", "")}</span>
                <span className="faint">{(f.size_bytes / 1024).toFixed(0)} KB</span>
                <span className="faint" title={`sha256 ${f.sha256}`}>
                  {f.sha256.slice(0, 10)}…
                </span>
                <span className="faint" title="Platform retention — the binary is purged after this time.">
                  expires {new Date(f.expires_at).toLocaleDateString()}
                </span>
                <button
                  className="btn btn-sm"
                  onClick={() => setViewing({ file: f, localFile: null })}
                >
                  Open
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {viewing ? <DocumentViewer file={viewing.file} localFile={viewing.localFile} /> : null}
    </section>
  );
}

// --------------------------------------------------------------------- //

function DocumentViewer({ file, localFile }: { file: StoredFile; localFile: File | null }) {
  const isPdf = file.mime_type === "application/pdf";
  const isSheet =
    file.mime_type === "text/csv" ||
    file.mime_type ===
      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

  const [extraction, setExtraction] = useState<PdfExtraction | DocumentExtraction | null>(null);
  const [extractError, setExtractError] = useState<ApiError | null>(null);
  const [extracting, setExtracting] = useState(false);
  /** Canonical documents.research probe (needs Lin's file layer in the
   *  same build as Zhimski's research tools). */
  const [canonical, setCanonical] = useState<boolean | null>(null);
  const [canonicalResult, setCanonicalResult] = useState<DocumentsResearchResponse | null>(null);
  const [canonicalBusy, setCanonicalBusy] = useState(false);

  const runExtract = useCallback(async () => {
    setExtractError(null);
    setExtracting(true);
    try {
      // Prefer the canonical research pipeline: it extracts through the
      // same file tools, then maps the content into typed ANCHORED claims
      // and (with an instrument) deterministic verification + formula
      // verdicts. Falls back to the raw extraction view when absent.
      try {
        const available = await research.toolAvailable("documents.research");
        setCanonical(available);
        if (available) {
          const result = await research.documents({
            file_id: file.file_id,
            file_sha256: file.sha256,
          });
          setCanonicalResult(result);
          return;
        }
      } catch {
        setCanonical(false);
      }
      const result = isPdf
        ? await fileTools.pdfExtract(file.file_id, {})
        : await fileTools.documentExtract(file.file_id, {});
      setExtraction(result);
    } catch (err) {
      setExtractError(err instanceof ApiError ? err : null);
    } finally {
      setExtracting(false);
    }
  }, [file.file_id, file.sha256, isPdf]);

  useEffect(() => {
    void runExtract();
  }, [runExtract]);

  /** Re-run the canonical pipeline WITH an instrument spec (verification +
   *  formula verdicts). The instrument fields follow the platform's
   *  InstrumentSpec; the user supplies the values, nothing is invented. */
  const runVerified = useCallback(
    async (instrument: Record<string, unknown>) => {
      if (!canonical) return;
      setCanonicalBusy(true);
      setExtractError(null);
      try {
        const result = await research.documents({
          file_id: file.file_id,
          file_sha256: file.sha256,
          verify: true,
          instrument,
        });
        setCanonicalResult(result);
      } catch (err) {
        setExtractError(err instanceof ApiError ? err : null);
      } finally {
        setCanonicalBusy(false);
      }
    },
    [canonical, file.file_id, file.sha256],
  );

  return (
    <div className="analysis-layer" style={{ marginTop: "var(--space-4)" }} aria-label={`Document ${file.name}`}>
      <div style={{ display: "flex", gap: "var(--space-3)", alignItems: "center", flexWrap: "wrap" }}>
        <strong className="mono">{file.name}</strong>
        <span className="faint">{file.file_id}</span>
        <span className="faint" title={`sha256 ${file.sha256}`}>
          sha256 {file.sha256.slice(0, 12)}…
        </span>
        {extracting ? <span className="faint">Extracting…</span> : null}
        {!extracting && extraction ? (
          <button className="btn btn-sm" onClick={() => void runExtract()}>
            Re-extract
          </button>
        ) : null}
      </div>

      {extractError ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <ErrorBanner error={extractError} />
        </div>
      ) : null}

      {canonicalResult ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <DocumentsResearchView
            result={canonicalResult}
            onVerify={
              canonical
                ? (instrument: Record<string, unknown>) => void runVerified(instrument)
                : undefined
            }
            verifyBusy={canonicalBusy}
          />
        </div>
      ) : extraction ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          {canonical === false ? (
            <p className="faint" style={{ margin: "0 0 var(--space-2)" }}>
              The canonical <code>documents.research</code> pipeline is not
              registered on this build — showing the raw extraction layer
              (the same anchors the research pipeline consumes).
            </p>
          ) : null}
          <ExtractionView extraction={extraction} />
        </div>
      ) : null}

      {/* AI questions about this file (real agent turn + routing disclosure) */}
      <AskAboutFile file={file} />

      {/* Dataset validation for CSV/XLSX (Zhimski's real tools) */}
      {isSheet ? <DatasetValidation file={file} localFile={localFile} /> : null}
    </div>
  );
}

/** Anchored extraction view per format — the ground-truth layer. */
function ExtractionView({ extraction }: { extraction: PdfExtraction | DocumentExtraction }) {
  if (extraction.format === "pdf") {
    return (
      <div>
        <div className="faint">
          {extraction.page_count} pages · metadata:{" "}
          {Object.keys(extraction.metadata).length > 0
            ? Object.entries(extraction.metadata).map(([k, v]) => `${k}=${v}`).join(" · ")
            : "(none)"}{" "}
          · {extraction.ocr_available ? "OCR engine available" : "OCR engine NOT configured — scanned pages stay unread"}
        </div>
        <p className="faint">{extraction.note}</p>
        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)", maxHeight: 420, overflow: "auto" }}>
          {extraction.pages.map((p) => (
            <details key={p.page} open={p.page === 1}>
              <summary className="faint" style={{ cursor: "pointer" }}>
                Page {p.page} · {p.char_count} chars
                {p.ocr_used ? " · OCR (scanned page — honestly marked)" : ""}
              </summary>
              <pre className="md-pre" style={{ marginTop: "var(--space-2)", maxHeight: 200, overflow: "auto", whiteSpace: "pre-wrap" }}>
                {p.text || "(no extractable text on this page)"}
              </pre>
            </details>
          ))}
        </div>
      </div>
    );
  }

  if (extraction.format === "csv") {
    return (
      <div>
        <div className="faint">{extraction.row_count} rows · 1-based row anchors</div>
        <div className="md-table-wrap" style={{ maxHeight: 360, overflow: "auto" }}>
          <table className="table md-table">
            <tbody>
              {extraction.rows.map((r) => (
                <tr key={r.row}>
                  <td className="faint mono" style={{ width: 44 }}>{r.row}</td>
                  {r.cells.map((c, i) => (
                    <td key={i}>{c}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  if (extraction.format === "txt" || extraction.format === "markdown") {
    return (
      <div>
        <div className="faint">{extraction.line_count} lines · 1-based line anchors</div>
        <div className="md-pre" style={{ maxHeight: 360, overflow: "auto" }}>
          {extraction.lines.map((l) => (
            <div key={l.line}>
              <span className="faint mono" style={{ display: "inline-block", width: 44 }}>
                {l.line}
              </span>
              {l.text || "\u00A0"}
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (extraction.format === "docx") {
    return (
      <div>
        <div className="faint">{extraction.block_count} paragraph blocks · index anchors · style = the document's own heading levels</div>
        <div style={{ maxHeight: 360, overflow: "auto", display: "flex", flexDirection: "column", gap: 2 }}>
          {extraction.blocks.map((b) => (
            <div key={b.index} style={{ paddingLeft: b.is_heading ? 0 : 20 }}>
              <span className="faint mono" style={{ display: "inline-block", width: 44 }}>
                {b.index}
              </span>
              {b.is_heading ? <strong>{b.text}</strong> : b.text}
              {b.is_heading ? <span className="tag" style={{ marginLeft: 8 }}>{b.style}</span> : null}
            </div>
          ))}
        </div>
      </div>
    );
  }

  // xlsx
  if (extraction.format === "xlsx") return <XlsxView extraction={extraction} />;
  return null;
}

function XlsxView({ extraction }: { extraction: Extract<DocumentExtraction, { format: "xlsx" }> }) {
  const [sheet, setSheet] = useState(extraction.sheets[0]?.sheet ?? "");
  const active = extraction.sheets.find((s) => s.sheet === sheet) ?? extraction.sheets[0];
  return (
    <div>
      <div className="faint">
        {extraction.sheet_count} sheets · sheet name + row number are the source anchors
      </div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", margin: "var(--space-2) 0" }}>
        {extraction.sheets.map((s) => (
          <button
            key={s.sheet}
            className={`btn btn-sm${s.sheet === active?.sheet ? " btn-primary" : ""}`}
            onClick={() => setSheet(s.sheet)}
          >
            {s.sheet} ({s.row_count})
          </button>
        ))}
      </div>
      {active ? (
        <div className="md-table-wrap" style={{ maxHeight: 360, overflow: "auto" }}>
          <table className="table md-table">
            <tbody>
              {active.rows.map((r) => (
                <tr key={r.row}>
                  <td className="faint mono" style={{ width: 44 }}>{r.row}</td>
                  {r.cells.map((c, i) => (
                    <td key={i}>{c}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}

/** Ask the document_research specialist about this file — a REAL agent turn. */
function AskAboutFile({ file }: { file: StoredFile }) {
  const [question, setQuestion] = useState("");
  const [convoList, setConvoList] = useState<{ id: string; title: string }[] | null>(null);
  const [target, setTarget] = useState("");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState<AgentTurnResponse | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const r = await conversations.list(50, 0);
        if (cancelled) return;
        setConvoList(r.items.map((c) => ({ id: c.id, title: c.title })));
        setTarget((cur) => cur || r.items[0]?.id || "");
      } catch {
        if (!cancelled) setConvoList([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  async function ask() {
    if (!target || !question.trim() || asking) return;
    setAsking(true);
    setError(null);
    setAnswer(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const message =
        `About the uploaded file ${file.file_id} (${file.name}): ${question.trim()}`;
      const result = await ai.agentTurn(target, message, controller.signal);
      setAnswer(result);
      setQuestion("");
    } catch (err) {
      if (!(err instanceof DOMException && err.name === "AbortError")) {
        setError(err instanceof ApiError ? err : null);
      }
    } finally {
      setAsking(false);
      abortRef.current = null;
    }
  }

  return (
    <div style={{ marginTop: "var(--space-4)", borderTop: "1px solid var(--line)", paddingTop: "var(--space-3)" }}>
      <div className="section-title">Ask the document-research specialist</div>
      <p className="faint" style={{ margin: "var(--space-2) 0" }}>
        Runs a real multi-agent turn: the platform's document_research specialist
        extracts the file with its own tools and answers with page/line/sheet
        anchors from the extraction. External routing: the extraction and your
        question go to the platform's <strong>free</strong> models — the same
        disclosure as every AI turn. The answer and its provenance are saved to
        the conversation you pick.
      </p>
      <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap", alignItems: "flex-end" }}>
        <label>
          <span className="faint">Conversation</span>
          <select
            className="input"
            value={target}
            onChange={(e) => setTarget(e.target.value)}
            aria-label="Conversation for the document question"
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
        <label style={{ flex: 1, minWidth: 260 }}>
          <span className="faint">Question about this file</span>
          <input
            className="input"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="e.g. What contract terms are stated, with page numbers?"
            aria-label="Question about the document"
            onKeyDown={(e) => {
              if (e.key === "Enter") void ask();
            }}
          />
        </label>
        <button className="btn btn-primary" onClick={() => void ask()} disabled={!target || !question.trim() || asking}>
          {asking ? "Asking…" : "Ask AI"}
        </button>
        {asking ? (
          <button className="btn" onClick={() => abortRef.current?.abort()}>
            Stop waiting
          </button>
        ) : null}
      </div>
      {error ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <ErrorBanner error={error} />
        </div>
      ) : null}
      {asking ? (
        <p className="faint" style={{ marginTop: "var(--space-2)" }}>
          The specialist is extracting and reading — real tool calls, may take a while.
        </p>
      ) : null}
      {answer ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <AgentTurnCard turn={answer} />
          <p className="faint">Saved to the conversation — reopen it there any time.</p>
        </div>
      ) : null}
    </div>
  );
}

/** Read a local file as base64 (arrayBuffer where available, FileReader otherwise). */
async function fileToBase64(file: File): Promise<string> {
  if (typeof file.arrayBuffer === "function") {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    }
    return btoa(binary);
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result);
      resolve(dataUrl.slice(dataUrl.indexOf(",") + 1));
    };
    reader.onerror = () => reject(reader.error ?? new Error("could not read the file"));
    reader.readAsDataURL(file);
  });
}

/** Zhimski dataset validation for CSV/XLSX uploads. */
function DatasetValidation({ file, localFile }: { file: StoredFile; localFile: File | null }) {
  const [instrument, setInstrument] = useState("");
  const [timeframe, setTimeframe] = useState("");
  const [timezone, setTimezone] = useState("UTC");
  const [volumeUnit, setVolumeUnit] = useState("unknown");
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [unavailable, setUnavailable] = useState<string | null>(null);

  const isXlsx =
    file.mime_type ===
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  const toolName = isXlsx ? "dataset.xlsx" : "dataset.csv";

  async function validate() {
    if (!localFile || running) return;
    setRunning(true);
    setError(null);
    setUnavailable(null);
    setResult(null);
    try {
      const b64 = await fileToBase64(localFile);
      const output = await tools.invoke(toolName, {
        content_base64: b64,
        file_name: file.name.slice(0, 128),
        source_kind: "user-upload",
        timezone,
        volume_unit: volumeUnit,
        ...(instrument.trim() ? { declared_instrument: instrument.trim().toUpperCase() } : {}),
        ...(timeframe.trim() ? { declared_timeframe: timeframe.trim() } : {}),
      });
      setResult(output.output as Record<string, unknown>);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.code === "not_found" || err.code === "tool_unconfigured") {
          setUnavailable(`${err.code}: ${err.message}`);
        } else {
          setError(err);
        }
      } else {
        // Never swallow an unexpected failure silently.
        setError(
          new ApiError({
            status: 0,
            code: "network_error",
            message:
              err instanceof Error
                ? `reading the file failed: ${err.message}`
                : "reading the file failed",
          }),
        );
      }
    } finally {
      setRunning(false);
    }
  }

  return (
    <div style={{ marginTop: "var(--space-4)", borderTop: "1px solid var(--line)", paddingTop: "var(--space-3)" }}>
      <div className="section-title">Validate as OHLCV dataset ({toolName})</div>
      <p className="faint" style={{ margin: "var(--space-2) 0" }}>
        Zhimski's dataset import validates the file into provenance-bearing
        candles (columns, timezone, gaps, precision, volume, classification) —
        and reports rejection details when it is NOT a valid dataset. An
        imported dataset is never treated as live market data.
        {!localFile ? " Re-upload the file in this session to validate it (the platform stores the binary but this validation needs the local bytes)." : ""}
      </p>
      <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap", alignItems: "flex-end" }}>
        <label>
          <span className="faint">Declared instrument</span>
          <input className="input mono" value={instrument} onChange={(e) => setInstrument(e.target.value)} placeholder="e.g. BTCUSDT" aria-label="Dataset instrument" />
        </label>
        <label>
          <span className="faint">Declared timeframe</span>
          <input className="input mono" value={timeframe} onChange={(e) => setTimeframe(e.target.value)} placeholder="e.g. 1h" aria-label="Dataset timeframe" />
        </label>
        <label>
          <span className="faint">Timezone label</span>
          <input className="input mono" value={timezone} onChange={(e) => setTimezone(e.target.value)} aria-label="Dataset timezone" />
        </label>
        <label>
          <span className="faint">Volume unit</span>
          <select className="input" value={volumeUnit} onChange={(e) => setVolumeUnit(e.target.value)} aria-label="Dataset volume unit">
            {["unknown", "units", "lots", "contracts", "shares", "ticks"].map((u) => (
              <option key={u} value={u}>{u}</option>
            ))}
          </select>
        </label>
        <button className="btn" onClick={() => void validate()} disabled={!localFile || running}>
          {running ? "Validating…" : "Validate dataset"}
        </button>
      </div>

      {unavailable ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <UnavailableBanner title={`Dataset validation (${toolName}) not available on this platform build`}>
            The connected build does not register <code>{toolName}</code> ({unavailable}).
            Prerequisite: Zhimski's dataset-import module (branch{" "}
            <code>agent/zhimski-intelligence</code>) integrated by the lead architect.
          </UnavailableBanner>
        </div>
      ) : null}
      {error ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <ErrorBanner error={error} />
        </div>
      ) : null}
      {result ? <DatasetResult result={result} /> : null}
    </div>
  );
}

function DatasetResult({ result }: { result: Record<string, unknown> }) {
  const candleCount = typeof result["candle_count"] === "number" ? result["candle_count"] : null;
  const truncated = typeof result["candles_truncated"] === "string" ? result["candles_truncated"] : null;
  const columns = result["columns"] as Record<string, unknown> | undefined;
  const tz = result["timezone"] as Record<string, unknown> | undefined;
  const gaps = result["gaps"] as Record<string, unknown> | undefined;
  const precision = result["precision"] as Record<string, unknown> | undefined;
  const volume = result["volume"] as Record<string, unknown> | undefined;
  const classification = result["classification"] as Record<string, unknown> | undefined;
  const provenance = result["provenance"] as Record<string, unknown> | undefined;

  return (
    <div style={{ marginTop: "var(--space-3)", display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
      <div className="banner banner-ok" role="status">
        <div className="banner-body">
          <strong>Dataset validated</strong>
          <div>
            {candleCount !== null ? `${candleCount} candles` : ""}
            {truncated ? ` — ${truncated}` : ""}
          </div>
        </div>
      </div>
      <div className="md-table-wrap">
        <table className="table md-table" aria-label="Dataset validation summary">
          <tbody>
            {provenance ? (
              <tr>
                <th scope="row">Provenance</th>
                <td>{Object.entries(provenance).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
            {columns ? (
              <tr>
                <th scope="row">Columns</th>
                <td>{Object.entries(columns).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
            {tz ? (
              <tr>
                <th scope="row">Timezone</th>
                <td>{Object.entries(tz).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
            {gaps ? (
              <tr>
                <th scope="row">Gaps</th>
                <td>{Object.entries(gaps).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
            {precision ? (
              <tr>
                <th scope="row">Precision</th>
                <td>{Object.entries(precision).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
            {volume ? (
              <tr>
                <th scope="row">Volume</th>
                <td>{Object.entries(volume).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
            {classification ? (
              <tr>
                <th scope="row">Classification</th>
                <td>{Object.entries(classification).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
      <p className="faint" style={{ margin: 0 }}>
        Validation only: these candles carry the file's own provenance and are
        never executed against or presented as live market data.
      </p>
    </div>
  );
}
