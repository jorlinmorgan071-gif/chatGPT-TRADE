import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ResearchView } from "./ResearchView";
import {
  clearSessionStorage,
  renderWithProviders,
  seedSession,
  whoamiFixture,
} from "@/test/utils";

vi.mock("@/api/endpoints", () => ({
  auth: {
    whoami: vi.fn(),
    revokeSession: vi.fn(),
    listSessions: vi.fn(),
    listApiKeys: vi.fn(),
    revokeApiKey: vi.fn(),
  },
  loginWithApiKey: vi.fn(),
  conversations: { create: vi.fn(), list: vi.fn(), get: vi.fn(), addMessage: vi.fn(), listMessages: vi.fn() },
  missions: { listWorkflows: vi.fn(), run: vi.fn(), list: vi.fn(), get: vi.fn() },
  memories: { search: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), exportAll: vi.fn() },
  tools: { list: vi.fn(), invoke: vi.fn() },
  agents: { list: vi.fn() },
  notifications: { list: vi.fn(), markRead: vi.fn() },
  health: { readiness: vi.fn() },
  market: { quote: vi.fn(), candles: vi.fn(), health: vi.fn() },
  strategy: { catalog: vi.fn() },
  runStrategyResearch: vi.fn(),
  alertRules: { set: vi.fn(), list: vi.fn(), evaluate: vi.fn() },
  missionJobs: { list: vi.fn(), get: vi.fn(), enqueue: vi.fn(), cancel: vi.fn() },
}));

import { market, runStrategyResearch, strategy } from "@/api/endpoints";
import { ApiError } from "@/api/client";

const CATALOG = {
  tool: "strategy.list",
  status: "succeeded",
  output: {
    count: 2,
    strategies: [
      {
        kind: "trend_following",
        name: "Trend Following",
        version: "1.2.0",
        description: "Follows confirmed trends",
        regime_fit: { up: "designed regime", ranging: "unfit - whipsaw risk" },
        data_requirements: { min_closed_candles: 65, requires_volume: false, indicators: ["EMA(fast)", "EMA(slow)"] },
        parameters: {},
      },
      {
        kind: "mean_reversion",
        name: "Mean Reversion",
        version: "1.1.0",
        description: "Fades extremes in ranges",
        regime_fit: { ranging: "designed regime", up: "unfit" },
        data_requirements: { min_closed_candles: 65, requires_volume: false, indicators: [] },
        parameters: {},
      },
    ],
    note: "strategy choice must respect regime fit",
  },
};

function candles(n: number) {
  return Array.from({ length: n }, (_, i) => ({
    opened_at: new Date(Date.UTC(2026, 0, 1, i)).toISOString(),
    open: 100 + i,
    high: 101 + i,
    low: 99 + i,
    close: 100.5 + i,
    volume: 10 + i,
    complete: i < n - 1,
  }));
}

const MISSION = {
  mission_id: "msn_strat",
  workflow: "strategy_research",
  status: "succeeded",
  trace_id: "trc_s1",
  input: null,
  summary: {
    kind: "trend_following",
    signal: {
      action: "BUY",
      strategy_kind: "trend_following",
      strategy_version: "1.2.0",
      regime_assessment: "trending",
      entry: 120.5,
      stop: 118.2,
      target: 125.0,
      parameters: {},
      window: {
        closed_candles: 99,
        first_opened_at: "2026-01-01T00:00:00Z",
        last_opened_at: "2026-01-05T00:00:00Z",
        incomplete_last_excluded: true,
      },
      evidence: {
        observed_facts: ["EMA20 above EMA50"],
        calculations: [],
        interpretations: ["trend continuation"],
        hypotheses: [],
        missing_inputs: [],
        conflicting_evidence: [],
        evidence_strength: "moderate",
        evidence_strength_reason: "aligned evidence",
        probability: null,
        probability_note:
          "no calibrated probability is available: evidence strength is qualitative only",
      },
      limitations: ["candles are caller-supplied"],
      invalidation: "break below stop",
      notes: [],
      deterministic: true,
    },
    deterministic_consistency: true,
    backtest: {
      trade_count: 4,
      rejected_orders: 1,
      final_equity: 10450,
      initial_equity: 10000,
      metrics: { win_rate_pct: 55 },
      benchmark_buy_hold_pct: 3.2,
      catalog_version: "1.2.0",
    },
    task_failures: [],
    limitations: [
      "candles are caller-supplied; the mission does not attest their liveness",
    ],
    completed_at: "2026-01-05T01:00:00Z",
  },
  error_count: 0,
  created_at: "2026-01-05T01:00:00Z",
  finished_at: "2026-01-05T01:00:01Z",
  tasks: [],
};

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
  vi.mocked(authWhoami).mockResolvedValue(whoamiFixture());
  vi.mocked(strategy.catalog).mockResolvedValue(CATALOG);
  vi.mocked(market.candles).mockResolvedValue({
    tool: "market.candles",
    status: "succeeded",
    output: {
      instrument: "BTCUSDT",
      timeframe: "1h",
      provider: "binance",
      candles: candles(100),
      freshness: {
        count: 100,
        inserted_count: 100,
        skipped_count: 0,
        latest_opened_at: "2026-01-05T00:00:00Z",
        latest_complete: false,
      },
    },
  });
});

