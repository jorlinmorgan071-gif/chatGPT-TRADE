import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConversationView, extractExpressions } from "./ConversationView";
import {
  clearSessionStorage,
  conversationFixture,
  messageFixture,
  missionFixture,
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
  conversations: {
    create: vi.fn(),
    list: vi.fn(),
    get: vi.fn(),
    addMessage: vi.fn(),
    listMessages: vi.fn(),
  },
  missions: {
    listWorkflows: vi.fn(),
    run: vi.fn(),
    list: vi.fn(),
    get: vi.fn(),
  },
  memories: { search: vi.fn(), create: vi.fn(), update: vi.fn(), delete: vi.fn(), exportAll: vi.fn() },
  tools: { list: vi.fn(), invoke: vi.fn() },
  agents: { list: vi.fn() },
  notifications: { list: vi.fn(), markRead: vi.fn() },
  health: { readiness: vi.fn() },
  market: { quote: vi.fn(), candles: vi.fn(), health: vi.fn() },
  strategy: { catalog: vi.fn() },
  runStrategyResearch: vi.fn(),
  alertRules: { set: vi.fn(), list: vi.fn(), evaluate: vi.fn() },
  missionJobs: { list: vi.fn(), get: vi.fn(), enqueue: vi.fn(), cancel: vi.fn() },
}));

import {
  agents,
  auth as authMod,
  conversations,
  market,
  missionJobs,
  missions,
  notifications,
  runStrategyResearch,
  strategy as strategyApi,
} from "@/api/endpoints";
import { ApiError } from "@/api/client";

const authWhoami = authMod.whoami;

const convoA = conversationFixture("cnv_a", "EURUSD research");
const convoB = conversationFixture("cnv_b", "Risk notes");

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
  vi.mocked(authWhoami).mockResolvedValue(whoamiFixture());
  vi.mocked(conversations.list).mockResolvedValue({
    items: [convoA, convoB],
    limit: 50,
    offset: 0,
  });
  vi.mocked(conversations.listMessages).mockResolvedValue({ items: [], limit: 200, offset: 0 });
  vi.mocked(notifications.list).mockResolvedValue({ items: [], limit: 50, offset: 0 });
  vi.mocked(agents.list).mockResolvedValue([
    {
      agent_id: "agt_analyst",
      name: "Analyst",
      description: "Deterministic research",
      capabilities: ["math"],
      version: "1.0.0",
      status: "operational",
      is_builtin: true,
      execution_count: 3,
      failure_count: 0,
      registered_at: "2026-01-01T00:00:00Z",
      last_heartbeat_at: "2026-01-01T00:00:00Z",
    },
  ]);
  vi.mocked(strategyApi.catalog).mockResolvedValue({
    tool: "strategy.list",
    status: "succeeded",
    output: {
      count: 1,
      strategies: [
        {
          kind: "trend_following",
          name: "Trend Following",
          version: "1.2.0",
          description: "Follows confirmed trends",
          regime_fit: { up: "designed regime" },
          data_requirements: { min_closed_candles: 65 },
          parameters: {},
        },
      ],
      note: "",
    },
  });
});

