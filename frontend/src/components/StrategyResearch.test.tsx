import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrategyResearchPanel } from "./StrategyResearch";
import { research } from "@/api/research";
import type { CandlesResult } from "@/api/types";
import {
  clearSessionStorage,
  renderWithProviders,
  seedSession,
} from "@/test/utils";

vi.mock("@/api/endpoints", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/endpoints")>();
  return { ...actual, tools: { list: vi.fn(), invoke: vi.fn() } };
});
vi.mock("@/api/research", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/api/research")>();
  return {
    ...actual,
    research: {
      toolAvailable: vi.fn(),
      strategies: vi.fn(),
      strategy: vi.fn(),
    },
  };
});

import { tools } from "@/api/endpoints";

const candles = (n: number): CandlesResult =>
  ({
    candles: Array.from({ length: n }, (_, i) => ({
      opened_at: `2026-01-01T${String(i % 24).padStart(2, "0")}:00:00`,
      open: 100 + i,
      high: 110 + i,
      low: 90 + i,
      close: 105 + i,
      volume: 12,
      complete: true,
    })),
    provider: "binance",
    freshness: { latest_complete: true },
  }) as unknown as CandlesResult;

const compareFixture = () => ({
  instrument: "BTCUSDT",
  series_regime: "up",
  series_summary: { count: 120 },
  reports: [
    {
      kind: "trend_following",
      catalog_version: "1.2.0",
      sample: {
        candles: 120,
        first_opened_at: "2026-01-01T00:00:00",
        last_opened_at: "2026-01-05T23:00:00",
        oos_folds: 3,
        oos_trades: 18,
        full_sample_trades: 31,
        sufficient_for_ranking: true,
      },
      full_sample: {
        net_pnl_total: 4231.5,
        metrics: {
          trade_count: 31,
          win_rate: 0.55,
          expectancy: 136.5,
          profit_factor: 1.4,
          max_drawdown_absolute: 1200,
          max_drawdown_pct: 9.8,
        },
        drawdown_duration: null,
        exposure: null,
        trade_distribution: null,
      },
      oos_folds_report: [
        { fold: 1, from_index: 0, to_index: 39, regime: "up", trade_count: 7, net_pnl_sum: 812.2, benchmark_buy_hold_pct: 2.1 },
        { fold: 2, from_index: 40, to_index: 79, regime: "up", trade_count: 6, net_pnl_sum: -140.0, benchmark_buy_hold_pct: -0.4 },
        { fold: 3, from_index: 80, to_index: 119, regime: "up", trade_count: 5, net_pnl_sum: 1050.3, benchmark_buy_hold_pct: 1.8 },
      ],
      failing_folds: [2],
      cost_stress: {
        base_costs: { spread: "0.0002" },
        runs: [
          { costs: { spread: "0.0002" }, net_pnl_total: 4231.5, trade_count: 31 },
          { costs: { spread: "0.0006" }, net_pnl_total: 2810.9, trade_count: 31 },
        ],
        sensitivity: {
          note: "net P&L change from cheapest to costliest scenario (descriptive, not optimisation)",
          net_pnl_cheapest: 4231.5,
          net_pnl_costliest: 2810.9,
          delta: -1420.6,
          spread_from: 0.0002,
          spread_to: 0.0006,
        },
      },
      verdict: "sufficient_sample",
    },
    {
      kind: "mean_reversion",
      catalog_version: "1.1.0",
      sample: {
        candles: 120,
        first_opened_at: "2026-01-01T00:00:00",
        last_opened_at: "2026-01-05T23:00:00",
        oos_folds: 3,
        oos_trades: 4,
        full_sample_trades: 9,
        sufficient_for_ranking: false,
      },
      full_sample: {
        net_pnl_total: -310.0,
        metrics: { trade_count: 9, win_rate: 0.33, expectancy: -34.4, profit_factor: 0.7 },
        drawdown_duration: null,
        exposure: null,
        trade_distribution: null,
      },
      oos_folds_report: [
        { fold: 1, from_index: 0, to_index: 39, regime: "up", trade_count: 2, net_pnl_sum: -80.0 },
        { fold: 2, from_index: 40, to_index: 79, regime: "up", trade_count: 1, net_pnl_sum: -60.0 },
        { fold: 3, from_index: 80, to_index: 119, regime: "up", trade_count: 1, net_pnl_sum: -170.0 },
      ],
      failing_folds: [1, 2, 3],
      cost_stress: { base_costs: null, runs: [], sensitivity: null },
      verdict: "insufficient_sample: not ranked - 4 out-of-sample trades is below the minimum 12",
    },
  ],
  oos_ranking: [
    { kind: "trend_following", oos_net_pnl_sum: 1722.5, oos_trades: 18 },
  ],
  ranking_note:
    "descriptive ranking by out-of-sample net P&L among sufficient-sample strategies ONLY; not a recommendation, not a probability",
  method:
    "full-sample backtest + consecutive out-of-sample walk-forward folds (regime-labelled) + descriptive cost stress; deterministic, no parameter fitting",
  limitations: [
    "one instrument/timeframe per call: cross-instrument comparison = multiple calls sharing this schema",
  ],
  guarantees: ["no strategy is ranked below the minimum sample"],
  tool: "research.strategies",
  evaluated_at: "2027-01-01T00:00:00",
});

