import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PaperView } from "./PaperView";
import {
  clearSessionStorage,
  renderWithProviders,
  seedSession,
  whoamiFixture,
} from "@/test/utils";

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
  paper: {
    createAccount: vi.fn(),
    listAccounts: vi.fn(),
    listOrders: vi.fn(),
    listPositions: vi.fn(),
    getRiskLimits: vi.fn(),
    setRiskLimits: vi.fn(),
    emergencyStop: vi.fn(),
  },
  demoMissions: {
    create: vi.fn(),
    get: vi.fn(),
    list: vi.fn(),
    pause: vi.fn(),
    resume: vi.fn(),
    cancel: vi.fn(),
    tick: vi.fn(),
  },
}));

import { auth, demoMissions, paper } from "@/api/endpoints";
import { ApiError } from "@/api/client";

const ACCOUNT = {
  id: "dac_1",
  label: "trend practice",
  currency: "USD",
  starting_balance: 10000,
  current_balance: 10000,
  status: "active",
  created_at: "2026-01-01T10:00:00Z",
  ledger: "local simulated ledger",
  execution: "no demo broker adapter configured (MONEYPULATOR_DEMO_BROKER)",
};

const MISSION = {
  id: "dmi_1",
  name: "BTC trend practice",
  demo_account_id: "dac_1",
  strategy: { name: "trend_following", version: "", engine_available: false },
  config: { instrument: "BTCUSDT" },
  state: "paused",
  state_reason:
    "strategy engine 'trend_following' is not registered (Zhimski integration pending); mission stays paused",
  started_at: null,
  ended_at: null,
  last_tick_at: null,
  execution_gate: {
    broker: "no demo broker adapter configured (MONEYPULATOR_DEMO_BROKER)",
    scheduler:
      "none: missions advance only when explicitly driven (tick/resume); no background scheduler exists",
  },
  created_at: "2026-01-01T10:05:00Z",
};

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
  vi.mocked(auth.whoami).mockResolvedValue(whoamiFixture());
  vi.mocked(paper.listAccounts).mockResolvedValue({
    tool: "demo.account.list",
    status: "succeeded",
    output: { accounts: [ACCOUNT], count: 1 },
  });
  vi.mocked(demoMissions.list).mockResolvedValue({
    tool: "demo.mission.list",
    status: "succeeded",
    output: { missions: [MISSION], count: 1 },
  });
  vi.mocked(paper.getRiskLimits).mockResolvedValue({
    tool: "risk.limits.get",
    status: "succeeded",
    output: { max_risk_per_trade_pct: 1, max_open_positions: 5 },
  });
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("PaperView", () => {
  it("labels everything SIMULATED · PAPER and states the broker truth", async () => {
    renderWithProviders(<PaperView />);
    // Wait for the honest execution gate to load from the platform.
    await waitFor(() =>
      expect(screen.getAllByText(/no demo broker adapter configured/i).length).toBeGreaterThan(0),
    );
    // SIMULATED badges on the page heading and both sections
    expect(screen.getAllByText("SIMULATED · PAPER").length).toBeGreaterThanOrEqual(3);
    expect(screen.getAllByText(/no background scheduler/i).length).toBeGreaterThan(0);
  });

  it("lists paper accounts with the local-ledger disclosure", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("dac_1")).toBeInTheDocument());
    expect(screen.getByText("trend practice")).toBeInTheDocument();
    expect(screen.getByText(/local simulated ledger/i)).toBeInTheDocument();
    expect(screen.getByText(/10,000 USD/)).toBeInTheDocument();
  });

  it("creates a paper account through the real tool after confirmation-style form", async () => {
    vi.mocked(paper.createAccount).mockResolvedValue({
      tool: "demo.account.create",
      status: "succeeded",
      output: ACCOUNT,
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New paper account")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New paper account"));
    await userEvent.type(screen.getByLabelText("Label"), "swing practice");
    await userEvent.click(screen.getByText("Create"));

    await waitFor(() =>
      expect(paper.createAccount).toHaveBeenCalledWith(10000, "USD", "swing practice"),
    );
  });

  it("shows the honest engine-not-registered state on missions", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("BTC trend practice")).toBeInTheDocument());
    expect(screen.getByText("engine not registered")).toBeInTheDocument();
    expect(screen.getByText(/Zhimski integration pending/i)).toBeInTheDocument();
    // Mission state machine honoured: only Resume is available while paused.
    expect(screen.getByText("Resume")).toBeEnabled();
    expect(screen.getByText("Pause")).toBeDisabled();
    expect(screen.getByText("Tick once")).toBeEnabled();
  });

  it("drives mission lifecycle transitions through the real tools", async () => {
    vi.mocked(demoMissions.resume).mockResolvedValue({
      tool: "demo.mission.resume",
      status: "succeeded",
      output: { ...MISSION, state: "running", state_reason: "" },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("Resume")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Resume"));

    await waitFor(() =>
      expect(demoMissions.resume).toHaveBeenCalledWith("dmi_1", "resumed from workstation"),
    );
  });

  it("runs an explicit tick and reports the real output", async () => {
    vi.mocked(demoMissions.tick).mockResolvedValue({
      tool: "demo.mission.tick",
      status: "succeeded",
      output: {
        ...MISSION,
        market_data_status: "operational",
        notes: ["strategy engine not registered: no decision was made"],
      },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("Tick once")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Tick once"));
    await waitFor(() => expect(demoMissions.tick).toHaveBeenCalledWith("dmi_1"));
  });

  it("surfaces validation errors from the platform honestly", async () => {
    vi.mocked(demoMissions.tick).mockRejectedValue(
      new ApiError({
        status: 422,
        code: "validation_failed",
        message: "invalid transition paused -> paused",
      }),
    );
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("Tick once")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Tick once"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/invalid transition/i)).toBeInTheDocument();
  });

  it("displays server-side risk limits", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText(/max_risk_per_trade_pct/)).toBeInTheDocument());
    expect(screen.getByText(/max_open_positions/)).toBeInTheDocument();
    expect(screen.getByText(/server-enforced/i)).toBeInTheDocument();
  });

  it("creates a mission only against an existing paper account", async () => {
    vi.mocked(demoMissions.create).mockResolvedValue({
      tool: "demo.mission.create",
      status: "succeeded",
      output: MISSION,
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "ETH range");
    await userEvent.click(screen.getByText("Create (paused)"));

    await waitFor(() =>
      expect(demoMissions.create).toHaveBeenCalledWith({
        demo_account_id: "dac_1",
        name: "ETH range",
        strategy_name: "trend_following",
        config: { instrument: "BTCUSDT" },
      }),
    );
  });
});
