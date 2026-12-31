import { describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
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

afterEach(() => cleanup());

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
    expect(screen.getByText(/hover for OHLCV/i)).toBeInTheDocument();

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
