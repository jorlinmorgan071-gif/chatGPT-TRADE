import { describe, expect, it } from "vitest";
import {
  clampWindow,
  formatPrice,
  indexAtX,
  panWindow,
  pinchFactor,
  priceAtY,
  priceScale,
  priceY,
  zoomWindow,
} from "./scale";
import type { Candle } from "@/api/types";

const G = { width: 900, height: 400, paddingLeft: 60, paddingBottom: 40 };

function candle(close: number, complete = true): Candle {
  return {
    opened_at: "2026-01-01T00:00:00Z",
    open: close - 1,
    high: close + 2,
    low: close - 2,
    close,
    volume: 10,
    complete,
  };
}

describe("clampWindow", () => {
  it("clamps to the series bounds", () => {
    expect(clampWindow({ start: -5, end: 50 }, 30)).toEqual({ start: 0, end: 30 });
    expect(clampWindow({ start: 20, end: 99 }, 30)).toEqual({ start: 0, end: 30 });
  });

  it("enforces a minimum visible width", () => {
    const w = clampWindow({ start: 10, end: 11 }, 30);
    expect(w.end - w.start).toBeGreaterThanOrEqual(8);
  });

  it("handles empty series without crashing", () => {
    expect(clampWindow({ start: 0, end: 10 }, 0)).toEqual({ start: 0, end: 0 });
  });
});

describe("zoomWindow", () => {
  it("zooms in around the focus candle", () => {
    const w = { start: 0, end: 100 };
    const z = zoomWindow(w, 100, 0.5, 50);
    expect(z.end - z.start).toBe(50);
    // Focus stays roughly centred.
    expect(z.start).toBeLessThanOrEqual(50);
    expect(z.end).toBeGreaterThanOrEqual(50);
  });

  it("never shrinks below the minimum visible candles", () => {
    const z = zoomWindow({ start: 0, end: 10 }, 10, 0.1, 5);
    expect(z.end - z.start).toBeGreaterThanOrEqual(8);
  });

  it("never exceeds the series length", () => {
    const z = zoomWindow({ start: 0, end: 10 }, 10, 4, 5);
    expect(z.end - z.start).toBeLessThanOrEqual(10);
  });
});

describe("panWindow", () => {
  it("pans and clamps at both edges (width preserved)", () => {
    expect(panWindow({ start: 10, end: 50 }, 100, -20)).toEqual({ start: 0, end: 40 });
    const right = panWindow({ start: 10, end: 50 }, 100, 200);
    expect(right).toEqual({ start: 60, end: 100 });
  });
});

describe("priceScale", () => {
  it("spans wicks with padding", () => {
    const s = priceScale([candle(100), candle(110)]);
    expect(s).not.toBeNull();
    expect(s!.min).toBeLessThan(98);
    expect(s!.max).toBeGreaterThan(112);
  });

  it("returns null for empty input", () => {
    expect(priceScale([])).toBeNull();
  });

  it("invents a small range for flat series", () => {
    const s = priceScale([candle(50), candle(50)]);
    expect(s!.min).toBeLessThan(s!.max);
  });
});

describe("indexAtX", () => {
  it("maps pixels back to candle indices", () => {
    const w = { start: 0, end: 10 };
    expect(indexAtX(G.paddingLeft + 1, w, G)).toBe(0);
    expect(indexAtX(G.width - 1, w, G)).toBe(9);
    expect(indexAtX(0, w, G)).toBeNull();
  });
});

describe("formatPrice", () => {
  it("formats by magnitude", () => {
    expect(formatPrice(65000)).toBe("65000");
    expect(formatPrice(65000.123)).toBe("65000");
    expect(formatPrice(100.5)).toBe("100.50");
    expect(formatPrice(1.0842)).toBe("1.084");
    expect(formatPrice(0.000021)).toBe("0.00002");
  });
});

describe("priceAtY", () => {
  it("inverts priceY round-trip", () => {
    const s = priceScale([candle(100), candle(110)])!;
    const g = { width: 900, height: 400, paddingLeft: 60, paddingBottom: 40 };
    for (const p of [s.min + 1, (s.min + s.max) / 2, s.max - 1]) {
      const y = priceY(p, s, g);
      expect(priceAtY(y, s, g)).toBeCloseTo(p, 6);
    }
  });
});

describe("pinchFactor", () => {
  it("returns the distance ratio, clamped", () => {
    expect(pinchFactor(100, 150)).toBe(1.5); // clamped upper
    expect(pinchFactor(100, 140)).toBe(1.4);
    expect(pinchFactor(200, 100)).toBe(0.67); // clamped lower (0.5)
    expect(pinchFactor(100, 100)).toBe(1);
    expect(pinchFactor(0, 100)).toBe(1); // degenerate guard
  });
});
