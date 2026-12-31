import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { AgentsPanel } from "./AgentsPanel";

vi.mock("@/api/endpoints", () => ({
  agents: { list: vi.fn() },
}));

import { agents } from "@/api/endpoints";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AgentsPanel", () => {
  beforeEach(() => {
    vi.mocked(agents.list).mockResolvedValue([
      {
        agent_id: "agt_analyst",
        name: "Analyst",
        description: "Deterministic research",
        capabilities: ["math", "strategy"],
        version: "1.0.0",
        status: "operational",
        is_builtin: true,
        execution_count: 42,
        failure_count: 1,
        registered_at: "2026-01-01T00:00:00Z",
        last_heartbeat_at: "2026-01-05T00:00:00Z",
      },
      {
        agent_id: "agt_archivist",
        name: "Archivist",
        description: "Memory recall",
        capabilities: ["memory"],
        version: "1.0.0",
        status: "operational",
        is_builtin: true,
        execution_count: 7,
        failure_count: 0,
        registered_at: "2026-01-01T00:00:00Z",
        last_heartbeat_at: null,
      },
    ]);
  });

  it("renders the real registry with statuses and counters", async () => {
    render(<AgentsPanel />);
    await waitFor(() => expect(screen.getByText("Analyst")).toBeInTheDocument());
    expect(screen.getByText("Archivist")).toBeInTheDocument();
    expect(screen.getByText("42/1")).toBeInTheDocument();
    expect(screen.getByText("7/0")).toBeInTheDocument();
  });

  it("labels the source as polling — never a live stream", () => {
    render(<AgentsPanel />);
    expect(screen.getByText("poll 30s")).toBeInTheDocument();
  });

  it("states these are deterministic engines, not AI personas", () => {
    render(<AgentsPanel />);
    expect(screen.getByText(/not conversational AI personas/i)).toBeInTheDocument();
  });

  it("shows an honest stale state when the registry is unreachable", async () => {
    vi.mocked(agents.list).mockRejectedValue(new Error("down"));
    render(<AgentsPanel />);
    await waitFor(() =>
      expect(screen.getByText(/Status unavailable — showing the last known state/i)).toBeInTheDocument(),
    );
  });

  it("renders an honest empty state when no agents are registered", async () => {
    vi.mocked(agents.list).mockResolvedValue([]);
    render(<AgentsPanel />);
    await waitFor(() => expect(screen.getByText("No agents registered.")).toBeInTheDocument());
  });
});
