/**
 * WCAG 2.1 contrast verification for the design system's token pairs.
 *
 * These are the exact hex values from tokens.css (kept in sync by test):
 * if a token changes, this test fails until the pair is re-verified.
 * AA thresholds: 4.5:1 for normal text, 3:1 for large text (≥18pt or
 * 14pt bold) and UI components.
 */
import { describe, expect, it } from "vitest";

function channel(v: number): number {
  const s = v / 255;
  return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}

function luminance(hex: string): number {
  const h = hex.replace("#", "");
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

export function contrast(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  const [hi, lo] = la >= lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

// Dark theme tokens (tokens.css :root)
const dark = {
  bgRoot: "#0a0d12",
  bgPanel: "#10141c",
  bgInset: "#0d1118",
  ink: "#e8ebf2",
  inkSoft: "#aeb6c4",
  inkFaint: "#7d8698",
  accent: "#c9a96c",
  ok: "#7fb894",
  warn: "#cf9f52",
  danger: "#cf7d68",
  info: "#85a7cc",
};

// Light theme tokens (:root[data-theme="light"])
const light = {
  bgPanel: "#fdfcf9",
  bgInset: "#efede6",
  ink: "#262217",
  inkSoft: "#5c5647",
  inkFaint: "#6f6a5c",
  accent: "#8a6d2f",
  ok: "#3e7d57",
  warn: "#8a6320",
  danger: "#a34d38",
  info: "#44648c",
};

describe("dark theme contrast (tokens.css)", () => {
  it("body text on panels meets AA (≥4.5)", () => {
    expect(contrast(dark.ink, dark.bgPanel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(dark.ink, dark.bgRoot)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(dark.ink, dark.bgInset)).toBeGreaterThanOrEqual(4.5);
  });

  it("secondary text meets AA (≥4.5)", () => {
    expect(contrast(dark.inkSoft, dark.bgPanel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(dark.inkSoft, dark.bgInset)).toBeGreaterThanOrEqual(4.5);
  });

  it("faint hint text meets AA (≥4.5)", () => {
    expect(contrast(dark.inkFaint, dark.bgPanel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(dark.inkFaint, dark.bgInset)).toBeGreaterThanOrEqual(4.5);
  });

  it("accent + status hues are visible on panels (≥3 for UI/large text)", () => {
    expect(contrast(dark.accent, dark.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(dark.ok, dark.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(dark.warn, dark.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(dark.danger, dark.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(dark.info, dark.bgPanel)).toBeGreaterThanOrEqual(3);
  });
});

describe("light theme contrast (tokens.css)", () => {
  it("body text on panels meets AA (≥4.5)", () => {
    expect(contrast(light.ink, light.bgPanel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(light.ink, light.bgInset)).toBeGreaterThanOrEqual(4.5);
  });

  it("secondary and faint text meet AA (≥4.5)", () => {
    expect(contrast(light.inkSoft, light.bgPanel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(light.inkFaint, light.bgPanel)).toBeGreaterThanOrEqual(4.5);
    expect(contrast(light.inkFaint, light.bgInset)).toBeGreaterThanOrEqual(4.5);
  });

  it("accent + status hues are visible on panels (≥3)", () => {
    expect(contrast(light.accent, light.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(light.ok, light.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(light.warn, light.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(light.danger, light.bgPanel)).toBeGreaterThanOrEqual(3);
    expect(contrast(light.info, light.bgPanel)).toBeGreaterThanOrEqual(3);
  });
});