const workflowFixture = () => ({
  workflow: "strategy-research-v1" as const,
  trace_id: "trc_wf1",
  steps: [
    { step: "data_quality", tool: "ta.ohlcv/validate_candles", trace_id: "trc_wf1:quality", result: {} },
    { step: "regime", tool: "ta.structure", trace_id: "trc_wf1:regime", result: {} },
    { step: "candidates", tool: "strategy.catalog", trace_id: "trc_wf1:candidates", result: {} },
  ],
  data_quality: {
    candles: 120,
    closed_candles: 120,
    volume_valid: true,
    volume_missing: 0,
    regular_spacing: true,
    issues: [],
  },
  regime: { trend_state: "up", volatility_regime: "normal" },
  candidates: ["trend_following", "momentum_breakout"],
  evidence: [
    {
      kind: "trend_following",
      catalog_version: "1.2.0",
      regime_fit: "designed for trending regimes",
      trades: 14,
      sufficient_trades: true,
      expectancy: 88.2,
      profit_factor: 1.3,
      net_pnl_total: 1234.8,
      viable_setup: true,
      tool: "backtest.run",
      trace_id: "trc_wf1:evidence:trend_following",
    },
    {
      kind: "momentum_breakout",
      catalog_version: "1.0.0",
      regime_fit: "breakout continuation",
      trades: 3,
      sufficient_trades: false,
      expectancy: null,
      profit_factor: null,
      net_pnl_total: -45.0,
      viable_setup: false,
      tool: "backtest.run",
      trace_id: "trc_wf1:evidence:momentum_breakout",
    },
  ],
  verdict: {
    action: "setups",
    setup_candidates: ["trend_following"],
    reason: "candidates with sufficient trades and positive expectancy: trend_following",
    note: "WAIT is a valid result: no valid setup means no trade",
  },
  series: { count: 120 },
  guarantees: ["WAIT is a first-class result when no candidate has sufficient evidence"],
  tool: "research.strategy",
  evaluated_at: "2027-01-01T00:00:00",
});

