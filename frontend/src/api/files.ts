/**
 * File-intelligence contracts — typed against the actual platform source,
 * verified read-only before typing (never from report prose):
 *
 * - Lin, branch agent/lin-platform:
 *   api/routes/files.py (upload/list/purge), tools/builtin/files.py
 *   (file.pdf.extract / file.document.extract / file.image.analyze /
 *   file.list) and files/extract.py (every output dict).
 * - Zhimski, branch agent/zhimski-intelligence:
 *   tools/builtin/trading/chart_tools.py (chart.parse / chart.analyze)
 *   and trading/chart_intelligence.py (the observation shape).
 *
 * Honesty rules mirrored from the platform:
 * - OCR values and candle estimates are ESTIMATES with quality flags,
 *   never authoritative market data; ambiguity stays a
 *   needs-confirmation list and is never silently resolved.
 * - Vision output is the model's own observation layer; verbatim OCR text
 *   is the ground-truth layer. The two are rendered separately.
 * - The chart tools are platform TOOLS: when the running platform build
 *   does not register them, the invoke fails and the UI states the
 *   prerequisite instead of fabricating an analysis.
 */
import { apiFetch, apiUpload } from "./client";
import { tools } from "./endpoints";
import type { ToolInvocation } from "./types";

// --------------------------------------------------------------------- //
// Stored files (POST/GET/DELETE /api/v1/files)
// --------------------------------------------------------------------- //

export interface StoredFile {
  file_id: string;
  name: string;
  mime_type: string;
  size_bytes: number;
  sha256: string;
  expires_at: string;
  created_at: string;
  purged: boolean;
}

export const files = {
  /** Signature-validated intake; server enforces its own size/mime limits. */
  upload: (file: File, signal?: AbortSignal) => {
    const form = new FormData();
    form.append("file", file);
    return apiUpload<StoredFile>("/files", form, signal);
  },
  list: () => apiFetch<{ items: StoredFile[]; count: number }>("/files"),
  purge: (fileId: string) =>
    apiFetch<void>(`/files/${encodeURIComponent(fileId)}`, { method: "DELETE" }),
};

// --------------------------------------------------------------------- //
// file.pdf.extract
// --------------------------------------------------------------------- //

export interface PdfPage {
  page: number;
  text: string;
  ocr_used: boolean;
  char_count: number;
}

export interface PdfExtraction {
  format: "pdf";
  page_count: number;
  metadata: Record<string, string>;
  pages: PdfPage[];
  ocr_available: boolean;
  note: string;
  file_id: string;
  file_name: string;
}

// --------------------------------------------------------------------- //
// file.document.extract (discriminated on `format`)
// --------------------------------------------------------------------- //

export interface CsvExtraction {
  format: "csv";
  row_count: number;
  rows: { row: number; cells: string[] }[];
  note: string;
  file_id: string;
  file_name: string;
}

export interface TextExtraction {
  format: "txt" | "markdown";
  line_count: number;
  lines: { line: number; text: string }[];
  note: string;
  file_id: string;
  file_name: string;
}

export interface DocxExtraction {
  format: "docx";
  block_count: number;
  blocks: { index: number; text: string; style: string; is_heading: boolean }[];
  note: string;
  file_id: string;
  file_name: string;
}

export interface XlsxExtraction {
  format: "xlsx";
  sheet_count: number;
  sheets: {
    sheet: string;
    row_count: number;
    rows: { row: number; cells: string[] }[];
  }[];
  note: string;
  file_id: string;
  file_name: string;
}

export type DocumentExtraction =
  | CsvExtraction
  | TextExtraction
  | DocxExtraction
  | XlsxExtraction;

// --------------------------------------------------------------------- //
// file.image.analyze
// --------------------------------------------------------------------- //

export interface ImageAnalysis {
  /** Deterministic image facts (format/dimensions) — ground truth. */
  format: string;
  width: number;
  height: number;
  mode: string;
  /** Verbatim OCR text — ground truth, possibly empty. */
  ocr_text: string;
  ocr_available: boolean;
  /** The vision model's own observations, or null when unavailable. */
  visual_analysis: string | null;
  vision_model: string | null;
  uncertainty_note: string;
  /** Platform-provided external-routing disclosure (Lin 7a33d94): states
   *  plainly whether the image content left local processing, and where. */
  routing_disclosure: string;
  file_id: string;
  file_name: string;
}

// --------------------------------------------------------------------- //
// Zhimski chart.parse / chart.analyze (observation shape)
// --------------------------------------------------------------------- //

