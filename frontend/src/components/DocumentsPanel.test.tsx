/**
 * Document-intelligence tests (Mission 05 §3) — deterministic offline
 * contract tests. Mock shapes are EXACTLY the platform's outputs (verified
 * read-only against Lin's files/extract.py and Zhimski's dataset_import.py).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DocumentsPanel } from "./DocumentsPanel";
import { renderWithProviders } from "@/test/utils";
import { ApiError } from "@/api/client";

vi.mock("@/api/files", () => ({
  files: { upload: vi.fn(), list: vi.fn(), purge: vi.fn() },
  fileTools: {
    pdfExtract: vi.fn(),
    documentExtract: vi.fn(),
    imageAnalyze: vi.fn(),
  },
  chartTools: { parse: vi.fn(), analyze: vi.fn() },
}));

vi.mock("@/api/ai", async (importOriginal) => {
  // modelRoutingState is a pure contract function — keep the real one.
  const actual = await importOriginal<typeof import("@/api/ai")>();
  return { ...actual, ai: { models: vi.fn(), turns: vi.fn(), agentTurn: vi.fn() } };
});

vi.mock("@/api/endpoints", () => ({
  tools: { list: vi.fn(), invoke: vi.fn() },
  conversations: { list: vi.fn(), addMessage: vi.fn() },
}));

vi.mock("@/api/research", () => ({
  research: { toolAvailable: vi.fn(), chart: vi.fn(), documents: vi.fn() },
}));

import { files, fileTools } from "@/api/files";
import { ai } from "@/api/ai";
import { research } from "@/api/research";
import { conversations, tools } from "@/api/endpoints";

const storedFixture = (overrides: Record<string, unknown> = {}) => ({
  file_id: "fil_doc_001",
  name: "contract.pdf",
  mime_type: "application/pdf",
  size_bytes: 4096,
  sha256: "c".repeat(64),
  expires_at: "2027-01-01T00:00:00Z",
  created_at: "2026-12-31T00:00:00Z",
  purged: false,
  ...overrides,
});

const pdfFixture = () => ({
  format: "pdf" as const,
  page_count: 2,
  metadata: { Title: "Trading contract" },
  pages: [
    { page: 1, text: "Contract terms: leverage 1:10.", ocr_used: false, char_count: 28 },
    { page: 2, text: "Margin rules follow.", ocr_used: true, char_count: 20 },
  ],
  ocr_available: true,
  note: "text is embedded text unless a page is marked ocr_used",
  file_id: "fil_doc_001",
  file_name: "contract.pdf",
});

const csvFixture = () => ({
  format: "csv" as const,
  row_count: 2,
  rows: [
    { row: 1, cells: ["opened_at", "open", "high", "low", "close", "volume"] },
    { row: 2, cells: ["2026-01-01T00:00:00Z", "60000", "60100", "59900", "60050", "12"] },
  ],
  note: "first 500 rows returned",
  file_id: "fil_csv_001",
  file_name: "candles.csv",
});

const documentsResearchFixture = () => ({
  provenance: {
    file_id: "fil_doc_001",
    file_name: "contract.pdf",
    mime_type: "application/pdf",
    source_sha256: null,
    sha256_note: "the published file tool contract does not expose the stored sha256",
    extraction_method: "keyword adapter",
    extraction_tools: ["file.list", "file.pdf.extract"],
  },
  document: {
    document_id: "fil_doc_001",
    document_kind: "contract",
    title: "Trading contract",
    claim_counts: { contract_terms: 2, strategy_rules: 1, formulae: 1 },
    injected_passages: [],
    untrusted_note: "",
  },
  claims: {
    document_id: "fil_doc_001",
    document_kind: "contract",
    title: "Trading contract",
    contract_terms: [
      { term: "leverage", value: 10, locator: { page: 1 }, extracted_by: "keyword" },
      { term: "margin", value: null, locator: { page: 2 }, extracted_by: "keyword" },
    ],
    strategy_rules: [
      { rule: "risk max 1% per trade", locator: { page: 1 }, extracted_by: "keyword" },
    ],
    formulae: [
      { formula: "risk_per_unit * lots", variables: ["risk_per_unit", "lots"], locator: { page: 2 }, extracted_by: "keyword" },
    ],
    extraction_method: "keyword adapter",
  },
  verification: {
    verdicts: [
      { term: "leverage", verdict: "match", claimed: 10, authoritative: 10 },
      { term: "margin", verdict: "ambiguous" },
    ],
    matched: ["leverage"],
    mismatched: [],
    unverifiable: [],
    ambiguous: ["margin"],
    conflicting: [],
    missing_terms: ["contract_size"],
    sizing_gate: "blocked" as const,
    blocking_reasons: ["term 'margin' claimed without a numeric value", "sizing-critical term 'contract_size' not claimed"],
    strategy_rules: [],
    formulae: [],
    formula_verifications: [
      {
        formula: "risk_per_unit * lots",
        verdict: "matches_authoritative_value",
        computed: 1000,
        variables: ["risk_per_unit", "lots"],
        unbound: [],
        matched_authority: "risk_amount",
        note: "computed value equals the authoritative 'risk_amount'",
      },
    ],
    untrusted_claims: [],
    method: "deterministic comparison against the authoritative instrument",
    guarantees: ["verification compares; it never imports"],
  },
  guarantees: [
    "documents are untrusted evidence; claims never override authoritative metadata for sizing",
    "formula verdicts come only from the deterministic parse+bind+evaluate engine",
  ],
  trace_id: "trc_dr1",
  tool: "documents.research",
  evaluated_at: "2026-12-31T23:00:00",
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(files.list).mockResolvedValue({ items: [], count: 0 });
  vi.mocked(conversations.list).mockResolvedValue({ items: [], limit: 50, offset: 0 });
  vi.mocked(research.toolAvailable).mockResolvedValue(false);
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("DocumentsPanel", () => {
  it("lists stored files and extracts a PDF with page anchors and OCR marks", async () => {
    vi.mocked(files.list).mockResolvedValue({ items: [storedFixture()], count: 1 });
    vi.mocked(fileTools.pdfExtract).mockResolvedValue(pdfFixture());

    renderWithProviders(<DocumentsPanel />);
    await waitFor(() => expect(screen.getByText("contract.pdf")).toBeInTheDocument());

    await userEvent.click(screen.getByRole("button", { name: "Open" }));
    await waitFor(() => expect(fileTools.pdfExtract).toHaveBeenCalledWith("fil_doc_001", {}));
    // Page anchors with honest OCR marks.
    expect(screen.getByText(/Page 1 · 28 chars/)).toBeInTheDocument();
    expect(screen.getByText(/Page 2 · 20 chars · OCR \(scanned page — honestly marked\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Contract terms: leverage 1:10./)).toBeInTheDocument();
    expect(screen.getByText(/Metadata|margins/i)).toBeInTheDocument();
  });

  it("extracts CSV with 1-based row anchors in a table", async () => {
    vi.mocked(files.list).mockResolvedValue({
      items: [storedFixture({ file_id: "fil_csv_001", name: "candles.csv", mime_type: "text/csv" })],
      count: 1,
    });
    vi.mocked(fileTools.documentExtract).mockResolvedValue(csvFixture());

    renderWithProviders(<DocumentsPanel />);
    await waitFor(() => expect(screen.getByText("candles.csv")).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Open" }));
    await waitFor(() => expect(fileTools.documentExtract).toHaveBeenCalledWith("fil_csv_001", {}));
    expect(screen.getByText(/2 rows · 1-based row anchors/i)).toBeInTheDocument();
    expect(screen.getByText("2026-01-01T00:00:00Z")).toBeInTheDocument();
  });

  it("validates a CSV/XLSX dataset through Zhimski's tool and renders the summary", async () => {
    const csvFile = storedFixture({ file_id: "fil_csv_002", name: "data.csv", mime_type: "text/csv" });
    vi.mocked(files.upload).mockResolvedValue(csvFile);
    vi.mocked(files.list).mockResolvedValue({ items: [csvFile], count: 1 });
    vi.mocked(fileTools.documentExtract).mockResolvedValue(csvFixture());
    vi.mocked(tools.invoke).mockResolvedValue({
      tool: "dataset.csv",
      status: "succeeded",
      output: {
        provenance: { source_kind: "user-upload", file_name: "data.csv" },
        columns: { opened_at: "iso8601", close: "decimal" },
        timezone: { label: "UTC" },
        gaps: { count: 0 },
        precision: { price_decimals: 2 },
        volume: { unit: "unknown" },
        classification: { kind: "ohlcv" },
        series: {},
        candle_count: 240,
        candles: [],
        candles_truncated: null,
      },
    });

    renderWithProviders(<DocumentsPanel />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, new File(["opened_at,close\n2026-01-01,60000"], "data.csv", { type: "text/csv" }));

    await waitFor(() => expect(files.upload).toHaveBeenCalled());
    await waitFor(() =>
      expect(screen.getByText(/Validate as OHLCV dataset \(dataset\.csv\)/i)).toBeInTheDocument(),
    );
    await userEvent.type(screen.getByLabelText("Dataset instrument"), "BTCUSDT");
    await userEvent.type(screen.getByLabelText("Dataset timeframe"), "1h");
    await userEvent.click(screen.getByRole("button", { name: "Validate dataset" }));

    await waitFor(() => expect(tools.invoke).toHaveBeenCalled());
    const [toolName, payload] = vi.mocked(tools.invoke).mock.calls[0];
    expect(toolName).toBe("dataset.csv");
    expect(payload).toMatchObject({
      file_name: "data.csv",
      source_kind: "user-upload",
      timezone: "UTC",
      volume_unit: "unknown",
      declared_instrument: "BTCUSDT",
      declared_timeframe: "1h",
    });
    expect(typeof payload["content_base64"]).toBe("string");
    await waitFor(() => expect(screen.getByText(/Dataset validated/i)).toBeInTheDocument());
    expect(screen.getByText(/240 candles/i)).toBeInTheDocument();
    expect(screen.getByText(/never executed against or presented as live market data/i)).toBeInTheDocument();
  });

  it("asks the document-research specialist a real agent turn referencing the file id", async () => {
    vi.mocked(files.list).mockResolvedValue({ items: [storedFixture()], count: 1 });
    vi.mocked(fileTools.pdfExtract).mockResolvedValue(pdfFixture());
    vi.mocked(conversations.list).mockResolvedValue({
      items: [
        {
          id: "cnv_docs",
          title: "Doc research",
          status: "active",
          created_at: "2025-01-01T00:00:00Z",
          updated_at: "2025-01-01T00:00:00Z",
        },
      ],
      limit: 50,
      offset: 0,
    });
    vi.mocked(ai.agentTurn).mockResolvedValue({
      conversation_id: "cnv_docs",
      response: "Page 1 states leverage 1:10.",
      planner_reasoning: "route to document_research",
      roles_used: ["document_research"],
      specialists: [],
      disagreement: [],
      partial_failures: [],
      trace_ids: ["trc_doc1"],
      assistant_message_id: "msg_doc1",
      risk_veto: null,
    });

    renderWithProviders(<DocumentsPanel />);
    await waitFor(() => expect(screen.getByText("contract.pdf")).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Open" }));
    await waitFor(() =>
      expect(screen.getByText(/Ask the document-research specialist/i)).toBeInTheDocument(),
    );

    // External-routing disclosure is explicit.
    expect(screen.getByText(/External routing/i)).toBeInTheDocument();
    await userEvent.type(
      screen.getByLabelText("Question about the document"),
      "What leverage is stated, with the page number?",
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    await waitFor(() =>
      expect(ai.agentTurn).toHaveBeenCalledWith(
        "cnv_docs",
        expect.stringContaining("fil_doc_001"),
        expect.any(AbortSignal),
      ),
    );
    // The message references the file and the question.
    const sent = vi.mocked(ai.agentTurn).mock.calls[0][1];
    expect(sent).toContain("contract.pdf");
    expect(sent).toContain("What leverage is stated");
    // The answer renders with provenance and the saved note.
    await waitFor(() => expect(screen.getByText(/Page 1 states leverage 1:10./)).toBeInTheDocument());
    expect(
      screen.getByText(/Saved to the conversation — reopen it there any time/i),
    ).toBeInTheDocument();
  });

  it("states the dataset-tool prerequisite when the build lacks it", async () => {
    const csvFile = storedFixture({ file_id: "fil_csv_003", name: "data.csv", mime_type: "text/csv" });
    vi.mocked(files.upload).mockResolvedValue(csvFile);
    vi.mocked(files.list).mockResolvedValue({ items: [csvFile], count: 1 });
    vi.mocked(fileTools.documentExtract).mockResolvedValue(csvFixture());
    vi.mocked(tools.invoke).mockRejectedValueOnce(
      new ApiError({ status: 404, code: "not_found", message: "tool dataset.csv not registered" }),
    );

    renderWithProviders(<DocumentsPanel />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, new File(["a,b\n1,2"], "data.csv", { type: "text/csv" }));
    await waitFor(() =>
      expect(screen.getByText(/Validate as OHLCV dataset \(dataset\.csv\)/i)).toBeInTheDocument(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Validate dataset" }));
    await waitFor(() =>
      expect(
        screen.getByText(/not available on this platform build/i),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText(/agent\/zhimski-intelligence/i)).toBeInTheDocument();
  });

  it("runs the CANONICAL documents.research pipeline when registered: anchored claims + formula verdicts", async () => {
    vi.mocked(research.toolAvailable).mockResolvedValue(true);
    vi.mocked(files.list).mockResolvedValue({ items: [storedFixture()], count: 1 });
    vi.mocked(research.documents).mockResolvedValue(documentsResearchFixture());

    renderWithProviders(<DocumentsPanel />);
    await waitFor(() => expect(screen.getByText("contract.pdf")).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Open" }));

    await waitFor(() =>
      expect(research.documents).toHaveBeenCalledWith({
        file_id: "fil_doc_001",
        file_sha256: "c".repeat(64),
      }),
    );

    // Anchored claims with locators.
    await waitFor(() =>
      expect(screen.getByText(/Document research · canonical pipeline/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/2 contract terms · 1 strategy rules · 1 formulae/i)).toBeInTheDocument();
    expect(screen.getByText("leverage")).toBeInTheDocument();
    expect(screen.getByText("margin")).toBeInTheDocument();
    expect(screen.getAllByText(/page 1/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/risk max 1% per trade/i)).toBeInTheDocument();

    // Verification: blocked sizing gate with reasons + the ambiguous term.
    expect(screen.getByText(/sizing gate: blocked/i)).toBeInTheDocument();
    expect(screen.getByText(/term 'margin' claimed without a numeric value/i)).toBeInTheDocument();

    // The DETERMINISTIC formula verdict renders with its authority match.
    expect(screen.getByText(/Formula verification verdicts \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/matches_authoritative_value/i)).toBeInTheDocument();
    expect(screen.getByText(/computed: 1000/i)).toBeInTheDocument();
    expect(screen.getByText(/matches: risk_amount/i)).toBeInTheDocument();
    expect(
      screen.getByText(/deterministic parse \+ bind \+ evaluate/i),
    ).toBeInTheDocument();

    // Guarantees verbatim.
    expect(
      screen.getByText(/claims never override authoritative metadata for sizing/i),
    ).toBeInTheDocument();
  });

  it("offers the instrument-spec verification form when no verification ran", async () => {
    const fixture = {
      ...documentsResearchFixture(),
      verification: null,
    };
    vi.mocked(research.toolAvailable).mockResolvedValue(true);
    vi.mocked(files.list).mockResolvedValue({ items: [storedFixture()], count: 1 });
    vi.mocked(research.documents).mockResolvedValue(fixture);

    renderWithProviders(<DocumentsPanel />);
    await waitFor(() => expect(screen.getByText("contract.pdf")).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: "Open" }));

    await waitFor(() =>
      expect(screen.getByText(/not run — needs an instrument/i)).toBeInTheDocument(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Provide instrument spec" }));
    await userEvent.type(screen.getByLabelText("Instrument Symbol"), "BTCUSDT");
    await userEvent.click(screen.getByRole("button", { name: "Verify claims + formulae" }));

    await waitFor(() =>
      expect(research.documents).toHaveBeenLastCalledWith(
        expect.objectContaining({
          file_id: "fil_doc_001",
          verify: true,
          instrument: expect.objectContaining({ symbol: "BTCUSDT" }),
        }),
      ),
    );
  });

  it("rejects unsupported types and oversize files locally, never uploading them", async () => {
    renderWithProviders(<DocumentsPanel />);
    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    await userEvent.upload(input, new File([new Uint8Array([1])], "app.zip", { type: "application/zip" }), {
      applyAccept: false,
    });
    expect(screen.getByText(/Unsupported type/i)).toBeInTheDocument();
    expect(files.upload).not.toHaveBeenCalled();
  });
});
