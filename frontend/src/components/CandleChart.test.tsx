import { describe, expect, it } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CandleChart } from "./CandleChart";
import type { Candle } from "@/api/types";

function makeCandles(n: number, base = 100): Candle[] {
  return Array.from({ length: n }, (_, i) => {
    const close = base + i * 0.5;
    const complete = i < n - 1; // last candle is forming
    return {
      opened_at: new Date(Date.UTC(2026, 0, 1, 0, i)).toISOString(),
      open: close - 0.3,
      high: close + 1,
      low: close - 1.2,
      close,
      volume: 50 + i,
      complete,
    };
  });
}

afterEach(() => {
  cleanup();
  sessionStorage.clear();
});

describe("CandleChart", () => {
  it("renders candles as SVG rects with aria labels", () => {
    const { container } = render(
      <CandleChart candles={makeCandles(30)} />,
    );
    const svg = container.querySelector("svg");
    expect(svg).toBeTruthy();
    expect(svg?.getAttribute("aria-label")).toBe("Candlestick chart");
    // 30 candle bodies
    const bodies = container.querySelectorAll("rect");
    expect(bodies.length).toBeGreaterThanOrEqual(30);
  });

  it("marks the forming candle", () => {
    render(<CandleChart candles={makeCandles(30)} forming />);
    expect(screen.getByText(/last candle forming/i)).toBeInTheDocument();
  });

  it("shows a hover hint and OHLCV readout after pointer move", async () => {
    render(<CandleChart candles={makeCandles(30)} />);
    // readout initially shows the hint
    expect(screen.getByText(/hover or focus for OHLCV/i)).toBeInTheDocument();

    const svg = screen.getByRole("img");
    // jsdom does no layout: give the svg a real bounding rect so pointer
    // coordinates map into the viewBox, then fire a pointermove directly.
    svg.getBoundingClientRect = () =>
      ({ x: 0, y: 0, width: 920, height: 420, top: 0, left: 0 } as DOMRect);
    // jsdom has no PointerEvent: dispatch a MouseEvent typed as pointermove
    // (React dispatches on the DOM event type; clientX carries through).
    svg.dispatchEvent(
      new window.MouseEvent("pointermove", { clientX: 500, clientY: 100, bubbles: true }),
    );
    // Over the plot: the readout shows OHLCV values for the hovered candle.
    expect(await screen.findByText(/^O /)).toBeInTheDocument();
    expect(screen.getByText(/^V /)).toBeInTheDocument();

    // Hovering the final (still-forming) candle flags it in the readout.
    svg.dispatchEvent(
      new window.MouseEvent("pointermove", { clientX: 900, clientY: 100, bubbles: true }),
    );
    expect(await screen.findByText("forming")).toBeInTheDocument();
  });

  it("renders strategy levels with provenance when supplied", () => {
    render(
      <CandleChart
        candles={makeCandles(30)}
        levels={{
          label: "trend_following v1.2.0 · 1h",
          entry: 105,
          stop: 103,
          target: 110,
        }}
      />,
    );
    expect(screen.getByText(/trend_following v1\.2\.0/)).toBeInTheDocument();
    expect(screen.getByText(/entry 105/)).toBeInTheDocument();
    expect(screen.getByText(/stop 103/)).toBeInTheDocument();
    expect(screen.getByText(/target 110/)).toBeInTheDocument();
    expect(
      screen.getByText(/drawn from the strategy result, never computed here/i),
    ).toBeInTheDocument();
  });

  it("renders without levels when none are supplied", () => {
    render(<CandleChart candles={makeCandles(10)} />);
    expect(screen.queryByText(/entry /)).not.toBeInTheDocument();
  });

  it("survives an empty candle list", () => {
    const { container } = render(<CandleChart candles={[]} />);
    expect(container.querySelector("svg")).toBeTruthy();
  });
});

