/**
 * Chart-screenshot workflow tests (Mission 05 §2) — deterministic offline
 * contract tests against the typed platform contracts. The mocks return
 * EXACTLY the shapes the platform tools emit (verified read-only against
 * Lin's files.py/extract.py and Zhimski's chart_intelligence.py).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ChartIntakePanel } from "./ChartIntake";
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

vi.mock("@/api/endpoints", () => ({
  conversations: { list: vi.fn(), addMessage: vi.fn() },
}));

import { files, fileTools, chartTools } from "@/api/files";
import { conversations } from "@/api/endpoints";

const uploadFixture = () => ({
  file_id: "file_abc123",
  name: "chart.png",
  mime_type: "image/png",
  size_bytes: 2048,
  sha256: "a".repeat(64),
  expires_at: "2026-12-31T23:00:00Z",
  created_at: "2026-12-31T21:00:00Z",
  purged: false,
});

const imageFixture = () => ({
  format: "png",
  width: 1920,
  height: 1080,
  mode: "RGB",
  ocr_text: "BTCUSDT 1h chart with RSI",
  ocr_available: true,
  visual_analysis: null,
  vision_model: null,
  uncertainty_note:
    "Visual analysis unavailable: not requested for this analysis; conclusions above rely on deterministic image facts and verbatim OCR only.",
  routing_disclosure:
    "no external model routing occurred for this request; only local deterministic processing (facts + OCR) ran",
  file_id: "file_abc123",
  file_name: "chart.png",
});

const observationFixture = () => ({
  provenance: {
    source: "screenshot:chart.png",
    captured_at: null,
    image_sha256: "a".repeat(64),
    analysed_at: "2026-12-31T21:05:00",
  },
  image: { format: "png", width: 1920, height: 1080, sha256: "a".repeat(64) },
  ocr: { text_length: 22, engine: "caller-supplied text" },
  instrument_candidates: ["BTCUSDT"],
  timeframe_candidates: ["1h", "1d"],
  price_axis: {
    labels_detected: 3,
    sample: ["60000", "61000", "62000"],
    note: "axis labels seen in OCR text; NO pixel-to-price mapping is performed",
  },
  time_axis: { labels_detected: 1, sample: ["2026-12-31"] },
  chart_type: "candlestick",
  indicators_visible: ["rsi"],
  drawings_levels: [],
  broker_ui_elements: [],
  candle_observations: [],
  needs_confirmation: ["multiple timeframe candidates found: 1h, 1d"],
  unreadable_fields: ["no price axis labels readable - scale unknown"],
  uncertainty: {
    level: "high",
    statement:
      "chart-image analysis is evidence collection with explicit uncertainty: extracted values are OCR/visual estimates with quality flags, never authoritative market data",
  },
  market_data_match: null,
  structure_hypothesis: null,
  evidence: {
    observed_facts: ["instrument candidates seen in text: BTCUSDT"],
    calculations: [],
    interpretations: [],
    hypotheses: [],
  },
  guarantees: ["no trade is ever executed from a screenshot"],
  tool: "chart.parse",
  evaluated_at: "2026-12-31T21:05:01",
});

function pngFile(): File {
  return new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], "chart.png", { type: "image/png" });
}

beforeEach(() => {
  vi.clearAllMocks();
  // jsdom has no blob URLs; the preview only needs a stable fake.
  URL.createObjectURL = vi.fn(() => "blob:mock-url");
  URL.revokeObjectURL = vi.fn();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

async function selectFile() {
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  await userEvent.upload(input, pngFile());
}

describe("ChartIntakePanel", () => {
  it("shows quality guidance before upload and validates the file locally", async () => {
    renderWithProviders(<ChartIntakePanel />);
    expect(screen.getByText(/Prepare the screenshot for a useful analysis/i)).toBeInTheDocument();
    expect(screen.getByText(/cropped axes cannot be read/i)).toBeInTheDocument();

    const input = document.querySelector('input[type="file"]') as HTMLInputElement;
    // applyAccept: false — the file picker's "all files" mode can hand any
    // type to the app; local validation is the guard under test.
    await userEvent.upload(
      input,
      new File([new Uint8Array([1])], "notes.txt", { type: "text/plain" }),
      { applyAccept: false },
    );
    expect(screen.getByText(/Unsupported format/i)).toBeInTheDocument();
    expect(files.upload).not.toHaveBeenCalled();
  });

  it("uploads through the signed intake, then analyzes with local extraction only by default", async () => {
    vi.mocked(files.upload).mockResolvedValue(uploadFixture());
    vi.mocked(fileTools.imageAnalyze).mockResolvedValue(imageFixture());
    vi.mocked(chartTools.parse).mockResolvedValue(observationFixture());

    renderWithProviders(<ChartIntakePanel />);
    await selectFile();
    await userEvent.click(screen.getByRole("button", { name: "Upload to the platform" }));

    await waitFor(() =>
      expect(screen.getByText(/file_abc123/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/sha256/i)).toBeInTheDocument();

    // Vision is OFF by default with the external-routing disclosure.
    const visionToggle = screen.getByRole("checkbox") as HTMLInputElement;
    expect(visionToggle.checked).toBe(false);
    expect(screen.getByText(/External routing/i)).toBeInTheDocument();
    expect(screen.getByText(/free(?!\s*models)/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Analyze \(local extraction first\)/i }));
    await waitFor(() =>
      expect(fileTools.imageAnalyze).toHaveBeenCalledWith("file_abc123", { vision: false }),
    );

    // Ground-truth layer: facts + verbatim OCR.
    await waitFor(() =>
      expect(screen.getByText(/Image facts · ground truth/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/1920×1080/)).toBeInTheDocument();
    expect(screen.getByText(/Verbatim OCR text/i)).toBeInTheDocument();
    // Vision layer states it was not requested.
    expect(screen.getByText(/local extraction only/i)).toBeInTheDocument();
    // Candidate layer with ambiguity preserved.
    expect(screen.getByText(/instrument: BTCUSDT/i)).toBeInTheDocument();
    expect(screen.getByText(/timeframe: 1h, 1d/i)).toBeInTheDocument();
    expect(screen.getByText(/multiple timeframe candidates found/i)).toBeInTheDocument();
    expect(screen.getByText(/Unreadable \/ missing/i)).toBeInTheDocument();
    expect(screen.getByText(/Uncertainty \(high\)/i)).toBeInTheDocument();
    expect(screen.getByText(/no trade is ever executed from a screenshot/i)).toBeInTheDocument();
  });

  it("gates the market-data comparison behind explicit instrument/timeframe confirmation", async () => {
    vi.mocked(files.upload).mockResolvedValue(uploadFixture());
    vi.mocked(fileTools.imageAnalyze).mockResolvedValue(imageFixture());
    const observation = observationFixture();
    vi.mocked(chartTools.parse).mockResolvedValueOnce(observation);
    const matched = {
      ...observation,
      market_data_match: {
        result: "no persisted observations for BTCUSDT/1h",
        detail: "nothing to verify against - estimates remain estimates",
        match: false,
      },
    };
    vi.mocked(chartTools.parse).mockResolvedValueOnce(matched);

    renderWithProviders(<ChartIntakePanel />);
    await selectFile();
    await userEvent.click(screen.getByRole("button", { name: "Upload to the platform" }));
    await waitFor(() => expect(screen.getByText(/file_abc123/i)).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Analyze \(local extraction first\)/i }));
    await waitFor(() =>
      expect(screen.getByText(/Confirm instrument & timeframe/i)).toBeInTheDocument(),
    );

    // The compare button is disabled until both are declared.
    const compare = screen.getByRole("button", { name: /Compare with persisted market data/i });
    expect(compare).toBeDisabled();

    await userEvent.type(screen.getByLabelText("Declared instrument"), "BTCUSDT");
    await userEvent.type(screen.getByLabelText("Declared timeframe"), "1h");
    expect(compare).toBeEnabled();
    await userEvent.click(compare);

    await waitFor(() =>
      expect(chartTools.parse).toHaveBeenLastCalledWith(
        expect.objectContaining({
          declared_instrument: "BTCUSDT",
          declared_timeframe: "1h",
          match_market_data: true,
        }),
      ),
    );
    // The platform's honest "nothing comparable" result is rendered verbatim.
    await waitFor(() =>
      expect(screen.getByText(/no persisted observations for BTCUSDT\/1h/i)).toBeInTheDocument(),
    );
  });

  it("saves the layered analysis to a conversation and states the persistence boundary", async () => {
    vi.mocked(files.upload).mockResolvedValue(uploadFixture());
    vi.mocked(fileTools.imageAnalyze).mockResolvedValue(imageFixture());
    vi.mocked(chartTools.parse).mockResolvedValue(observationFixture());
    vi.mocked(conversations.list).mockResolvedValue({
      items: [
        {
          id: "cnv_a",
          title: "EURUSD research",
          status: "active",
          created_at: "2025-01-01T10:00:00Z",
          updated_at: "2025-01-02T10:00:00Z",
        },
      ],
      limit: 50,
      offset: 0,
    });
    vi.mocked(conversations.addMessage).mockResolvedValue({
      id: "msg_chart_1",
      conversation_id: "cnv_a",
      role: "tool",
      content: "{}",
      metadata: null,
      created_at: "2026-12-31T21:10:00Z",
    });

    renderWithProviders(<ChartIntakePanel />);
    await selectFile();
    await userEvent.click(screen.getByRole("button", { name: "Upload to the platform" }));
    await waitFor(() => expect(screen.getByText(/file_abc123/i)).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Analyze \(local extraction first\)/i }));
    await waitFor(() =>
      expect(screen.getByText(/Confirm instrument & timeframe/i)).toBeInTheDocument(),
    );

    await userEvent.click(screen.getByRole("button", { name: /Save analysis to conversation/i }));
    await waitFor(() => expect(conversations.addMessage).toHaveBeenCalled());

    const [convoId, role, content, metadata] = vi.mocked(conversations.addMessage).mock.calls[0];
    expect(convoId).toBe("cnv_a");
    expect(role).toBe("tool");
    const record = JSON.parse(content as string) as Record<string, unknown>;
    expect(record["kind"]).toBe("chart_analysis");
    expect(record["file"]).toMatchObject({ file_id: "file_abc123", sha256: "a".repeat(64) });
    expect(metadata).toMatchObject({ kind: "chart_analysis", file_id: "file_abc123" });
    expect(screen.getByText(/msg_chart_1/i)).toBeInTheDocument();
    expect(screen.getByText(/Persistence boundary/i)).toBeInTheDocument();
  });

  it("keeps the local file for retry when the upload fails", async () => {
    vi.mocked(files.upload).mockRejectedValueOnce(
      new ApiError({ status: 503, code: "internal_error", message: "intake unavailable" }),
    );
    renderWithProviders(<ChartIntakePanel />);
    await selectFile();
    await userEvent.click(screen.getByRole("button", { name: "Upload to the platform" }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/intake unavailable/i)).toBeInTheDocument();
    // Retry still possible without re-choosing the file.
    expect(screen.getByRole("button", { name: "Upload to the platform" })).toBeInTheDocument();
  });

  it("states the chart-intelligence prerequisite when chart.parse is not registered", async () => {
    vi.mocked(files.upload).mockResolvedValue(uploadFixture());
    vi.mocked(fileTools.imageAnalyze).mockResolvedValue(imageFixture());
    vi.mocked(chartTools.parse).mockRejectedValueOnce(
      new ApiError({ status: 404, code: "not_found", message: "tool chart.parse not registered" }),
    );

    renderWithProviders(<ChartIntakePanel />);
    await selectFile();
    await userEvent.click(screen.getByRole("button", { name: "Upload to the platform" }));
    await waitFor(() => expect(screen.getByText(/file_abc123/i)).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Analyze \(local extraction first\)/i }));

    // The file layer still succeeded and renders honestly.
    await waitFor(() =>
      expect(screen.getByText(/Image facts · ground truth/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/Verbatim OCR text/i)).toBeInTheDocument();
    // The chart layer states its exact prerequisite.
    expect(
      screen.getByText(/Chart-intelligence parse not available on this platform build/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/agent\/zhimski-intelligence/i)).toBeInTheDocument();
    expect(screen.getByText(/tool chart.parse not registered/i)).toBeInTheDocument();
  });
});