export interface ChartObservation {
  provenance: {
    source: string;
    captured_at: string | null;
    image_sha256: string | null;
    analysed_at: string;
  };
  image: {
    format?: string;
    width?: number;
    height?: number;
    sha256?: string;
    [k: string]: unknown;
  } | null;
  ocr: {
    text_length: number;
    engine: string;
  };
  instrument_candidates: string[];
  timeframe_candidates: string[];
  price_axis: {
    labels_detected: number;
    sample: string[];
    note: string;
  };
  time_axis: {
    labels_detected: number;
    sample: string[];
  };
  chart_type: string | null;
  indicators_visible: string[];
  drawings_levels: string[];
  broker_ui_elements: string[];
  candle_observations: {
    origin?: string;
    [k: string]: unknown;
  }[];
  /** Ambiguity the USER must confirm — never silently resolved. */
  needs_confirmation: string[];
  unreadable_fields: string[];
  uncertainty: { level: string; statement: string };
  market_data_match: Record<string, unknown> | null;
  structure_hypothesis: Record<string, unknown> | null;
  evidence: {
    observed_facts: string[];
    calculations: string[];
    interpretations: string[];
    hypotheses: string[];
  };
  guarantees: string[];
  tool: string;
  evaluated_at: string;
}

export interface ChartParseInput {
  source: string;
  captured_at?: string;
  ocr_text?: string;
  declared_instrument?: string;
  declared_timeframe?: string;
  image_sha256?: string;
  match_market_data?: boolean;
  run_structure?: boolean;
}

// --------------------------------------------------------------------- //
// Tool invocations (the platform's generic tool contract)
// --------------------------------------------------------------------- //

/** Unwrap a tool invocation, keeping the platform's own failure envelope. */
function outputOf<T>(invocation: ToolInvocation): T {
  return invocation.output as T;
}

export const fileTools = {
  pdfExtract: (fileId: string, opts: { max_pages?: number; ocr?: boolean } = {}) =>
    tools
      .invoke("file.pdf.extract", {
        file_id: fileId,
        ...(opts.max_pages !== undefined ? { max_pages: opts.max_pages } : {}),
        ...(opts.ocr !== undefined ? { ocr: opts.ocr } : {}),
      })
      .then((inv) => outputOf<PdfExtraction>(inv)),

  documentExtract: (fileId: string, opts: { max_rows?: number } = {}) =>
    tools
      .invoke("file.document.extract", {
        file_id: fileId,
        ...(opts.max_rows !== undefined ? { max_rows: opts.max_rows } : {}),
      })
      .then((inv) => outputOf<DocumentExtraction>(inv)),

  imageAnalyze: (fileId: string, opts: { vision?: boolean } = {}) =>
    tools
      .invoke("file.image.analyze", {
        file_id: fileId,
        ...(opts.vision !== undefined ? { vision: opts.vision } : {}),
      })
      .then((inv) => outputOf<ImageAnalysis>(inv)),
};

export const chartTools = {
  /** Typed contract over caller-supplied OCR text / candle estimates. */
  parse: (input: ChartParseInput) =>
    tools
      .invoke("chart.parse", {
        source: input.source,
        ...(input.captured_at !== undefined ? { captured_at: input.captured_at } : {}),
        ...(input.ocr_text !== undefined ? { ocr_text: input.ocr_text } : {}),
        ...(input.declared_instrument !== undefined
          ? { declared_instrument: input.declared_instrument }
          : {}),
        ...(input.declared_timeframe !== undefined
          ? { declared_timeframe: input.declared_timeframe }
          : {}),
        ...(input.image_sha256 !== undefined ? { image_sha256: input.image_sha256 } : {}),
        ...(input.match_market_data !== undefined
          ? { match_market_data: input.match_market_data }
          : {}),
        ...(input.run_structure !== undefined ? { run_structure: input.run_structure } : {}),
      })
      .then((inv) => outputOf<ChartObservation>(inv)),

  /** Full screenshot pipeline: validation + OCR + the same parse stage. */
  analyze: (input: {
    image_base64: string;
    source: string;
    captured_at?: string;
    declared_instrument?: string;
    declared_timeframe?: string;
    match_market_data?: boolean;
    run_structure?: boolean;
  }) =>
    tools
      .invoke("chart.analyze", {
        image_base64: input.image_base64,
        source: input.source,
        ...(input.captured_at !== undefined ? { captured_at: input.captured_at } : {}),
        ...(input.declared_instrument !== undefined
          ? { declared_instrument: input.declared_instrument }
          : {}),
        ...(input.declared_timeframe !== undefined
          ? { declared_timeframe: input.declared_timeframe }
          : {}),
        ...(input.match_market_data !== undefined
          ? { match_market_data: input.match_market_data }
          : {}),
        ...(input.run_structure !== undefined ? { run_structure: input.run_structure } : {}),
      })
      .then((inv) => outputOf<ChartObservation>(inv)),
};
