import { describe, expect, it } from "vitest";
import { modelRoutingState, type AIModel } from "./ai";

const base: AIModel = {
  model_id: "m",
  provider: "p",
  kind: "zai_cli",
  capabilities: [],
  free_tier: true,
  context_limit_tokens: null,
  source: "docs",
  notes: "",
  provider_status: "operational",
  routing_eligible: true,
};

describe("modelRoutingState — mirrors the backend router's _eligible (Lin 99cf7e1)", () => {
  it("v1.1 governance_state is authoritative", () => {
    expect(modelRoutingState({ ...base, governance_state: "reachable" })).toBe("reachable");
    expect(modelRoutingState({ ...base, governance_state: "degraded" })).toBe("degraded");
    expect(modelRoutingState({ ...base, governance_state: "unavailable" })).toBe("unavailable");
    expect(modelRoutingState({ ...base, governance_state: "unconfigured" })).toBe("unconfigured");
  });

  it("circuit-aware: an operational provider with an open circuit is DEGRADED, not reachable", () => {
    // The key v1.1 behaviour: provider_status alone overclaims. The router
    // skips circuit-open models; so must the UI's eligibility.
    expect(
      modelRoutingState({
        ...base,
        provider_status: "operational",
        governance_state: "degraded",
        circuit_state: "open",
      }),
    ).toBe("degraded");
  });

  it("legacy rosters (no governance fields) fall back to provider_status — never guessed", () => {
    expect(modelRoutingState({ ...base, provider_status: "operational" })).toBe("reachable");
    expect(modelRoutingState({ ...base, provider_status: "unavailable" })).toBe("unavailable");
    expect(modelRoutingState({ ...base, provider_status: "unconfigured" })).toBe("unconfigured");
  });
});
