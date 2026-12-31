import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { EvidenceCard } from "./EvidenceCard";
import type { StrategyDecision } from "@/api/types";

const decision: StrategyDecision = {
  action: "BUY",
  strategy_kind: "trend_following",
  strategy_version: "1.2.0",
  regime_assessment: "trending (HH/HL structure confirmed)",
  entry: 105.5,
  stop: 103.2,
  target: 110.0,
  parameters: { lookback: 20 },
  window: {
    closed_candles: 100,
    first_opened_at: "2026-01-01T00:00:00Z",
    last_opened_at: "2026-01-05T00:00:00Z",
    incomplete_last_excluded: true,
  },
  evidence: {
    observed_facts: ["20 completed candles", "EMA20 above EMA50"],
    calculations: ["risk per unit 2.3 pips"],
    interpretations: ["trend continuation likely"],
    hypotheses: ["momentum persists into next session"],
    missing_inputs: ["volume confirmation absent"],
    conflicting_evidence: ["RSI overbought"],
    evidence_strength: "moderate",
    evidence_strength_reason: "aligned trend evidence, single conflict",
    probability: null,
    probability_note:
      "no calibrated probability is available: no calibration dataset, methodology or out-of-sample validation exists for this strategy; evidence strength is qualitative only",
  },
  limitations: ["candles are caller-supplied"],
  invalidation: "structure breaks below 103.2",
  notes: ["evaluated on closed candles only"],
  deterministic: true,
};

afterEach(() => cleanup());

describe("EvidenceCard", () => {
  it("renders the action with strategy kind and version", () => {
    render(<EvidenceCard decision={decision} />);
    expect(screen.getByText("BUY")).toBeInTheDocument();
    expect(screen.getByText("trend_following")).toBeInTheDocument();
    expect(screen.getByText(/v1\.2\.0/)).toBeInTheDocument();
    expect(screen.getByText("deterministic")).toBeInTheDocument();
  });

  it("separates every evidence class", () => {
    render(<EvidenceCard decision={decision} />);
    expect(screen.getByText("Observed facts")).toBeInTheDocument();
    expect(screen.getByText("Calculations")).toBeInTheDocument();
    expect(screen.getByText("Interpretations")).toBeInTheDocument();
    expect(screen.getByText("Hypotheses")).toBeInTheDocument();
    expect(screen.getByText("Missing inputs")).toBeInTheDocument();
    expect(screen.getByText("Conflicting evidence")).toBeInTheDocument();
    expect(screen.getByText("EMA20 above EMA50")).toBeInTheDocument();
    expect(screen.getByText("RSI overbought")).toBeInTheDocument();
  });

  it("displays the no-calibrated-probability note verbatim — never a percentage", () => {
    render(<EvidenceCard decision={decision} />);
    expect(
      screen.getByText(/no calibrated probability is available/i),
    ).toBeInTheDocument();
    expect(screen.queryByText(/%\s*confidence/i)).not.toBeInTheDocument();
  });

  it("shows entry/stop/target and invalidation", () => {
    render(<EvidenceCard decision={decision} />);
    expect(screen.getByText(/105\.5/)).toBeInTheDocument();
    expect(screen.getAllByText(/103\.2/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/110/)).toBeInTheDocument();
    expect(screen.getByText(/structure breaks below 103\.2/)).toBeInTheDocument();
  });

  it("hides levels for WAIT decisions without inventing any", () => {
    render(
      <EvidenceCard
        decision={{
          ...decision,
          action: "WAIT",
          entry: null,
          stop: null,
          target: null,
        }}
      />,
    );
    expect(screen.queryByText(/entry/)).not.toBeInTheDocument();
  });

  it("renders provenance when supplied", () => {
    render(
      <EvidenceCard
        decision={decision}
        provenance={{
          symbol: "BTCUSDT",
          timeframe: "1h",
          evaluated_at: "2026-01-05T01:00:00Z",
          source: "caller-supplied candles",
          catalog_version: "1.2.0",
        }}
      />,
    );
    expect(screen.getByText(/BTCUSDT/)).toBeInTheDocument();
    expect(screen.getByText(/caller-supplied candles/)).toBeInTheDocument();
    expect(screen.getByText(/catalog v1\.2\.0/)).toBeInTheDocument();
  });
});
