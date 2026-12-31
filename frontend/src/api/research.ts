/**
 * Zhimski's canonical research-workflow contracts — typed from source at
 * origin/agent/zhimski-intelligence @ 25eca0b (research_tools.py,
 * document_evidence.py, formula.py), verified read-only before typing, and
 * re-verified against his Mission 06 update @ 6d2bc18 (vision_consent
 * opt-in on research.chart; documents.research unchanged).
 *
 * Two vertical slices close the chart/document research journeys:
 *
 * - `research.chart` (chart-research-v1): stored image (Lin's file intake,
 *   by file_id) → file.image.analyze THROUGH the registry (nested
 *   permission check; vision is OPT-IN — contract @ 6d2bc18: the image is
 *   sent to the vision model only on explicit `vision_consent`, otherwise
 *   it stays in local deterministic processing; the provider's
 *   routing disclosure is surfaced either way) → typed ChartObservation →
 *   optional market-data comparison → optional deterministic TA over
 *   PERSISTED observations. Four provenance classes are kept strictly
 *   separate: OCR text (verbatim ground truth), vision observations (model
 *   output, hypotheses), caller-confirmed estimates, deterministic values.
 *
 * - `documents.research` (documents pipeline): stored document by file_id
 *   → file.list (mime discovery) → file.pdf.extract /
 *   file.document.extract (nested) → deterministic adapter into typed
 *   anchored claims (contract terms / strategy rules / formulae, each with
 *   a page/sheet/row/line locator) → optional documents.verify comparison
 *   against the authoritative instrument, including DETERMINISTIC FORMULA
 *   VERDICTS (parse + bind + evaluate; never an LLM opinion).
 *
 * Availability: both tools resolve Lin's file tools BY NAME at runtime —
 * they are registered-but-unavailable on builds without the file layer.
 * The UI probes the tool registry and states the prerequisite honestly.
 */
import { tools } from "./endpoints";
import type { ToolInvocation } from "./types";

// --------------------------------------------------------------------- //
// research.chart (chart-research-v1)
// --------------------------------------------------------------------- //

export interface ResearchChartStage {
  stage: string;
  tool: string;
  status: string;
  provenance: Record<string, unknown>;
}

export interface ResearchChartInput {
  file_id: string;
  declared_instrument?: string;
  declared_timeframe?: string;
  /** USER-CONFIRMED candle estimates (still estimates, never data). */
  candles?: Record<string, unknown>[];
  match_market_data?: boolean;
  run_structure?: boolean;
  /** Deterministic TA over PERSISTED observations for the confirmed pair. */
  run_ta?: boolean;
  /** Persisted-candle window for the TA stage (min 24). */
  ta_bars?: number;
  /**
   * EXPLICIT consent to send the image to the file-intelligence layer's
   * vision model (contract @ 6d2bc18: defaults FALSE — without consent the
   * image never leaves local deterministic processing; the provider's
   * routing disclosure is surfaced either way). The UI sets this only from
   * the user's explicit action on the disclosed banner.
   */
  vision_consent?: boolean;
}

export interface ResearchChartResponse {
  workflow: {
    workflow_id: string;
    roles: {
      role: string;
      responsibility: string;
      tools: string[];
      produces: string;
    }[];
    final_answer_must_show: string[];
    hard_rule: string;
  };
  stages: ResearchChartStage[];
  file: {
    file_id: string;
    file_name: string | null;
    format: string | null;
    dimensions: [number | null, number | null];
    note: string;
  };
  ocr: {
    text: string;
    classification: string;
    ocr_available: boolean | null;
  };
  vision_observations: {
    classification: string;
    model: string | null;
    /** The provider's own routing disclosure (verbatim), when vision ran. */
    routing_disclosure?: string | null;
    uncertainty_note: string | null;
    text: string | null;
  };
  // From the ChartObservation contract (everything except `evidence`):
  provenance: {
    source: string;
    captured_at: string | null;
    image_sha256: string | null;
    analysed_at: string;
  };
  instrument_candidates: string[];
  timeframe_candidates: string[];
  price_axis: { labels_detected: number; sample: string[]; note: string };
  time_axis: { labels_detected: number; sample: string[] };
  chart_type: string | null;
  indicators_visible: string[];
  drawings_levels: string[];
  broker_ui_elements: string[];
  candle_observations: { origin?: string }[];
  needs_confirmation: string[];
  unreadable_fields: string[];
  uncertainty: { level: string; statement: string };
  market_data_match: Record<string, unknown> | null;
  structure_hypothesis: Record<string, unknown> | null;
  evidence: {
    observed_facts: string[];
    market_data_facts: string[];
    calculations: string[];
    interpretations: string[];
    hypotheses: string[];
    missing_inputs: string[];
    disagreements: string[];
  };
  deterministic_ta: {
    ran: boolean;
    provenance?: Record<string, unknown>;
    reason?: string;
    structure?: Record<string, unknown>;
    last_close?: number;
    atr_14?: number | null;
    note?: string;
  } | null;
  guarantees: string[];
  requested_by: string;
  trace_id: string;
  tool: string;
  evaluated_at: string;
}