const strategyMissionFixture = () => ({
  mission_id: "msn_strat",
  workflow: "strategy_research",
  status: "succeeded",
  trace_id: "trc_s1",
  input: null,
  summary: {
    kind: "trend_following",
    signal: {
      action: "WAIT",
      strategy_kind: "trend_following",
      strategy_version: "1.2.0",
      regime_assessment: "insufficient structure",
      entry: null,
      stop: null,
      target: null,
      parameters: {},
      window: {
        closed_candles: 9,
        first_opened_at: "2026-01-01T00:00:00Z",
        last_opened_at: "2026-01-01T09:00:00Z",
        incomplete_last_excluded: true,
      },
      evidence: {
        observed_facts: ["10 candles loaded"],
        calculations: [],
        interpretations: [],
        hypotheses: [],
        missing_inputs: ["more candles needed"],
        conflicting_evidence: [],
        evidence_strength: "weak",
        evidence_strength_reason: "data requirements not met",
        probability: null,
        probability_note:
          "no calibrated probability is available: evidence strength is qualitative only",
      },
      limitations: ["candles are caller-supplied"],
      invalidation: "",
      notes: [],
      deterministic: true,
    },
    deterministic_consistency: true,
    backtest: {
      trade_count: 0,
      rejected_orders: 0,
      final_equity: 10000,
      initial_equity: 10000,
      metrics: {},
      benchmark_buy_hold_pct: 0,
      catalog_version: "1.2.0",
    },
    task_failures: [],
    limitations: ["candles are caller-supplied"],
    completed_at: "2026-01-05T01:00:00Z",
  },
  error_count: 0,
  created_at: "2026-01-05T01:00:00Z",
  finished_at: "2026-01-05T01:00:01Z",
  tasks: [],
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("ConversationView", () => {
  it("lists conversations from the API and opens the first", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getAllByText("Risk notes").length).toBeGreaterThan(0);
    // First conversation is auto-selected and its messages requested.
    await waitFor(() =>
      expect(conversations.listMessages).toHaveBeenCalledWith("cnv_a"),
    );
  });

  it("creates a conversation through the API and selects it", async () => {
    vi.mocked(conversations.create).mockResolvedValue(
      conversationFixture("cnv_new", "New thread"),
    );
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByText("+ New"));
    await userEvent.type(screen.getByLabelText("Title"), "New thread");
    await userEvent.click(screen.getByText("Create"));

    await waitFor(() => expect(conversations.create).toHaveBeenCalledWith("New thread"));
    await waitFor(() =>
      expect(conversations.listMessages).toHaveBeenCalledWith("cnv_new"),
    );
  });

  it("restores persisted history including mission result cards", async () => {
    const mission = missionFixture();
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_1", "cnv_a", "user", "size check 100000 * 0.01"),
        messageFixture("msg_2", "cnv_a", "tool", JSON.stringify(mission), {
          kind: "mission_result",
          mission_id: mission.mission_id,
        }),
      ],
      limit: 200,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);

    await waitFor(() => expect(screen.getByText("size check 100000 * 0.01")).toBeInTheDocument());
    // Mission card fields are rendered from the persisted tool message.
    expect(screen.getByText("100000 * 0.01")).toBeInTheDocument();
    expect(screen.getByText("1000")).toBeInTheDocument();
    expect(screen.getByText("Memory recalled (1)")).toBeInTheDocument();
    expect(screen.getByText(/Risk rules/)).toBeInTheDocument();
  });

  it("sends a note via the real message API and appends it to the thread", async () => {
    vi.mocked(conversations.addMessage).mockResolvedValue(
      messageFixture("msg_new", "cnv_a", "user", "remember the trend"),
    );
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    const composer = screen.getByLabelText("Message");
    await userEvent.type(composer, "remember the trend");
    await userEvent.click(screen.getByText("Save note"));

    await waitFor(() =>
      expect(conversations.addMessage).toHaveBeenCalledWith("cnv_a", "user", "remember the trend"),
    );
    await waitFor(() => expect(screen.getByText("remember the trend")).toBeInTheDocument());
  });

  it("runs a research mission end-to-end and persists the result into the thread", async () => {
    const mission = missionFixture();
    vi.mocked(missions.run).mockResolvedValue(mission);
    const calls: unknown[][] = [];
    vi.mocked(conversations.addMessage).mockImplementation(
      async (
        id: string,
        role: "user" | "assistant" | "system" | "tool",
        content: string,
        metadata?: Record<string, unknown>,
      ) => {
        calls.push([id, role, content, metadata]);
        return messageFixture(`msg_${calls.length}`, id, role, content, metadata ?? null) as never;
      },
    );

    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "Math" }));
    const composer = screen.getByLabelText("Message");
    await userEvent.type(composer, "What is my position size?\n100000 * 0.01");

    // Expressions are pre-detected from the message text.
    await waitFor(() =>
      expect(screen.getByLabelText(/Expressions \(one per line/)).toHaveValue("100000 * 0.01"),
    );

    await userEvent.click(screen.getByText("Run research"));

    await waitFor(() => expect(missions.run).toHaveBeenCalled());
    const [workflow, input] = vi.mocked(missions.run).mock.calls[0];
    expect(workflow).toBe("research_question");
    expect(input.expressions).toEqual(["100000 * 0.01"]);
    expect(input.cross_check).toBe(true);

    // User message + tool result both persisted, result carries mission metadata.
    await waitFor(() => expect(calls.length).toBe(2));
    expect(calls[0][1]).toBe("user");
    expect(calls[1][1]).toBe("tool");
    expect(calls[1][3]).toMatchObject({ kind: "mission_result", mission_id: "msn_1" });

    // The rendered result card shows the real answer.
    await waitFor(() => expect(screen.getByText("1000")).toBeInTheDocument());
  });

  it("surfaces API failures honestly and keeps the stored user message", async () => {
    vi.mocked(conversations.addMessage).mockResolvedValueOnce(
      messageFixture("msg_q", "cnv_a", "user", "sqrt(2)**2"),
    );
    vi.mocked(missions.run).mockRejectedValue(
      new ApiError({
        status: 422,
        code: "validation_failed",
        message: "expressions invalid",
        details: { errors: [] },
        traceId: "req_9",
      }),
    );
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "Math" }));
    await userEvent.type(screen.getByLabelText("Message"), "sqrt(2)**2");
    await waitFor(() =>
      expect(screen.getByLabelText(/Expressions \(one per line/)).toHaveValue("sqrt(2)**2"),
    );
    await userEvent.click(screen.getByText("Run research"));

    // The failure is displayed with the platform's trace id.
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/Some values were invalid/)).toBeInTheDocument();
    expect(screen.getByText(/trace req_9/)).toBeInTheDocument();
    // The question itself was stored before the mission ran.
    expect(screen.getByText("sqrt(2)**2")).toBeInTheDocument();
  });

  it("shows an honest empty state when there are no conversations", async () => {
    vi.mocked(conversations.list).mockResolvedValue({ items: [], limit: 50, offset: 0 });
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getByText("No conversations yet")).toBeInTheDocument());
  });

  it("shows a loading state while conversations load, then an error banner on failure with retry", async () => {
    vi.mocked(conversations.list).mockRejectedValueOnce(
      new ApiError({ status: 0, code: "network_error", message: "down" }),
    );
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/Cannot reach the Moneypulator server/)).toBeInTheDocument();

    // Retry recovers.
    vi.mocked(conversations.list).mockResolvedValue({ items: [convoA], limit: 50, offset: 0 });
    await userEvent.click(screen.getByText("Retry"));
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
  });
});