import { auth } from "@/api/endpoints";
const authWhoami = auth.whoami;

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("ResearchView", () => {
  it("loads the real strategy catalog and shows regime fit", async () => {
    renderWithProviders(<ResearchView />);
    await waitFor(() =>
      expect(screen.getByText(/Trend Following \(trend_following\)/)).toBeInTheDocument(),
    );
    expect(screen.getByText(/regime fit: up \(designed regime\)/)).toBeInTheDocument();
    expect(screen.getByText(/requires ≥65 closed candles/)).toBeInTheDocument();
  });

  it("fetches real candles and runs the strategy_research mission", async () => {
    vi.mocked(runStrategyResearch).mockResolvedValue(MISSION as never);
    renderWithProviders(<ResearchView />);
    await waitFor(() => expect(screen.getByText("Fetch candles")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Fetch candles"));
    await waitFor(() =>
      expect(screen.getByText(/Loaded 100 real candles/)).toBeInTheDocument(),
    );

    await userEvent.click(screen.getByText("Run research"));

    await waitFor(() => expect(runStrategyResearch).toHaveBeenCalled());
    const input = vi.mocked(runStrategyResearch).mock.calls[0][0];
    expect(input.kind).toBe("trend_following");
    // Only completed candles are sent; the forming one is excluded.
    expect(input.candles.length).toBe(99);
    expect(input.candles.every((c: { complete: boolean }) => c.complete)).toBe(true);
    expect(input.instrument.symbol).toBe("BTCUSDT");
    expect(input.cross_check).toBe(true);

    // The evidence card renders the real result.
    await waitFor(() => expect(screen.getByText("BUY")).toBeInTheDocument());
    expect(screen.getByText(/no calibrated probability is available/i)).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument(); // trades
    expect(screen.getByText(/\+4\.50%/)).toBeInTheDocument(); // return
    expect(screen.getByText(/Backtest \(same deterministic engine\)/)).toBeInTheDocument();
  });

  it("draws the strategy's own levels on the chart with provenance", async () => {
    vi.mocked(runStrategyResearch).mockResolvedValue(MISSION as never);
    renderWithProviders(<ResearchView />);
    await waitFor(() => expect(screen.getByText("Fetch candles")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Fetch candles"));
    await waitFor(() => expect(screen.getByText("Run research")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Run research"));
    await waitFor(() => expect(screen.getByText("BUY")).toBeInTheDocument());
    expect(screen.getByText(/entry 120\.5/)).toBeInTheDocument();
    expect(screen.getByText(/trend_following v1\.2\.0 · 1h/)).toBeInTheDocument();
  });

  it("surfaces candle-fetch failures honestly (no fake analysis)", async () => {
    vi.mocked(market.candles).mockRejectedValue(
      new ApiError({
        status: 503,
        code: "tool_unconfigured",
        message: "market data provider not configured",
        traceId: "req_r1",
      }),
    );
    renderWithProviders(<ResearchView />);
    await waitFor(() => expect(screen.getByText("Fetch candles")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Fetch candles"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/not connected on the server yet/)).toBeInTheDocument();
    expect(runStrategyResearch).not.toHaveBeenCalled();
  });

  it("keeps the analysis-only boundary explicit", async () => {
    renderWithProviders(<ResearchView />);
    await waitFor(() =>
      expect(screen.getByText(/analysis only/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/Paper practice is a separate/i)).toBeInTheDocument();
  });

  it("shows the caller-supplied instrument contract only when requested", async () => {
    renderWithProviders(<ResearchView />);
    await waitFor(() => expect(screen.getByText("Show instrument contract")).toBeInTheDocument());
    expect(screen.queryByLabelText("Contract size")).not.toBeInTheDocument();
    await userEvent.click(screen.getByText("Show instrument contract"));
    expect(screen.getByLabelText("Contract size")).toBeInTheDocument();
    expect(screen.getByLabelText("Tick size")).toBeInTheDocument();
  });
});

describe("ResearchView honest unavailable states (Mission 04 §2-§3)", () => {
  it("states chart analysis unavailability with the exact prerequisite", async () => {
    renderWithProviders(<ResearchView />);
    await waitFor(() =>
      expect(screen.getByText("Chart analysis not connected")).toBeInTheDocument(),
    );
    expect(screen.getByText(/no upload or vision endpoint/i)).toBeInTheDocument();
    expect(screen.getByText(/not uploaded/i)).toBeInTheDocument();
  });

  it("lists the real quality-warning categories as preparation guidance", async () => {
    renderWithProviders(<ResearchView />);
    await waitFor(() =>
      expect(screen.getByText(/How to prepare a screenshot/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/cropped axes cannot be read/i)).toBeInTheDocument();
    expect(screen.getByText(/symbol and timeframe visible/i)).toBeInTheDocument();
    expect(screen.getAllByText(/too few candles|not analysable/i).length).toBeGreaterThan(0);
  });

  it("states document reading unavailability without any upload UI", async () => {
    renderWithProviders(<ResearchView />);
    await waitFor(() =>
      expect(screen.getByText("Document reading is not available")).toBeInTheDocument(),
    );
    expect(screen.getByText(/no document-processing contracts/i)).toBeInTheDocument();
    expect(screen.getByText(/never uploaded or routed/i)).toBeInTheDocument();
    // No file input for documents exists (only the chart screenshot one).
    const fileInputs = document.querySelectorAll('input[type="file"]');
    expect(fileInputs.length).toBe(1); // chart screenshot only
  });
});
