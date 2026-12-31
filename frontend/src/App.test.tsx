/**
 * App-level tests: auth gate, navigation routing and keyboard accessibility
 * of the shell. Rendered through the real App tree (SessionProvider + router).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { clearSessionStorage, seedSession, whoamiFixture } from "@/test/utils";

vi.mock("@/api/endpoints", () => ({
  auth: {
    whoami: vi.fn(),
    revokeSession: vi.fn(),
    listSessions: vi.fn(),
    listApiKeys: vi.fn(),
    revokeApiKey: vi.fn(),
  },
  loginWithApiKey: vi.fn(),
  conversations: { create: vi.fn(), list: vi.fn(), get: vi.fn(), addMessage: vi.fn(), listMessages: vi.fn() },
  missions: { listWorkflows: vi.fn(), run: vi.fn(), list: vi.fn(), get: vi.fn() },
  memories: { search: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), exportAll: vi.fn() },
  tools: { list: vi.fn(), invoke: vi.fn() },
  agents: { list: vi.fn() },
  notifications: { list: vi.fn(), markRead: vi.fn() },
  health: { readiness: vi.fn() },
  market: { quote: vi.fn(), candles: vi.fn(), health: vi.fn() },
  strategy: { catalog: vi.fn() },
  alertRules: { set: vi.fn(), list: vi.fn(), evaluate: vi.fn() },
  missionJobs: { list: vi.fn(), get: vi.fn(), enqueue: vi.fn(), cancel: vi.fn() },
}));

vi.mock("@/api/ai", async (importOriginal) => {
  // modelRoutingState is a pure contract function — keep the real one.
  const actual = await importOriginal<typeof import("@/api/ai")>();
  return { ...actual, ai: { models: vi.fn(), turns: vi.fn(), agentTurn: vi.fn() } };
});

import {
  agents,
  alertRules,
  auth,
  conversations,
  market,
  missionJobs,
  missions,
  notifications,
  strategy,
  tools,
} from "@/api/endpoints";
import { ApiError } from "@/api/client";
import { ai as aiApi } from "@/api/ai";

beforeEach(() => {
  clearSessionStorage();
  vi.clearAllMocks();
  // Deterministic roster: one healthy free model (the deployed default).
  vi.mocked(aiApi.models).mockResolvedValue([
    {
      model_id: "glm-test",
      provider: "zai_cli",
      kind: "zai_cli",
      capabilities: ["reasoning", "tool_calling"],
      free_tier: true,
      context_limit_tokens: 128000,
      source: "live-observed",
      notes: "",
      provider_status: "operational",
      routing_eligible: true,
    },
  ]);
  vi.mocked(aiApi.turns).mockResolvedValue({ items: [], limit: 10, offset: 0 });
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState({}, "", "/");
});

function seedActiveApp() {
  seedSession();
  vi.mocked(auth.whoami).mockResolvedValue(whoamiFixture());
  vi.mocked(auth.listSessions).mockResolvedValue([]);
  vi.mocked(auth.listApiKeys).mockResolvedValue([]);
  vi.mocked(notifications.list).mockResolvedValue({ items: [], limit: 50, offset: 0 });
  vi.mocked(conversations.list).mockResolvedValue({ items: [], limit: 50, offset: 0 });
  vi.mocked(missions.list).mockResolvedValue({ items: [], limit: 5, offset: 0 });
  vi.mocked(tools.list).mockResolvedValue([]);
  vi.mocked(agents.list).mockResolvedValue([]);
  vi.mocked(market.health).mockResolvedValue({
    tool: "market.health",
    status: "succeeded",
    output: {
      provider: "binance",
      status: "operational",
      detail: "provider 'binance' active (REST polling; not a stream)",
      streaming: false,
      polling_only: true,
    },
  });
  vi.mocked(market.candles).mockResolvedValue({
    tool: "market.candles",
    status: "succeeded",
    output: {
      instrument: "BTCUSDT",
      timeframe: "1h",
      provider: "binance",
      candles: [],
      freshness: { count: 0, inserted_count: 0, skipped_count: 0, latest_opened_at: null, latest_complete: null },
    },
  });
  vi.mocked(market.quote).mockRejectedValue(
    new ApiError({ status: 503, code: "tool_unconfigured", message: "not configured" }),
  );
  vi.mocked(alertRules.list).mockResolvedValue({
    tool: "alerts.rules.list",
    status: "succeeded",
    output: { rules: [], count: 0 },
  });
  vi.mocked(missionJobs.list).mockResolvedValue({ items: [], limit: 20, offset: 0 });
  vi.mocked(strategy.catalog).mockResolvedValue({
    tool: "strategy.list",
    status: "succeeded",
    output: { count: 0, strategies: [], note: "" },
  });
}

describe("App routing and auth gate", () => {
  it("shows the login screen when there is no session", async () => {
    render(<App />);
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign in" })).toBeInTheDocument());
    expect(screen.getByLabelText("API key")).toBeInTheDocument();
    // No navigation is rendered before authentication.
    expect(screen.queryByRole("navigation")).not.toBeInTheDocument();
  });

  it("renders the shell and conversation view after the session hydrates", async () => {
    seedActiveApp();
    render(<App />);
    await waitFor(() => expect(screen.getByRole("navigation", { name: "Main navigation" })).toBeInTheDocument());
    expect(await screen.findByText("Conversations")).toBeInTheDocument();
  });

  it("navigates between views via keyboard-accessible nav links", async () => {
    seedActiveApp();
    render(<App />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });

    // Links are real anchors — focusable and activatable by keyboard.
    const memoryLink = screen.getByRole("link", { name: /memory/i });
    expect(nav).toContainElement(memoryLink);
    memoryLink.focus();
    expect(document.activeElement).toBe(memoryLink);
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByText("Your long-term memory store", { exact: false })).toBeTruthy();

    const marketLink = screen.getByRole("link", { name: /market/i });
    marketLink.focus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByText("REST polling · not a stream")).toBeInTheDocument();

    const settingsLink = screen.getByRole("link", { name: /settings/i });
    settingsLink.focus();
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByText("Active sessions")).toBeInTheDocument();
  });

  it("shows the unread-notification badge from the polling endpoint", async () => {
    seedSession();
    vi.mocked(auth.whoami).mockResolvedValue(whoamiFixture());
    vi.mocked(notifications.list).mockResolvedValue({
      items: [
        {
          id: "ntf_1",
          kind: "mission_completed",
          title: "t",
          body: "b",
          data: null,
          read_at: null,
          created_at: "2025-01-01T00:00:00Z",
        },
        {
          id: "ntf_2",
          kind: "mission_completed",
          title: "t2",
          body: "b2",
          data: null,
          read_at: null,
          created_at: "2025-01-01T00:00:00Z",
        },
      ],
      limit: 50,
      offset: 0,
    });
    vi.mocked(conversations.list).mockResolvedValue({ items: [], limit: 50, offset: 0 });
    vi.mocked(strategy.catalog).mockResolvedValue({
      tool: "strategy.list",
      status: "succeeded",
      output: { count: 0, strategies: [], note: "" },
    });
    vi.mocked(agents.list).mockResolvedValue([]);

    render(<App />);
    await waitFor(() =>
      expect(screen.getByLabelText("2 unread notifications")).toBeInTheDocument(),
    );
  });

  it("falls back to the conversation view for unknown routes", async () => {
    seedActiveApp();
    window.history.replaceState({}, "", "/nowhere");
    render(<App />);
    await waitFor(() => expect(screen.getByText("Conversations")).toBeInTheDocument());
  });
});