describe("ConversationView multi-agent surface", () => {
  it("shows the honest AI-inference notice — no fabricated assistant", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(
      screen.getByText(/Conversational AI replies are not available on this platform/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/never fabricates assistant replies/i)).toBeInTheDocument();
    expect(screen.getByText("AI replies: not configured")).toBeInTheDocument();
  });

  it("shows the real agent registry in the sidebar with live counters", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getByText("Analyst")).toBeInTheDocument());
    expect(screen.getByText("3/0")).toBeInTheDocument();
    expect(screen.getByText(/not conversational AI personas/i)).toBeInTheDocument();
  });

  it("renders mission tasks as an agent timeline inside result cards", async () => {
    const mission = missionFixture();
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_1", "cnv_a", "user", "check 1+1"),
        messageFixture(
          "msg_2",
          "cnv_a",
          "tool",
          JSON.stringify(mission),
          { kind: "mission_result", mission_id: mission.mission_id },
        ),
      ],
      limit: 200,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getByText("check 1+1")).toBeInTheDocument());
    // Expand the task timeline and see the real agent + tool.
    await userEvent.click(screen.getByText(/1 task/));
    expect(await screen.findByText("analyst")).toBeInTheDocument();
  });
});

describe("ConversationView background jobs (worker queue)", () => {
  const queuedJob = {
    job_id: "job_1",
    workflow: "research_question",
    status: "queued",
    attempts: 0,
    max_attempts: 3,
    idempotency_key: null,
    trace_id: null,
    mission_id: null,
    failure: null,
    next_run_at: "2026-01-05T00:00:00Z",
    created_at: "2026-01-05T00:00:00Z",
    started_at: null,
    finished_at: null,
    mission: null,
  };

  it("enqueues a background math job instead of running synchronously", async () => {
    vi.mocked(missionJobs.enqueue).mockResolvedValue(queuedJob);
    vi.mocked(missionJobs.get).mockResolvedValue({
      ...queuedJob,
      status: "succeeded",
      mission_id: "msn_bg",
      mission: { mission_id: "msn_bg", status: "succeeded" },
    });
    const finishedMission = { ...missionFixture(), mission_id: "msn_bg" };
    vi.mocked(missions.get).mockResolvedValue(finishedMission);
    const calls: unknown[][] = [];
    vi.mocked(conversations.addMessage).mockImplementation(
      async (id, role, content, metadata) => {
        calls.push([id, role, content, metadata]);
        return messageFixture(`msg_${calls.length}`, id, role, content, metadata ?? null) as never;
      },
    );

    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "Math" }));
    await userEvent.click(screen.getByLabelText("Background"));
    await userEvent.type(screen.getByLabelText("Message"), "bg check\n100 / 4");
    await userEvent.click(screen.getByRole("button", { name: "Run research" }));

    // Enqueued, not run synchronously.
    await waitFor(() => expect(missionJobs.enqueue).toHaveBeenCalled());
    expect(missions.run).not.toHaveBeenCalled();
    const [workflow, input] = vi.mocked(missionJobs.enqueue).mock.calls[0];
    expect(workflow).toBe("research_question");
    expect(input.expressions).toEqual(["100 / 4"]);

    // On success the full mission is fetched and persisted into the thread.
    // (The transient live card may complete before it can be observed —
    // the durable end-state is what matters.)
    await waitFor(() => expect(missions.get).toHaveBeenCalledWith("msn_bg"), { timeout: 4000 });
    await waitFor(() => expect(calls.length).toBe(2), { timeout: 4000 });
    expect(calls[1][1]).toBe("tool");
    expect(calls[1][3]).toMatchObject({ kind: "mission_result", mission_id: "msn_bg" });
    // The tracker card is removed once the result is persisted.
    await waitFor(() =>
      expect(screen.queryByText(/mission worker process/i)).not.toBeInTheDocument(),
    );
  }, 15000);

  it("persists a failed background job as honest thread history", async () => {
    vi.mocked(missionJobs.enqueue).mockResolvedValue(queuedJob);
    vi.mocked(missionJobs.get).mockResolvedValue({
      ...queuedJob,
      status: "failed",
      attempts: 3,
      failure: { code: "validation_failed", message: "expressions invalid" },
    });
    const calls: unknown[][] = [];
    vi.mocked(conversations.addMessage).mockImplementation(
      async (id, role, content, metadata) => {
        calls.push([id, role, content, metadata]);
        return messageFixture(`msg_${calls.length}`, id, role, content, metadata ?? null) as never;
      },
    );

    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    await userEvent.click(screen.getByRole("button", { name: "Math" }));
    await userEvent.click(screen.getByLabelText("Background"));
    await userEvent.type(screen.getByLabelText("Message"), "will fail\n2 + 2");
    await userEvent.click(screen.getByRole("button", { name: "Run research" }));

    await waitFor(() => expect(screen.getByText(/job failed/i)).toBeInTheDocument(), { timeout: 4000 });
    // The failure record is persisted with its real error.
    await waitFor(() => expect(calls.length).toBe(2), { timeout: 4000 });
    expect(calls[1][3]).toMatchObject({ kind: "job_failed", job_id: "job_1" });
    expect(screen.getByText(/expressions invalid/)).toBeInTheDocument();
    expect(screen.getByText(/nothing was fabricated in place/i)).toBeInTheDocument();
  }, 15000);

  it("offers cancellation only while the job is queued", async () => {
    vi.mocked(missionJobs.enqueue).mockResolvedValue(queuedJob);
    vi.mocked(missionJobs.get).mockResolvedValue(queuedJob); // stays queued
    vi.mocked(conversations.addMessage).mockResolvedValue(
      messageFixture("msg_q", "cnv_a", "user", "q") as never,
    );

    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    await userEvent.click(screen.getByRole("button", { name: "Math" }));
    await userEvent.click(screen.getByLabelText("Background"));
    await userEvent.type(screen.getByLabelText("Message"), "cancel me\n1 + 1");
    await userEvent.click(screen.getByRole("button", { name: "Run research" }));

    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument());

    // Once running, cancellation is no longer offered (API refuses it).
    vi.mocked(missionJobs.get).mockResolvedValue({ ...queuedJob, status: "running", attempts: 1 });
    await waitFor(
      () =>
        expect(screen.queryByRole("button", { name: "Cancel" })).not.toBeInTheDocument(),
      { timeout: 5000 },
    );
    expect(screen.getByText("running")).toBeInTheDocument();
  }, 15000);

  it("shows no background toggle in note mode", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.queryByLabelText("Background")).not.toBeInTheDocument();
  });
});

