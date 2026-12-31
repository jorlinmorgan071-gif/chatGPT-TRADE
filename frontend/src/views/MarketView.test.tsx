import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MarketView } from "./MarketView";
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
  alertRules: { set: vi.fn(), list: vi.fn(), evaluate: vi.fn() },
  missionJobs: { list: vi.fn(), get: vi.fn(), enqueue: vi.fn(), cancel: vi.fn() },
}));

import { alertRules, auth, market } from "@/api/endpoints";
import { ApiError } from "@/api/client";

function candleSeries(n: number) {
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

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
  vi.mocked(auth.whoami).mockResolvedValue(whoamiFixture());
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

function seedOperational() {
  vi.mocked(market.health).mockResolvedValue({
    tool: "market.health",
    status: "succeeded",
    output: {
      provider: "binance",
      status: "operational",
      detail: "provider 'binance' active (REST polling; not a stream)",
      streaming: false,
      polling_only: true,
      state: "operational",
      consecutive_failures: 0,
      clock_drift_seconds: 0.1,
    },
  });
  vi.mocked(market.candles).mockResolvedValue({
    tool: "market.candles",
    status: "succeeded",
    output: {
      instrument: "BTCUSDT",
      timeframe: "1h",
      provider: "binance",
      candles: candleSeries(40),
      freshness: {
        count: 40,
        inserted_count: 40,
        skipped_count: 0,
        latest_opened_at: "2026-01-02T16:00:00Z",
        latest_complete: false,
      },
    },
  });
  vi.mocked(market.quote).mockResolvedValue({
    tool: "market.quote",
    status: "succeeded",
    output: {
      instrument: "BTCUSDT",
      bid: 60000.1,
      ask: 60000.3,
      mid: 60000.2,
      timestamp: "2026-01-02T16:00:01Z",
      provider: "binance",
      quality: "real_time",
      inserted: true,
    },
  });
  vi.mocked(alertRules.list).mockResolvedValue({
    tool: "alerts.rules.list",
    status: "succeeded",
    output: { rules: [], count: 0 },
  });
}

describe("MarketView", () => {
  it("renders the provider health bar honestly (REST polling, not a stream)", async () => {
    seedOperational();
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText("binance")).toBeInTheDocument());
    expect(screen.getByText(/REST polling; not a stream/)).toBeInTheDocument();
    expect(screen.getByText("REST polling · not a stream")).toBeInTheDocument();
    expect(screen.getByText(/clock drift 0\.10s/)).toBeInTheDocument();
  });

  it("renders the real candle chart with forming-candle marker", async () => {
    seedOperational();
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText(/40 candles/)).toBeInTheDocument());
    expect(screen.getByText(/last candle forming/i)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /candlestick chart/i })).toBeInTheDocument();
    // The candle request used backend-accepted parameters.
    expect(market.candles).toHaveBeenCalledWith("BTCUSDT", "1h", 200);
  });

  it("renders bid/ask/mid/spread from the real quote", async () => {
    seedOperational();
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText("60000.1")).toBeInTheDocument());
    expect(screen.getByText("60000.3")).toBeInTheDocument();
    expect(screen.getByText("60000.2")).toBeInTheDocument();
    expect(screen.getByText("spread", { exact: false })).toBeInTheDocument();
  });

  it("shows the provider's honest unconfigured state without fake data", async () => {
    vi.mocked(market.health).mockResolvedValue({
      tool: "market.health",
      status: "succeeded",
      output: {
        provider: null,
        status: "unconfigured",
        detail: "no provider configured (MONEYPULATOR_MARKET_DATA_PROVIDER is empty)",
        streaming: false,
        polling_only: true,
      },
    });
    vi.mocked(market.candles).mockRejectedValue(
      new ApiError({
        status: 503,
        code: "tool_unconfigured",
        message: "market data provider not configured",
        details: { status: "unconfigured" },
        traceId: "req_m1",
      }),
    );
    vi.mocked(market.quote).mockRejectedValue(
      new ApiError({ status: 503, code: "tool_unconfigured", message: "not configured" }),
    );
    vi.mocked(alertRules.list).mockResolvedValue({
      tool: "alerts.rules.list",
      status: "succeeded",
      output: { rules: [], count: 0 },
    });
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText("Market data not connected")).toBeInTheDocument());
    expect(screen.getByText(/no provider configured/i)).toBeInTheDocument();
    expect(screen.getByText("unconfigured")).toBeInTheDocument();
  });

  it("creates an alert rule through the real tool after validation", async () => {
    seedOperational();
    vi.mocked(alertRules.set).mockResolvedValue({
      tool: "alerts.rule.set",
      status: "succeeded",
      output: {
        id: "alr_1",
        instrument: "BTCUSDT",
        kind: "price_above",
        threshold: 60000,
        window_minutes: 60,
        cooldown_seconds: 300,
        status: "active",
        last_triggered_at: null,
        last_value: null,
      },
    });
    vi.mocked(alertRules.list)
      .mockResolvedValueOnce({
        tool: "alerts.rules.list",
        status: "succeeded",
        output: { rules: [], count: 0 },
      })
      .mockResolvedValueOnce({
        tool: "alerts.rules.list",
        status: "succeeded",
        output: {
          rules: [
            {
              id: "alr_1",
              instrument: "BTCUSDT",
              kind: "price_above",
              threshold: 60000,
              window_minutes: 60,
              cooldown_seconds: 300,
              status: "active",
              last_triggered_at: null,
              last_value: 60000.2,
            },
          ],
          count: 1,
        },
      });
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText("No alert rules")).toBeInTheDocument());

    await userEvent.type(screen.getByLabelText("Threshold"), "60000");
    await userEvent.click(screen.getByText("Create rule"));

    await waitFor(() =>
      expect(alertRules.set).toHaveBeenCalledWith({
        instrument: "BTCUSDT",
        kind: "price_above",
        threshold: 60000,
      }),
    );
    await waitFor(() => expect(screen.getAllByText(/above/i).length).toBeGreaterThanOrEqual(2));
    expect(screen.getAllByText(/60000/).length).toBeGreaterThan(0);
  });

  it("runs an alert evaluation and reports the real result", async () => {
    seedOperational();
    vi.mocked(alertRules.evaluate).mockResolvedValue({
      tool: "alerts.evaluate",
      status: "succeeded",
      output: { evaluated: 1, triggered: 1, results: [] },
    });
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText("Evaluate now")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Evaluate now"));
    await waitFor(() =>
      expect(screen.getByText(/Evaluated 1 active rule/)).toBeInTheDocument(),
    );
    expect(screen.getByText(/1 triggered/)).toBeInTheDocument();
  });

  it("surfaces candle fetch failures with the server's message and trace id", async () => {
    seedOperational();
    vi.mocked(market.candles).mockRejectedValue(
      new ApiError({
        status: 500,
        code: "tool_execution_failed",
        message: "provider request failed",
        traceId: "req_c1",
      }),
    );
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/provider request failed/)).toBeInTheDocument();
    expect(screen.getByText(/trace req_c1/)).toBeInTheDocument();
  });
});

describe("MarketView battery-aware polling", () => {
  it("shows an honest paused chip when the tab is hidden", async () => {
    seedOperational();
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    renderWithProviders(<MarketView />);
    await waitFor(() =>
      expect(screen.getByText(/polling paused \(tab hidden\)/i)).toBeInTheDocument(),
    );
    vi.restoreAllMocks();
  });

  it("shows no paused chip while visible", async () => {
    seedOperational();
    vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
    renderWithProviders(<MarketView />);
    await waitFor(() => expect(screen.getByText("binance")).toBeInTheDocument());
    expect(screen.queryByText(/polling paused/i)).not.toBeInTheDocument();
    vi.restoreAllMocks();
  });
});
