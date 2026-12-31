/**
 * Candle chart geometry — pure functions, no DOM. Extracted so zoom/pan,
 * crosshair lookup and price-scale behaviour are unit-testable.
 */

import type { Candle } from "@/api/types";

export interface ChartWindow {
  /** Index of the first visible candle (inclusive). */
  start: number;
  /** Index one past the last visible candle (exclusive). */
  end: number;
}

export interface PriceScale {
  min: number;
  max: number;
  /** Padding fraction applied above/below the visible range. */
  pad: number;
}

export const MIN_VISIBLE = 8;

export function clampWindow(window: ChartWindow, total: number): ChartWindow {
  const width = Math.min(Math.max(window.end - window.start, MIN_VISIBLE), Math.max(total, 1));
  let start = Math.min(Math.max(window.start, 0), Math.max(total - width, 0));
  let end = start + width;
  if (end > total) {
    end = total;
    start = Math.max(0, end - width);
  }
  return { start, end };
}

/** Zoom around a focal candle index; returns a clamped window. */
export function zoomWindow(
  window: ChartWindow,
  total: number,
  factor: number,
  focusIndex: number,
): ChartWindow {
  const width = window.end - window.start;
  const newWidth = Math.round(width * factor);
  if (newWidth === width) return window;
  const anchor = (focusIndex - window.start) / Math.max(width, 1);
  let start = Math.round(focusIndex - anchor * newWidth);
  start = Math.min(Math.max(start, 0), Math.max(total - MIN_VISIBLE, 0));
  return clampWindow({ start, end: start + newWidth }, total);
}

/** Pan by `deltaCandles` (negative = left / earlier candles). */
export function panWindow(window: ChartWindow, total: number, deltaCandles: number): ChartWindow {
  return clampWindow(
    { start: window.start + deltaCandles, end: window.end + deltaCandles },
    total,
  );
}

/** Visible price range with padding; includes wicks and optional overlays. */
export function priceScale(candles: Candle[], pad = 0.08): PriceScale | null {
  if (candles.length === 0) return null;
  let min = Infinity;
  let max = -Infinity;
  for (const c of candles) {
    if (c.low < min) min = c.low;
    if (c.high > max) max = c.high;
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
  if (min === max) {
    // Degenerate (flat) series: invent a tiny visual range around the price.
    const wiggle = Math.abs(min) * 0.001 || 1;
    return { min: min - wiggle, max: max + wiggle, pad };
  }
  const span = max - min;
  return { min: min - span * pad, max: max + span * pad, pad };
}

export interface PixelGeometry {
  width: number;
  height: number;
  paddingLeft: number;
  paddingBottom: number;
  /** Candle slots per pixel row band. */
}

/** Map a candle index to its centre x pixel. */
export function candleX(index: number, window: ChartWindow, g: PixelGeometry): number {
  const count = Math.max(window.end - window.start, 1);
  const plotW = g.width - g.paddingLeft;
  return g.paddingLeft + ((index - window.start + 0.5) / count) * plotW;
}

/** Map a price to its y pixel (inverted axis). */
export function priceY(price: number, scale: PriceScale, g: PixelGeometry): number {
  const plotH = g.height - g.paddingBottom;
  const t = (price - scale.min) / (scale.max - scale.min);
  return plotH - t * plotH;
}

/** Inverse of candleX: which candle slot is under an x pixel. */
export function indexAtX(x: number, window: ChartWindow, g: PixelGeometry): number | null {
  const count = Math.max(window.end - window.start, 1);
  const plotW = g.width - g.paddingLeft;
  if (x < g.paddingLeft || x > g.width) return null;
  const slot = ((x - g.paddingLeft) / plotW) * count;
  const index = Math.floor(slot) + window.start;
  if (index < window.start || index >= window.end) return null;
  return index;
}

/** Human price formatting for an axis, respecting magnitude. */
export function formatPrice(price: number): string {
  const abs = Math.abs(price);
  if (abs >= 10000) return price.toFixed(0);
  if (abs >= 100) return price.toFixed(2);
  if (abs >= 1) return price.toFixed(3);
  return price.toFixed(5);
}

/** Volume scale: max visible volume (for the bottom band). */
export function maxVolume(candles: Candle[]): number {
  return candles.reduce((m, c) => Math.max(m, c.volume), 0);
}

/** Time axis tick indices: roughly `targetTicks` evenly spaced candles. */
export function timeTicks(window: ChartWindow, targetTicks = 5): number[] {
  const count = window.end - window.start;
  if (count <= 0) return [];
  const step = Math.max(1, Math.round(count / targetTicks));
  const ticks: number[] = [];
  for (let i = window.start; i < window.end; i += step) ticks.push(i);
  return ticks;
}

export function formatTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Inverse of priceY: the price at a y pixel. */
export function priceAtY(y: number, scale: PriceScale, g: PixelGeometry): number {
  const plotH = g.height - g.paddingBottom;
  const t = (plotH - y) / plotH;
  return scale.min + t * (scale.max - scale.min);
}

/**
 * Pinch-zoom factor from two pointer-pair distances: the ratio of the
 * current distance to the previous one (>1 = fingers apart = zoom in).
 */
export function pinchFactor(previousDistance: number, currentDistance: number): number {
  if (previousDistance <= 0) return 1;
  const ratio = currentDistance / previousDistance;
  // Clamp so a single noisy sample cannot jump the whole viewport.
  return Math.min(1.5, Math.max(0.67, ratio));
}