describe("ConversationView strategy mode", () => {
  it("runs a strategy mission end-to-end and persists the result into the thread", async () => {
    const mission = strategyMissionFixture();
    vi.mocked(market.candles).mockResolvedValue({
      tool: "market.candles",
      status: "succeeded",
      output: {
        instrument: "BTCUSDT",
        timeframe: "1h",
        provider: "binance",
        candles: Array.from({ length: 10 }, (_, i) => ({
          opened_at: new Date(Date.UTC(2026, 0, 1, i)).toISOString(),
          open: 100 + i,
          high: 101 + i,
          low: 99 + i,
          close: 100.5 + i,
          volume: 10,
          complete: i < 9,
        })),
        freshness: { count: 10, inserted_count: 10, skipped_count: 0, latest_opened_at: "x", latest_complete: false },
      },
    });
    vi.mocked(runStrategyResearch).mockResolvedValue(mission as never);
    const calls: unknown[][] = [];
    vi.mocked(conversations.addMessage).mockImplementation(
      async (
        id: string,
        role: "user" | "assistant" | "system" | "tool",
        content: string,
        metadata?: Record<string, unknown>,
      ) => {
        calls.push([id, role, content, metadata]);
        return messageFixture(`msg_${calls.length}`, id, role, content, metadata ?? null) as never;
      },
    );

    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "Strategy" }));
    await userEvent.type(screen.getByLabelText("Message"), "Should I be long BTC?");
    await userEvent.click(screen.getByRole("button", { name: "Run research" }));

    await waitFor(() => expect(runStrategyResearch).toHaveBeenCalled());
    const input = vi.mocked(runStrategyResearch).mock.calls[0][0];
    expect(input.kind).toBe("trend_following");
    expect(input.candles.length).toBe(9); // forming candle excluded
    expect(input.cross_check).toBe(true);

    // Question + tool result both persisted; result carries strategy metadata.
    // (Serialized request queue: allow generous time under full-suite load.)
    await waitFor(() => expect(calls.length).toBe(2), { timeout: 5000 });
    expect(calls[0][1]).toBe("user");
    expect(calls[1][1]).toBe("tool");
    expect(calls[1][3]).toMatchObject({ kind: "strategy_mission", mission_id: "msn_strat" });

    // The rendered evidence card shows the real WAIT decision.
    await waitFor(() => expect(screen.getByText("WAIT")).toBeInTheDocument());
    expect(screen.getByText(/no calibrated probability is available/i)).toBeInTheDocument();
    expect(screen.getByText(/data requirements not met/)).toBeInTheDocument();
  });

  it("surfaces provider failures without fabricating an analysis", async () => {
    vi.mocked(market.candles).mockRejectedValue(
      new ApiError({
        status: 503,
        code: "tool_unconfigured",
        message: "market data provider not configured",
        traceId: "req_sm",
      }),
    );
    vi.mocked(conversations.addMessage).mockResolvedValue(
      messageFixture("msg_q", "cnv_a", "user", "BTC view?") as never,
    );
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "Strategy" }));
    await userEvent.type(screen.getByLabelText("Message"), "BTC view?");
    await userEvent.click(screen.getByRole("button", { name: "Run research" }));

    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/not connected on the server yet/)).toBeInTheDocument();
    expect(screen.getByText(/trace req_sm/)).toBeInTheDocument();
    // The question itself was stored; no mission ran.
    expect(runStrategyResearch).not.toHaveBeenCalled();
  });

  it("restores persisted strategy missions from history as evidence cards", async () => {
    const mission = strategyMissionFixture();
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_1", "cnv_a", "user", "Should I be long BTC?"),
        messageFixture(
          "msg_2",
          "cnv_a",
          "tool",
          JSON.stringify(mission),
          { kind: "strategy_mission", mission_id: mission.mission_id },
        ),
      ],
      limit: 200,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getByText("Should I be long BTC?")).toBeInTheDocument());
    expect(screen.getByText("WAIT")).toBeInTheDocument();
    expect(screen.getByText("strategy_research")).toBeInTheDocument();
  });
});

describe("extractExpressions", () => {
  it("detects arithmetic lines and backticked spans, ignoring prose", () => {
    const text = [
      "What is my size?",
      "100000 * 0.01",
      "sqrt(2)**2",
      "EMA20/50 spread on EURUSD daily was great",
      "and `(a + b) / 2` in backticks",
    ].join("\n");
    expect(extractExpressions(text)).toEqual([
      "100000 * 0.01",
      "sqrt(2)**2",
      "(a + b) / 2",
    ]);
  });

  it("rejects prose with operators but long words", () => {
    expect(extractExpressions("risk/reward ratio matters")).toEqual([]);
  });
});