const spec = {
  symbol: "BTCUSDT",
  asset_class: "crypto",
  base: "BTC",
  quote: "USDT",
  contract_size: "1",
  tick_size: "0.01",
  pip_size: "0.01",
  lot_step: "0.00001",
  min_volume: "0.00001",
  max_volume: "1000",
  price_precision: 2,
  volume_precision: 5,
  account_currency: "USDT",
  quote_to_account_rate: null,
};

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("StrategyResearchPanel", () => {
  it("states the honest unavailability when the tools are not registered", async () => {
    vi.mocked(research.toolAvailable).mockResolvedValue(false);
    renderWithProviders(
      <StrategyResearchPanel
        symbol="BTCUSDT"
        timeframe="1h"
        candles={candles(120)}
        spec={spec as never}
        equity="10000"
        riskPct="1"
        onNeedCandles={() => Promise.resolve()}
      />,
    );
    await waitFor(() =>
      expect(screen.getByText(/not registered on this build/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/agent\/zhimski-intelligence/i)).toBeInTheDocument();
    expect(tools.invoke).not.toHaveBeenCalled();
  });

  it("runs the compare workflow and renders tested results, ranking and limitations separately", async () => {
    vi.mocked(research.toolAvailable).mockResolvedValue(true);
    vi.mocked(research.strategies).mockResolvedValue(compareFixture());
    renderWithProviders(
      <StrategyResearchPanel
        symbol="BTCUSDT"
        timeframe="1h"
        candles={candles(120)}
        spec={spec as never}
        equity="10000"
        riskPct="1"
        onNeedCandles={() => Promise.resolve()}
      />,
    );
    await userEvent.click(await screen.findByRole("button", { name: /Compare catalog strategies/i }));

    await waitFor(() =>
      expect(research.strategies).toHaveBeenCalledWith(
        expect.objectContaining({
          // 120 closed candles + full instrument contract + folds.
          instrument: spec,
          folds: 3,
        }),
      ),
    );
    const candleArg = vi.mocked(research.strategies).mock.calls[0][0].candles;
    expect(candleArg.length).toBe(120);

    // Tested results per kind, with the sample-size gate rendered honestly.
    expect(screen.getAllByText(/sufficient sample/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/insufficient sample/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/verdict: insufficient_sample: not ranked/i)).toBeInTheDocument();
    // Regime-labelled folds.
    expect(screen.getAllByText(/fold 1 \(up\)/i).length).toBeGreaterThan(0);
    // The ranking is labelled descriptive, never a recommendation.
    expect(screen.getByText(/not a recommendation, not a probability/i)).toBeInTheDocument();
    // Cost stress labelled descriptive.
    expect(screen.getAllByText(/descriptive, never an optimiser/i).length).toBeGreaterThan(0);
    // Limitations verbatim.
    expect(screen.getByText(/one instrument\/timeframe per call/i)).toBeInTheDocument();
  });

  it("runs the research workflow and renders verdict with WAIT honesty and tested evidence", async () => {
    vi.mocked(research.toolAvailable).mockResolvedValue(true);
    vi.mocked(research.strategy).mockResolvedValue(workflowFixture());
    renderWithProviders(
      <StrategyResearchPanel
        symbol="BTCUSDT"
        timeframe="1h"
        candles={candles(120)}
        spec={spec as never}
        equity="10000"
        riskPct="1"
        onNeedCandles={() => Promise.resolve()}
      />,
    );
    await userEvent.click(await screen.findByRole("button", { name: /Run research workflow/i }));

    await waitFor(() =>
      expect(screen.getByText(/Verdict: setups/i)).toBeInTheDocument(),
    );
    // Tested evidence per candidate, viable/not rendered from the tool.
    expect(screen.getByText(/viable setup \(tested\)/i)).toBeInTheDocument();
    expect(screen.getByText(/not a setup/i)).toBeInTheDocument();
    // WAIT honesty note verbatim.
    expect(screen.getByText(/WAIT is a valid result/i)).toBeInTheDocument();
    // Workflow provenance.
    expect(screen.getByText(/strategy-research-v1/i)).toBeInTheDocument();
    expect(screen.getByText(/ta\.structure/i)).toBeInTheDocument();
  });

  it("refuses to run without the minimum 70 closed candles and says so", async () => {
    vi.mocked(research.toolAvailable).mockResolvedValue(true);
    const onNeedCandles = vi.fn(() => Promise.resolve());
    renderWithProviders(
      <StrategyResearchPanel
        symbol="BTCUSDT"
        timeframe="1h"
        candles={candles(30)}
        spec={spec as never}
        equity="10000"
        riskPct="1"
        onNeedCandles={onNeedCandles}
      />,
    );
    await userEvent.click(await screen.findByRole("button", { name: /Run research workflow/i }));
    // The panel asks the parent to fetch more candles and refuses to call
    // the tool with an insufficient series.
    expect(onNeedCandles).toHaveBeenCalled();
    expect(research.strategy).not.toHaveBeenCalled();
    expect(screen.getByText(/the tools require at least 70/i)).toBeInTheDocument();
  });

  it("surfaces the platform's 422 actionably (server is the authority)", async () => {
    vi.mocked(research.toolAvailable).mockResolvedValue(true);
    const { ApiError } = await import("@/api/client");
    vi.mocked(research.strategies).mockRejectedValue(
      new ApiError({
        status: 422,
        code: "validation_failed",
        message: "candles: too few items (min 70)",
      }),
    );
    renderWithProviders(
      <StrategyResearchPanel
        symbol="BTCUSDT"
        timeframe="1h"
        candles={candles(120)}
        spec={spec as never}
        equity="10000"
        riskPct="1"
        onNeedCandles={() => Promise.resolve()}
      />,
    );
    await userEvent.click(await screen.findByRole("button", { name: /Compare catalog strategies/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/too few items/i);
  });
});