// --------------------------------------------------------------------- //
// documents.research (documents pipeline)
// --------------------------------------------------------------------- //

export interface DocLocator {
  page?: number | null;
  line?: number | null;
  sheet?: string | null;
  row?: number | null;
  [k: string]: unknown;
}

export interface ContractTermClaim {
  term: string;
  value: number | null;
  locator: DocLocator;
  extracted_by: string;
  source_sha256?: string | null;
  untrusted?: boolean;
  [k: string]: unknown;
}

export interface StrategyRuleClaim {
  rule: string;
  locator: DocLocator;
  extracted_by: string;
  source_sha256?: string | null;
  untrusted?: boolean;
  [k: string]: unknown;
}

export interface FormulaClaim {
  formula: string;
  variables: string[];
  locator: DocLocator;
  extracted_by: string;
  source_sha256?: string | null;
  untrusted?: boolean;
}

export interface DocumentClaims {
  document_id: string;
  document_kind: string;
  title: string | null;
  contract_terms: ContractTermClaim[];
  strategy_rules: StrategyRuleClaim[];
  formulae: FormulaClaim[];
  extraction_method: string;
  injected_passages?: string[];
  [k: string]: unknown;
}

export interface TermVerdict {
  term: string;
  verdict: "match" | "mismatch" | "unverifiable" | "ambiguous" | string;
  claimed?: number | null;
  authoritative?: number | null;
  locator?: DocLocator;
  [k: string]: unknown;
}

/** Deterministic formula verdict (trading/formula.py): parse + bind +
 *  evaluate. Never an LLM summary. */
export interface FormulaVerification {
  formula: string;
  verdict:
    | "unparseable"
    | "unverifiable_variables"
    | "computed"
    | "matches_authoritative_value"
    | string;
  computed: number | null;
  variables: string[];
  unbound: string[];
  matched_authority: string | null;
  note: string;
}

export interface DocumentsVerification {
  verdicts: TermVerdict[];
  matched: string[];
  mismatched: string[];
  unverifiable: string[];
  ambiguous: string[];
  conflicting: string[];
  missing_terms: string[];
  sizing_gate: "permitted" | "blocked";
  blocking_reasons: string[];
  strategy_rules: Record<string, unknown>[];
  formulae: Record<string, unknown>[];
  formula_verifications: FormulaVerification[];
  untrusted_claims: string[];
  method: string;
  guarantees: string[];
}

export interface DocumentsResearchInput {
  file_id: string;
  /** Source file hash when known; cited in claim provenance. */
  file_sha256?: string;
  /** Also run the documents.verify comparison (needs an instrument). */
  verify?: boolean;
  instrument?: Record<string, unknown>;
  account_leverage?: number;
  max_pages?: number;
  max_rows?: number;
}

export interface DocumentsResearchResponse {
  provenance: {
    file_id: string;
    file_name: string | null;
    mime_type: string;
    source_sha256: string | null;
    sha256_note: string;
    extraction_method: string;
    extraction_tools: string[];
  };
  document: {
    document_id: string;
    document_kind: string;
    title: string | null;
    claim_counts: Record<string, number>;
    injected_passages: string[];
    untrusted_note: string;
  };
  claims: DocumentClaims;
  verification: DocumentsVerification | null;
  guarantees: string[];
  trace_id: string;
  tool: string;
  evaluated_at: string;
}

// --------------------------------------------------------------------- //
// Invocations
// --------------------------------------------------------------------- //

function outputOf<T>(invocation: ToolInvocation): T {
  return invocation.output as T;
}

export const research = {
  /** Is a tool registered and operational on this build? (Probe.) */
  toolAvailable: async (name: string): Promise<boolean> => {
    const list = await tools.list();
    const tool = list.find((t) => t.name === name);
    return tool?.status === "operational";
  },

  chart: (input: ResearchChartInput) =>
    tools
      .invoke("research.chart", input as unknown as Record<string, unknown>)
      .then((inv) => outputOf<ResearchChartResponse>(inv)),

  documents: (input: DocumentsResearchInput) =>
    tools
      .invoke("documents.research", input as unknown as Record<string, unknown>)
      .then((inv) => outputOf<DocumentsResearchResponse>(inv)),
};