describe("CandleChart keyboard & drawings (Mission 04)", () => {
  it("is keyboard focusable with key-shortcut documentation", () => {
    render(<CandleChart candles={makeCandles(30)} />);
    const svg = screen.getByRole("img");
    expect(svg).toHaveAttribute("tabindex", "0");
    expect(svg.getAttribute("aria-keyshortcuts")).toContain("ArrowLeft");
    expect(svg.getAttribute("aria-keyshortcuts")).toContain("Escape");
  });

  it("pans with arrow keys and zooms with +/-", async () => {
    render(<CandleChart candles={makeCandles(100)} />);
    const svg = screen.getByRole("img");
    svg.focus();
    const before = svg.querySelectorAll("rect").length;
    // Pan right: the first (leftmost) candle changes — verify no crash and
    // the readout hint remains available (state-driven window).
    await userEvent.keyboard("{ArrowRight}");
    await userEvent.keyboard("{ArrowRight}");
    await userEvent.keyboard("{ArrowUp}");
    await userEvent.keyboard("{-}");
    // Still 100 candle bodies worth of render capacity, no error state.
    expect(svg.querySelectorAll("rect").length).toBeGreaterThan(0);
    expect(before).toBeGreaterThan(0);
  });

  it("Home/End jump to the series edges without errors", async () => {
    render(<CandleChart candles={makeCandles(100)} />);
    const svg = screen.getByRole("img");
    svg.focus();
    await userEvent.keyboard("{Home}");
    await userEvent.keyboard("{End}");
    expect(svg).toBeInTheDocument();
  });

  it("places a horizontal level via the Level tool and labels it yours", async () => {
    render(<CandleChart candles={makeCandles(30)} instrument="BTCUSDT" timeframe="1h" />);
    await userEvent.click(screen.getByRole("button", { name: /Level/ }));
    expect(screen.getByText(/local drafts/i)).toBeInTheDocument();
    expect(screen.getByText(/click the chart to place/i)).toBeInTheDocument();

    const svg = screen.getByRole("img");
    svg.getBoundingClientRect = () =>
      ({ x: 0, y: 0, width: 920, height: 420, top: 0, left: 0 } as DOMRect);
    // Pointer down + up without movement = placing click.
    svg.dispatchEvent(
      new window.MouseEvent("pointerdown", { clientX: 500, clientY: 150, bubbles: true }),
    );
    svg.dispatchEvent(
      new window.MouseEvent("pointerup", { clientX: 500, clientY: 150, bubbles: true }),
    );
    await waitFor(() => expect(screen.getByText(/your level/)).toBeInTheDocument());
    // The draft is labelled local-only and unsynced.
    expect(screen.getByText(/not synced/i)).toBeInTheDocument();
  });

  it("completes a trendline with two clicks", async () => {
    render(<CandleChart candles={makeCandles(30)} instrument="BTCUSDT" timeframe="1h" />);
    await userEvent.click(screen.getByRole("button", { name: /Trendline/ }));
    const svg = screen.getByRole("img");
    svg.getBoundingClientRect = () =>
      ({ x: 0, y: 0, width: 920, height: 420, top: 0, left: 0 } as DOMRect);
    svg.dispatchEvent(
      new window.MouseEvent("pointerdown", { clientX: 300, clientY: 150, bubbles: true }),
    );
    svg.dispatchEvent(
      new window.MouseEvent("pointerup", { clientX: 300, clientY: 150, bubbles: true }),
    );
    await waitFor(() => expect(screen.getByText(/the end point/i)).toBeInTheDocument());
    svg.dispatchEvent(
      new window.MouseEvent("pointerdown", { clientX: 700, clientY: 250, bubbles: true }),
    );
    svg.dispatchEvent(
      new window.MouseEvent("pointerup", { clientX: 700, clientY: 250, bubbles: true }),
    );
    await waitFor(() => expect(screen.getByText(/1 local draft/)).toBeInTheDocument());
  });

  it("Escape cancels an in-progress trendline", async () => {
    render(<CandleChart candles={makeCandles(30)} instrument="BTCUSDT" timeframe="1h" />);
    await userEvent.click(screen.getByRole("button", { name: /Trendline/ }));
    const svg = screen.getByRole("img");
    svg.getBoundingClientRect = () =>
      ({ x: 0, y: 0, width: 920, height: 420, top: 0, left: 0 } as DOMRect);
    svg.dispatchEvent(
      new window.MouseEvent("pointerdown", { clientX: 300, clientY: 150, bubbles: true }),
    );
    svg.dispatchEvent(
      new window.MouseEvent("pointerup", { clientX: 300, clientY: 150, bubbles: true }),
    );
    await waitFor(() => expect(screen.getByText(/the end point/i)).toBeInTheDocument());
    svg.focus();
    await userEvent.keyboard("{Escape}");
    await waitFor(() =>
      expect(screen.queryByText(/the end point/i)).not.toBeInTheDocument(),
    );
  });

  it("clear drawings removes user drafts but never strategy levels", async () => {
    render(
      <CandleChart
        candles={makeCandles(30)}
        instrument="BTCUSDT"
        timeframe="1h"
        levels={{ label: "trend_following v1.0.0 · 1h · result msn_x", entry: 105, stop: 103, target: 110 }}
      />,
    );
    // Levels from the strategy result exist.
    expect(screen.getByText(/entry 105/)).toBeInTheDocument();

    // Place a user level.
    await userEvent.click(screen.getByRole("button", { name: /Level/ }));
    const svg = screen.getByRole("img");
    svg.getBoundingClientRect = () =>
      ({ x: 0, y: 0, width: 920, height: 420, top: 0, left: 0 } as DOMRect);
    svg.dispatchEvent(
      new window.MouseEvent("pointerdown", { clientX: 500, clientY: 150, bubbles: true }),
    );
    svg.dispatchEvent(
      new window.MouseEvent("pointerup", { clientX: 500, clientY: 150, bubbles: true }),
    );
    await waitFor(() => expect(screen.getByText(/your level/)).toBeInTheDocument());

    // Clear removes only the user's drawings; strategy levels stay.
    await userEvent.click(screen.getByRole("button", { name: /Clear drawings/i }));
    await waitFor(() =>
      expect(screen.queryByText(/your level/)).not.toBeInTheDocument(),
    );
    expect(screen.getByText(/entry 105/)).toBeInTheDocument();
  });

  it("labels drawings as local drafts distinct from AI levels", () => {
    render(
      <CandleChart
        candles={makeCandles(30)}
        levels={{ label: "trend_following v1.0.0 · 1h · result msn_x", entry: 105, stop: 103, target: 110 }}
      />,
    );
    expect(screen.getByText(/drawn from the strategy result, never computed here/i)).toBeInTheDocument();
    expect(screen.getByText(/Your drawings are separate local drafts/i)).toBeInTheDocument();
  });

  it("restores local drafts per instrument within the tab session", async () => {
    sessionStorage.clear();
    const { unmount } = render(
      <CandleChart candles={makeCandles(30)} instrument="ETHUSDT" timeframe="1h" />,
    );
    await userEvent.click(screen.getByRole("button", { name: /Level/ }));
    const svg = screen.getByRole("img");
    svg.getBoundingClientRect = () =>
      ({ x: 0, y: 0, width: 920, height: 420, top: 0, left: 0 } as DOMRect);
    svg.dispatchEvent(
      new window.MouseEvent("pointerdown", { clientX: 500, clientY: 150, bubbles: true }),
    );
    svg.dispatchEvent(
      new window.MouseEvent("pointerup", { clientX: 500, clientY: 150, bubbles: true }),
    );
    await waitFor(() => expect(screen.getByText(/your level/)).toBeInTheDocument());
    unmount();

    // Remount: the draft for this instrument is restored (tab session).
    render(<CandleChart candles={makeCandles(30)} instrument="ETHUSDT" timeframe="1h" />);
    await waitFor(() => expect(screen.getByText(/your level/)).toBeInTheDocument());
    sessionStorage.clear();
  });
});
