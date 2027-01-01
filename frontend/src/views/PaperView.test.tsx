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
    start: vi.fn(),
  },
}));

import { auth, demoMissions, paper, tools } from "@/api/endpoints";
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
  vi.mocked(tools.list).mockResolvedValue([]);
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

  it("renders the emergency stop state honestly (inactive)", async () => {
    vi.mocked(paper.getRiskLimits).mockResolvedValue({
      tool: "risk.limits.get",
      status: "succeeded",
      output: {
        max_open_positions: 5,
        emergency_stop: { active: false, activated_at: null, reason: null },
      },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() =>
      expect(screen.getAllByText(/Emergency stop/i).length).toBeGreaterThan(0),
    );
    expect(screen.getByText("inactive")).toBeInTheDocument();
    expect(screen.getAllByText(/Server-enforced fail-closed control/i).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /Activate emergency stop/i })).toBeInTheDocument();
  });

  it("activates the emergency stop through the real tool with a required reason", async () => {
    vi.mocked(paper.getRiskLimits).mockResolvedValue({
      tool: "risk.limits.get",
      status: "succeeded",
      output: {
        max_open_positions: 5,
        emergency_stop: { active: false, activated_at: null, reason: null },
      },
    });
    vi.mocked(paper.emergencyStop).mockResolvedValue({
      tool: "risk.emergency_stop",
      status: "succeeded",
      output: { emergency_stop: { active: true, activated_at: "2027-01-01T00:00:00", reason: "reviewing" } },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByRole("button", { name: /Activate emergency stop/i })).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Activate emergency stop/i }));
    // Reason is required — the confirm button stays disabled without one.
    expect(screen.getByRole("button", { name: /Activate — refuse all demo orders/i })).toBeDisabled();
    await userEvent.type(screen.getByLabelText(/Reason \(required\)/i), "reviewing behaviour");
    await userEvent.click(screen.getByRole("button", { name: /Activate — refuse all demo orders/i }));
    await waitFor(() => expect(paper.emergencyStop).toHaveBeenCalledWith(true, "reviewing behaviour"));
  });

  it("shows ACTIVE refusal state and clears through the real tool", async () => {
    vi.mocked(paper.getRiskLimits).mockResolvedValue({
      tool: "risk.limits.get",
      status: "succeeded",
      output: {
        max_open_positions: 5,
        emergency_stop: {
          active: true,
          activated_at: "2027-01-01T00:00:00",
          reason: "halt for review",
        },
      },
    });
    vi.mocked(paper.emergencyStop).mockResolvedValue({
      tool: "risk.emergency_stop",
      status: "succeeded",
      output: { emergency_stop: { active: false, activated_at: null, reason: null } },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() =>
      expect(screen.getByText(/ACTIVE — all demo order submission refused/i)).toBeInTheDocument(),
    );
    expect(screen.getByText(/“halt for review”/i)).toBeInTheDocument();
    expect(screen.getByText(/refused by the platform's risk guardian/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Clear emergency stop/i }));
    await waitFor(() => expect(paper.emergencyStop).toHaveBeenCalledWith(false, ""));
  });

  it("renders the honest tick outcome incl. a risk-refusal skipped_reason", async () => {
    vi.mocked(demoMissions.tick).mockResolvedValue({
      tool: "demo.mission.tick",
      status: "succeeded",
      output: {
        ...MISSION,
        tick_id: "2026-01-01T00:00:00",
        duplicate: false,
        action: "BUY",
        order_id: null,
        skipped_reason: "risk limit emergency_stop: emergency stop is active",
      },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("Tick once")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Tick once"));
    await waitFor(() => expect(screen.getByText(/Last tick outcome/i)).toBeInTheDocument());
    expect(screen.getByText("skipped_reason")).toBeInTheDocument();
    expect(
      screen.getByText(/risk limit emergency_stop: emergency stop is active/i),
    ).toBeInTheDocument();
    // The honest framing: a refusal is a tick RESULT, not an error.
    expect(screen.getByText(/not an error/i)).toBeInTheDocument();
  });

  it("emergency-stop dialog: focus moves to the reason field, Escape closes (keyboard-safe)", async () => {
    vi.mocked(paper.getRiskLimits).mockResolvedValue({
      tool: "risk.limits.get",
      status: "succeeded",
      output: {
        max_open_positions: 5,
        emergency_stop: { active: false, activated_at: null, reason: null },
      },
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByRole("button", { name: /Activate emergency stop/i })).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Activate emergency stop/i }));
    // Focus lands on the FIRST FORM FIELD (the reason input) — never a
    // button — so keyboard users land in the form, not on a destructive
    // control.
    const reason = screen.getByLabelText(/Reason \(required\)/i);
    await waitFor(() => expect(reason).toHaveFocus());
    // Escape closes the dialog (standard keyboard dismissal).
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("shows the worker-Start button only when demo.mission.start is registered (Eurelia)", async () => {
    vi.mocked(tools.list).mockResolvedValue([
      { name: "demo.mission.start", status: "operational" },
    ] as never);
    vi.mocked(demoMissions.start).mockResolvedValue({
      tool: "demo.mission.start",
      status: "succeeded",
      output: { ...MISSION, state: "running" },
    });
    renderWithProviders(<PaperView />);
    const startBtn = await screen.findByRole("button", { name: /Start \(worker\)/i });
    await userEvent.click(startBtn);
    await waitFor(() => expect(demoMissions.start).toHaveBeenCalledWith("dmi_1"));
  });

  it("hides the worker-Start button when the tool is absent (Lin build: resume + manual ticks)", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("Resume")).toBeInTheDocument());
    expect(screen.queryByRole("button", { name: /Start \(worker\)/i })).not.toBeInTheDocument();
  });

  it("displays server-side risk limits", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() =>
      expect(screen.getAllByText(/max_risk_per_trade_pct/).length).toBeGreaterThan(0),
    );
    expect(screen.getByText(/max_open_positions/)).toBeInTheDocument();
    expect(screen.getAllByText(/server-enforced/i).length).toBeGreaterThan(0);
  });

  it("contract: strategy_name is required — empty is refused before any request (platform: min_length=1)", async () => {
    const { validateMissionSubmission } = await import("./PaperView");
    expect(validateMissionSubmission({ strategyName: "" })).toMatch(/catalog strategy is required/i);
    expect(validateMissionSubmission({ strategyName: "   " })).toMatch(/catalog strategy is required/i);
    expect(validateMissionSubmission({ strategyName: "trend_following" })).toBeNull();
  });

  it("creates a mission with the FULL platform config contract (Eurelia fb42950 / Zhimski 25eca0b)", async () => {
    vi.mocked(demoMissions.create).mockResolvedValue({
      tool: "demo.mission.create",
      status: "succeeded",
      output: MISSION,
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "ETH range");
    // Default state must already be a valid config (BTCUSDT preset filled):
    // name + create is enough — the E2E exercises exactly this path.
    await userEvent.click(screen.getByText("Create (paused)"));

    await waitFor(() =>
      expect(demoMissions.create).toHaveBeenCalledWith({
        demo_account_id: "dac_1",
        name: "ETH range",
        strategy_name: "trend_following",
        config: {
          instrument: "BTCUSDT",
          timeframe: "1h",
          risk_pct: 0.01,
          instrument_spec: {
            symbol: "BTCUSDT",
            asset_class: "crypto",
            base: "BTC",
            quote: "USDT",
            contract_size: "1",
            tick_size: "0.01",
            pip_size: "0.01",
            lot_step: "0.00001",
            min_volume: "0.00001",
            max_volume: "1000",
            price_precision: 2,
            volume_precision: 5,
            account_currency: "USDT",
          },
        },
      }),
    );
  });

  it("syncs the spec symbol from the instrument field and keeps the contract coherent", async () => {
    vi.mocked(demoMissions.create).mockResolvedValue({
      tool: "demo.mission.create",
      status: "succeeded",
      output: MISSION,
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "ETH swing");
    await userEvent.clear(screen.getByLabelText("Instrument to watch"));
    await userEvent.type(screen.getByLabelText("Instrument to watch"), "ETHUSDT");
    await userEvent.click(screen.getByText("Create (paused)"));

    await waitFor(() => {
      expect(demoMissions.create).toHaveBeenCalledTimes(1);
      const call = vi.mocked(demoMissions.create).mock.calls[0][0];
      expect(call.config?.instrument).toBe("ETHUSDT");
      // The spec describes the mission's instrument — the symbol follows it.
      expect((call.config?.instrument_spec as Record<string, unknown>).symbol).toBe("ETHUSDT");
    });
  });

  it("switches to the EURUSD preset and submits the standard forex contract", async () => {
    vi.mocked(demoMissions.create).mockResolvedValue({
      tool: "demo.mission.create",
      status: "succeeded",
      output: MISSION,
    });
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "EUR trend");
    await userEvent.selectOptions(
      screen.getByLabelText("Preset (fills the fields below)"),
      "EURUSD",
    );
    await userEvent.click(screen.getByText("Create (paused)"));

    await waitFor(() => {
      const call = vi.mocked(demoMissions.create).mock.calls[0][0];
      const spec = call.config?.instrument_spec as Record<string, unknown>;
      expect(call.config?.instrument).toBe("EURUSD");
      expect(spec.asset_class).toBe("forex");
      expect(spec.contract_size).toBe("100000");
      expect(spec.pip_size).toBe("0.0001");
      // pip 0.0001 is an integer multiple of tick 0.00001 — accepted.
      expect(spec.tick_size).toBe("0.00001");
    });
  });

  it("rejects an invalid risk percent before any request is made", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "bad risk");
    await userEvent.clear(screen.getByLabelText("Risk per trade (%)"));
    await userEvent.type(screen.getByLabelText("Risk per trade (%)"), "0");
    await userEvent.click(screen.getByText("Create (paused)"));

    expect(await screen.findByRole("alert")).toHaveTextContent(/greater than 0/i);
    expect(demoMissions.create).not.toHaveBeenCalled();
    // The modal stays open for correction.
    expect(screen.getByLabelText("Name")).toBeInTheDocument();
  });

  it("requires base and quote currencies for crypto specs", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "no currencies");
    await userEvent.clear(screen.getByLabelText("Base currency"));
    await userEvent.click(screen.getByText("Create (paused)"));

    expect(await screen.findByRole("alert")).toHaveTextContent(/base and quote/i);
    expect(demoMissions.create).not.toHaveBeenCalled();
  });

  it("requires a conversion rate when quote ≠ account currency", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "mixed currency");
    await userEvent.clear(screen.getByLabelText("Account currency"));
    await userEvent.type(screen.getByLabelText("Account currency"), "EUR");
    await userEvent.click(screen.getByText("Create (paused)"));

    expect(await screen.findByRole("alert")).toHaveTextContent(/quote → account rate is required/i);
    expect(demoMissions.create).not.toHaveBeenCalled();
  });

  it("rejects a pip size that is not an integer multiple of the tick size", async () => {
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "bad pip");
    await userEvent.clear(screen.getByLabelText("Pip size"));
    await userEvent.type(screen.getByLabelText("Pip size"), "0.015");
    await userEvent.click(screen.getByText("Create (paused)"));

    expect(await screen.findByRole("alert")).toHaveTextContent(/integer multiple/i);
    expect(demoMissions.create).not.toHaveBeenCalled();
  });

  it("surfaces the platform's own validation error inside the form (server is the authority)", async () => {
    vi.mocked(demoMissions.create).mockRejectedValue(
      new ApiError({
        status: 422,
        code: "validation_failed",
        message: "invalid mission config: max_volume must be >= min_volume",
      }),
    );
    renderWithProviders(<PaperView />);
    await waitFor(() => expect(screen.getByText("+ New mission")).toBeInTheDocument());
    await userEvent.click(screen.getByText("+ New mission"));
    await userEvent.type(screen.getByLabelText("Name"), "server reject");
    await userEvent.click(screen.getByText("Create (paused)"));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /max_volume must be >= min_volume/i,
    );
    // Modal stays open — the user corrects the field, nothing is lost.
    expect(screen.getByLabelText("Name")).toBeInTheDocument();
  });
});
