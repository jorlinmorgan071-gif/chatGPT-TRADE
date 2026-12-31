/**
 * LiveMarketPanel tests (Mission 05 §4) — the SSE workstation surface:
 * explicit opt-in, transport truth, developing-candle rendering, hidden-tab
 * suspension, honest 404 prerequisite, local-only watchlist drafts.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { LiveMarketPanel } from "./LiveMarketPanel";
import { clearSessionStorage, renderWithProviders, seedSession } from "@/test/utils";

vi.mock("@/api/marketStream", () => ({
  openMarketStream: vi.fn(),
  isQuoteEvent: vi.fn((e: { type: string; bid?: number }) => e.type === "quote" && typeof e.bid === "number"),
  isCandleEvent: vi.fn(
    (e: { type: string; close?: number; opened_at?: string; complete?: boolean }) =>
      e.type === "candle" && typeof e.close === "number" && typeof e.opened_at === "string" && typeof e.complete === "boolean",
  ),
}));

import { openMarketStream } from "@/api/marketStream";

type Handler = {
  onEvent: (e: unknown) => void;
  onStatus: (s: { phase: string; detail: string | null; lastActivityAt: number | null; upstreamConnected: boolean | null }) => void;
};

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  localStorage.removeItem("morgaen.watchlist.draft.v1");
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("LiveMarketPanel", () => {
  it("starts a stream ONLY on explicit user action and renders live quotes/candles with transport truth", async () => {
    let handler: Handler | null = null;
    vi.mocked(openMarketStream).mockImplementation((opts) => {
      handler = opts as unknown as Handler;
      return { close: () => opts.onStatus({ phase: "stopped", detail: "stopped by the user", lastActivityAt: null, upstreamConnected: null }) };
    });

    renderWithProviders(<LiveMarketPanel initialInstrument="BTCUSDT" />);
    expect(openMarketStream).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole("button", { name: "Start live stream" }));
    expect(openMarketStream).toHaveBeenCalledWith(
      expect.objectContaining({ instrument: "BTCUSDT", timeframe: "1m" }),
    );

    // Simulate the platform's live events (exact wire shapes).
    (handler as unknown as Handler).onStatus({
      phase: "live",
      detail: "upstream: websocket-upstream",
      lastActivityAt: Date.now(),
      upstreamConnected: true,
    });
    (handler as unknown as Handler).onEvent({
      type: "quote",
      instrument: "BTCUSDT",
      bid: 60000.5,
      ask: 60001.5,
      timestamp: "2026-12-31T12:00:00",
      transport: "websocket",
    });
    (handler as unknown as Handler).onEvent({
      type: "candle",
      instrument: "BTCUSDT",
      timeframe: "1m",
      opened_at: "2026-12-31T12:00:00",
      open: 60000,
      high: 60010,
      low: 59990,
      close: 60005,
      volume: 12.5,
      complete: false,
      transport: "websocket",
    });

    await waitFor(() => expect(screen.getByText("60000.50")).toBeInTheDocument());
    expect(screen.getByText("60001.50")).toBeInTheDocument(); // ask
    expect(screen.getByText("60001.00")).toBeInTheDocument(); // mid
    expect(screen.getByText("1.00")).toBeInTheDocument(); // spread
    // Developing candle is labelled distinctly.
    expect(screen.getByText("developing (live)")).toBeInTheDocument();
    expect(screen.getByText("1 update")).toBeInTheDocument();
    // Transport truth + upstream state from heartbeats.
    expect(screen.getByText(/Binance WebSocket upstream → platform SSE/i)).toBeInTheDocument();
    expect(screen.getByText(/upstream websocket: connected/i)).toBeInTheDocument();
    expect(screen.getByText("live", { exact: true })).toBeInTheDocument();
    // Quote time normalised to UTC (appears in the quote cell and the
    // candle's opened-at column).
    expect(screen.getAllByText("12:00:00 UTC").length).toBeGreaterThan(0);
  });

  it("marks completed candles and counts updates per opened_at", async () => {
    let handler: Handler | null = null;
    vi.mocked(openMarketStream).mockImplementation((opts) => {
      handler = opts as unknown as Handler;
      return { close: () => undefined };
    });
    renderWithProviders(<LiveMarketPanel initialInstrument="ETHUSDT" />);
    await userEvent.click(screen.getByRole("button", { name: "Start live stream" }));

    const h = handler as unknown as Handler;
    h.onEvent({
      type: "candle",
      instrument: "ETHUSDT",
      timeframe: "1m",
      opened_at: "2026-12-31T12:00:00",
      open: 1,
      high: 2,
      low: 0.5,
      close: 1.5,
      volume: 10,
      complete: false,
      transport: "websocket",
    });
    h.onEvent({
      type: "candle",
      instrument: "ETHUSDT",
      timeframe: "1m",
      opened_at: "2026-12-31T12:00:00",
      open: 1,
      high: 2,
      low: 0.5,
      close: 1.7,
      volume: 12,
      complete: false,
      transport: "websocket",
    });
    h.onEvent({
      type: "candle",
      instrument: "ETHUSDT",
      timeframe: "1m",
      opened_at: "2026-12-31T12:01:00",
      open: 1.7,
      high: 1.8,
      low: 1.6,
      close: 1.75,
      volume: 3,
      complete: true,
      transport: "websocket",
    });

    await waitFor(() => expect(screen.getByText("completed")).toBeInTheDocument());
    // The completed candle reset the update counter for its opened_at.
    expect(screen.getByText("1 update")).toBeInTheDocument();
  });

  it("shows the honest prerequisite when the platform build has no stream endpoint", async () => {
    vi.mocked(openMarketStream).mockImplementation((opts) => {
      // The 404 path: the client reports stopped with the prerequisite.
      setTimeout(() => {
        opts.onStatus({
          phase: "stopped",
          detail:
            "This platform build does not serve /api/v1/market/stream — prerequisite: Eurelia's streaming module (branch agent/eurelia-market) integrated by the lead architect.",
          lastActivityAt: null,
          upstreamConnected: null,
        });
      }, 0);
      return { close: () => undefined };
    });
    renderWithProviders(<LiveMarketPanel initialInstrument="BTCUSDT" />);
    await userEvent.click(screen.getByRole("button", { name: "Start live stream" }));
    await waitFor(() => expect(screen.getByRole("note")).toBeInTheDocument());
    expect(screen.getByText(/does not serve \/api\/v1\/market\/stream/i)).toBeInTheDocument();
    expect(screen.getByText(/agent\/eurelia-market/i)).toBeInTheDocument();
    // The start button is back (stopped, not stuck).
    expect(screen.getByRole("button", { name: "Start live stream" })).toBeInTheDocument();
  });

  it("keeps the watchlist as an explicitly local-only draft", async () => {
    renderWithProviders(<LiveMarketPanel initialInstrument="BTCUSDT" />);
    expect(screen.getByText("local-only draft")).toBeInTheDocument();
    expect(screen.getByText(/platform exposes no watchlist persistence contract/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /Add BTCUSDT · 1m/i }));
    expect(screen.getByText("BTCUSDT · 1m")).toBeInTheDocument();
    // Persisted in LOCAL storage only.
    const stored = JSON.parse(localStorage.getItem("morgaen.watchlist.draft.v1") ?? "[]");
    expect(stored).toEqual([{ instrument: "BTCUSDT", timeframe: "1m" }]);

    // Loading a draft fills the controls; removing it clears storage.
    await userEvent.click(screen.getByRole("button", { name: "Add BTCUSDT · 1m" })); // no duplicate
    expect(JSON.parse(localStorage.getItem("morgaen.watchlist.draft.v1") ?? "[]")).toHaveLength(1);
    await userEvent.selectOptions(screen.getByLabelText("Stream timeframe"), "5m");
    await userEvent.click(screen.getByRole("button", { name: "Remove BTCUSDT 1m from watchlist" }));
    expect(JSON.parse(localStorage.getItem("morgaen.watchlist.draft.v1") ?? "[]")).toHaveLength(0);
  });

  it("stops the stream on unmount (no orphan subscriptions)", async () => {
    const close = vi.fn();
    vi.mocked(openMarketStream).mockImplementation((opts) => {
      setTimeout(
        () =>
          opts.onStatus({
            phase: "live",
            detail: null,
            lastActivityAt: Date.now(),
            upstreamConnected: true,
          }),
        0,
      );
      return { close };
    });
    const { unmount } = renderWithProviders(<LiveMarketPanel initialInstrument="BTCUSDT" />);
    await userEvent.click(screen.getByRole("button", { name: "Start live stream" }));
    await waitFor(() => expect(screen.getByText("live", { exact: true })).toBeInTheDocument());
    unmount();
    expect(close).toHaveBeenCalled();
  });
});
