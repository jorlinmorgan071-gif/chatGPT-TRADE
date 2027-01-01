import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor } from "@testing-library/react";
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

vi.mock("@/api/ai", async (importOriginal) => {
  // modelRoutingState is a pure contract function — keep the real one.
  const actual = await importOriginal<typeof import("@/api/ai")>();
  return { ...actual, ai: { models: vi.fn(), turns: vi.fn(), agentTurn: vi.fn() } };
});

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
import { ApiError, enqueueWrite } from "@/api/client";
import { ai as aiApi, type AIModel, type AgentTurnResponse } from "@/api/ai";

const authWhoami = authMod.whoami;

const freeModel = (overrides: Partial<AIModel> = {}): AIModel => ({
  model_id: "glm-4.7",
  provider: "zai_cli",
  kind: "zai_cli",
  capabilities: ["reasoning", "tool_calling"],
  free_tier: true,
  context_limit_tokens: 128000,
  source: "live-observed",
  notes: "",
  provider_status: "operational",
  routing_eligible: true,
  ...overrides,
});

const paidModel = (): AIModel => ({
  model_id: "gpt-5-pro",
  provider: "openai_compat",
  kind: "openai_compat",
  capabilities: ["reasoning"],
  free_tier: false,
  context_limit_tokens: null,
  source: "official docs",
  notes: "paid tier",
  provider_status: "operational",
  routing_eligible: false,
});

const agentTurnFixture = (): AgentTurnResponse => ({
  conversation_id: "cnv_a",
  response: "**EURUSD** is ranging with weak structure.",
  planner_reasoning: "route to quant + market data",
  roles_used: ["quant_strategy", "market_news"],
  specialists: [
    {
      role_id: "quant_strategy",
      status: "succeeded",
      answer: "range-bound",
      tool_calls: [{ tool: "market.candles", status: "succeeded" }],
      error_code: null,
      error_message: null,
      model_id: "glm-4.7",
      provider: "zai_cli",
      evidence: {
        observed_facts: ["market.candles returned 120 closed 1h candles"],
        deterministic_calculations: ["ATR(14) = 0.0042 (persisted candles)"],
        interpretations: [],
        hypotheses: [],
        missing_inputs: [],
        tool_references: ["market.candles"],
        quality: "tool_backed",
        veto: null,
        veto_reason: "",
      },
    },
    {
      role_id: "market_news",
      status: "succeeded",
      answer: "no events",
      tool_calls: [],
      error_code: null,
      error_message: null,
      model_id: "glm-4.7",
      provider: "zai_cli",
      evidence: null,
    },
  ],
  disagreement: [],
  partial_failures: [],
  trace_ids: ["trc_ai_1"],
  assistant_message_id: "msg_ai",
  risk_veto: null,
});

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
  // Deterministic default roster: one healthy free model + one paid model
  // (excluded). Individual tests override this to exercise gating.
  vi.mocked(aiApi.models).mockResolvedValue([freeModel(), paidModel()]);
  vi.mocked(aiApi.turns).mockResolvedValue({ items: [], limit: 10, offset: 0 });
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
  it("offers the real AI flow when a free model is healthy, and hides the unavailable notice", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getByRole("button", { name: "✦ Ask AI" })).toBeEnabled();
    expect(screen.queryByText("AI replies: unavailable")).not.toBeInTheDocument();
    // Sidebar roster shows both models, with the paid one explicitly excluded.
    expect(screen.getByText("AI models")).toBeInTheDocument();
    expect(screen.getAllByText("glm-4.7").length).toBeGreaterThan(0);
    expect(screen.getByText("paid — excluded")).toBeInTheDocument();
  });

  it("shows the honest AI-unavailable state when no free model is configured at all", async () => {
    vi.mocked(aiApi.models).mockResolvedValue([
      paidModel(), // operational but paid — never a fallback
    ]);
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getAllByText(/AI replies are unavailable right now/i).length).toBeGreaterThan(0);
    expect(screen.getByText(/no eligible free model is configured/i)).toBeInTheDocument();
    expect(screen.getByText(/never falls back to a paid model/i)).toBeInTheDocument();
    expect(screen.getByText("AI replies: unavailable")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "✦ Ask AI" })).toBeDisabled();
    expect(screen.getByText("paid — excluded")).toBeInTheDocument();
  });

  it("distinguishes BLOCKED (free models configured, none reachable) from unavailable — v1.1 governance", async () => {
    vi.mocked(aiApi.models).mockResolvedValue([
      paidModel(), // never a fallback
      // v1.1 five-state roster (Lin 99cf7e1): provider operational but the
      // circuit breaker is OPEN — the backend router skips it, and so does
      // the UI's eligibility (never just provider_status).
      freeModel({
        governance_state: "degraded",
        circuit_state: "open",
        provider_status: "operational",
        verified_free: true,
      }),
    ]);
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getAllByText(/AI replies are blocked right now/i).length).toBeGreaterThan(0);
    expect(
      screen.getAllByText(/1 free model configured, none currently reachable/i).length,
    ).toBeGreaterThan(0);
    expect(screen.getByText("AI replies: blocked")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "✦ Ask AI" })).toBeDisabled();
    // The roster's governance view: circuit-open chip on the model row.
    expect(screen.getByText("circuit open")).toBeInTheDocument();
    expect(screen.getAllByText(/the platform's own live governance state/i).length).toBeGreaterThan(0);
  });

  it("legacy rosters (no governance fields) fall back to provider_status — never guess a circuit", async () => {
    vi.mocked(aiApi.models).mockResolvedValue([
      freeModel({ provider_status: "unavailable" }), // pre-v1.1 shape, free but down
    ]);
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getAllByText(/AI replies are blocked right now/i).length).toBeGreaterThan(0);
    expect(screen.getByText("AI replies: blocked")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "✦ Ask AI" })).toBeDisabled();
  });

  it("renders STALE evidence distinctly from never-verified (Lin 5c5b768 semantics)", async () => {
    vi.mocked(aiApi.models).mockResolvedValue([
      // Stale: verified once, but older than the platform's window —
      // verified_free is FALSE under the tightened semantics; the chip
      // must say "stale evidence", never "unverified".
      freeModel({ model_id: "glm-stale", stale: true, verified_free: false, verified_at: "2026-01-01T00:00:00" }),
      // Never verified: no evidence recorded at all.
      freeModel({ model_id: "glm-new", stale: false, verified_free: false, verified_at: null }),
      // Both blocked (unreachable) so the roster panel renders the chips.
    ].map((m) => ({ ...m, governance_state: "unavailable" as const, provider_status: "unavailable" })));
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getByText("free · stale evidence")).toBeInTheDocument();
    expect(screen.getByText("free · unverified")).toBeInTheDocument();
    // Two distinct labels — never conflated.
    expect(screen.getAllByText(/free · /).length).toBe(2);
  });

  it("a v1.1 reachable free model enables the real flow even when others are degraded", async () => {
    vi.mocked(aiApi.models).mockResolvedValue([
      freeModel({
        model_id: "glm-degraded",
        governance_state: "degraded",
        circuit_state: "open",
        provider_status: "operational",
      }),
      freeModel({
        model_id: "glm-healthy",
        governance_state: "reachable",
        circuit_state: "closed",
        provider_status: "operational",
      }),
    ]);
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getByRole("button", { name: "✦ Ask AI" })).toBeEnabled();
    expect(screen.queryByText(/AI replies: (blocked|unavailable)/i)).not.toBeInTheDocument();
    // Roster shows both governance states, paid exclusion not triggered.
    expect(screen.getByText("circuit open")).toBeInTheDocument();
  });

  it("treats a roster error as UNKNOWN availability — distinguished from an empty roster, never guessed", async () => {
    vi.mocked(aiApi.models).mockRejectedValueOnce(
      new ApiError({ status: 0, code: "network_error", message: "roster unreachable" }),
    );
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    expect(screen.getByRole("button", { name: "✦ Ask AI" })).toBeDisabled();
    // UNKNOWN (roster unreachable) — distinct wording from the definite
    // "no eligible free model" case.
    expect(screen.getByText(/AI replies are in an unknown state right now/i)).toBeInTheDocument();
    expect(screen.getByText(/cannot be determined — this is reported as unknown/i)).toBeInTheDocument();
    expect(screen.getByText("AI replies: availability unknown")).toBeInTheDocument();
    expect(screen.getByText(/Roster unavailable: roster unreachable/i)).toBeInTheDocument();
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

describe("ConversationView conversational AI (real agent turns)", () => {
  it("runs a real agent turn and renders the answer with stored provenance", async () => {
    const turn = agentTurnFixture();
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "What is the trend on EURUSD?");
    vi.mocked(aiApi.agentTurn).mockResolvedValue(turn);
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_u1", "cnv_a", "user", "What is the trend on EURUSD?"),
        messageFixture("msg_ai", "cnv_a", "assistant", turn.response, {
          roles_used: turn.roles_used,
          planner_reasoning: turn.planner_reasoning,
          disagreement: [],
          partial_failures: [],
          trace_ids: turn.trace_ids,
        }),
      ],
      limit: 200,
      offset: 0,
    });
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    await waitFor(() =>
      expect(aiApi.agentTurn).toHaveBeenCalledWith(
        "cnv_a",
        "What is the trend on EURUSD?",
        expect.any(AbortSignal),
      ),
    );
    // Draft cleared after the turn.
    await waitFor(() => expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe(""));
    // Assistant answer rendered (markdown bold passthrough).
    expect(screen.getByText("EURUSD")).toBeInTheDocument();
    // Provenance from the stored assistant message.
    const activity = screen.getByRole("button", { name: /Show agent activity/i });
    expect(activity.textContent).toContain("2");
    await userEvent.click(activity);
    expect(screen.getByText("Planner reasoning")).toBeInTheDocument();
    expect(screen.getByText("route to quant + market data")).toBeInTheDocument();
    expect(screen.getByText("trc_ai_1")).toBeInTheDocument();
  });

  it("regression (Mission 08): specialist observations RENDER from the canonical observed_facts/deterministic_calculations contract", async () => {
    // The defect Lin identified: the consumer once expected observed/
    // calculations; the producers (Lin's SpecialistEvidence, both at
    // 7a33d94 and 5c5b768) emit observed_facts/deterministic_calculations.
    // Real response shape — no aliases.
    const turn = agentTurnFixture();
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    vi.mocked(aiApi.agentTurn).mockResolvedValue(turn);
    // The stored thread (what listMessages returns after the turn): the
    // live card renders inside the thread — give it the user message +
    // the stored assistant summary.
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_u1", "cnv_a", "user", "trend?"),
        messageFixture("msg_ai", "cnv_a", "assistant", turn.response, {
          roles_used: turn.roles_used,
          planner_reasoning: turn.planner_reasoning,
          disagreement: [],
          partial_failures: [],
          trace_ids: turn.trace_ids,
        }),
      ],
      limit: 200,
      offset: 0,
    });
    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "trend?");
    // The send action is gated on a non-empty draft AND a reachable FREE
    // model (roster-gated) — wait for both before sending.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Ask AI" })).toBeEnabled(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    await waitFor(() => expect(screen.getByRole("button", { name: /Show agent activity/i })).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Show agent activity/i }));
    // The quant specialist's evidence renders — observed facts AND the
    // deterministic calculation, each in its epistemic class.
    expect(
      screen.getByText(/observed: market\.candles returned 120 closed 1h candles/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/deterministic: ATR\(14\) = 0\.0042 \(persisted candles\)/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/quality: tool_backed/i)).toBeInTheDocument();
  });

  it("regression (Mission 08): a specialist with NULL evidence renders no evidence block — never a fabricated empty one", async () => {
    const turn = agentTurnFixture();
    turn.specialists = turn.specialists.map((sp) => ({ ...sp, evidence: null }));
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    vi.mocked(aiApi.agentTurn).mockResolvedValue(turn);
    // The stored thread (what listMessages returns after the turn): the
    // live card renders inside the thread — give it the user message +
    // the stored assistant summary.
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_u1", "cnv_a", "user", "trend?"),
        messageFixture("msg_ai", "cnv_a", "assistant", turn.response, {
          roles_used: turn.roles_used,
          planner_reasoning: turn.planner_reasoning,
          disagreement: [],
          partial_failures: [],
          trace_ids: turn.trace_ids,
        }),
      ],
      limit: 200,
      offset: 0,
    });
    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "trend?");
    // The send action is gated on a non-empty draft AND a reachable FREE
    // model (roster-gated) — wait for both before sending.
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Ask AI" })).toBeEnabled(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    await waitFor(() => expect(screen.getByRole("button", { name: /Show agent activity/i })).toBeInTheDocument());
    await userEvent.click(screen.getByRole("button", { name: /Show agent activity/i }));
    // No specialist reported evidence -> no "Typed evidence" headers, no
    // undefined, no empty-list pretence.
    expect(screen.queryByText(/Typed evidence/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/observed:/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/deterministic:/i)).not.toBeInTheDocument();
  });

  it("renders the persisted per-specialist EVIDENCE from a stored message (answers stay summary-only)", async () => {
    // What the platform actually persists on the stored message (Lin
    // 7a33d94+): the turn summary + per-role typed evidence. The
    // specialist's answer/status/model/tool calls are NOT persisted.
    // The first conversation auto-opens at mount, so the stored-message
    // mock must be in place BEFORE render.
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_u1", "cnv_a", "user", "check the trend"),
        messageFixture("msg_ai", "cnv_a", "assistant", "Uptrend per the evidence.", {
          roles_used: ["quant_strategy"],
          planner_reasoning: "route to quant",
          disagreement: [],
          partial_failures: [],
          trace_ids: ["trc_p1"],
          specialist_evidence: {
            quant_strategy: {
              observed_facts: ["120 closed candles persisted for EURUSD 1h"],
              deterministic_calculations: ["ATR(14) = 0.0042"],
              quality: "tool_backed",
            },
          },
        }),
      ],
      limit: 200,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);

    const activity = await screen.findByRole("button", { name: /Show agent activity/i });
    await userEvent.click(activity);
    // The summary-only note still states what is NOT persisted.
    expect(screen.getByText(/turn summary only/i)).toBeInTheDocument();
    // The persisted evidence renders from the stored record, labelled as such.
    expect(screen.getByText(/Persisted evidence · Quant & strategy/i)).toBeInTheDocument();
    expect(screen.getByText(/quality: tool_backed/i)).toBeInTheDocument();
    expect(screen.getByText(/observed: 120 closed candles persisted for EURUSD 1h/i)).toBeInTheDocument();
    expect(screen.getByText(/deterministic: ATR\(14\) = 0.0042/i)).toBeInTheDocument();
    // The specialist's ANSWER is not fabricated into the stored card.
    expect(screen.queryByText(/no tool calls recorded/i)).not.toBeInTheDocument();
  });

  it("shows recent AI turn records with model, status and latency from /ai/turns", async () => {
    vi.mocked(aiApi.turns).mockResolvedValue({
      items: [
        {
          id: "turn_1",
          trace_id: "trc_t1",
          conversation_id: "cnv_a",
          agent_id: "mission_operator",
          provider: "zai_cli",
          model_id: "glm-4.7",
          routing: null,
          prompt_tokens: 120,
          completion_tokens: 80,
          latency_ms: 2400.5,
          status: "succeeded",
          error_code: null,
          provider_request_id: null,
          created_at: "2026-01-02T10:30:00Z",
        },
        {
          id: "turn_2",
          trace_id: "trc_t2",
          conversation_id: "cnv_a",
          agent_id: "mission_operator",
          provider: "zai_cli",
          model_id: "glm-4.7",
          routing: null,
          prompt_tokens: null,
          completion_tokens: null,
          latency_ms: null,
          status: "failed",
          error_code: "ai_provider_failure",
          provider_request_id: null,
          created_at: "2026-01-02T10:35:00Z",
        },
      ],
      limit: 10,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getByText("Recent AI turns")).toBeInTheDocument());
    expect(screen.getAllByText("glm-4.7").length).toBeGreaterThan(0);
    expect(screen.getByText("2401 ms")).toBeInTheDocument();
    expect(screen.getByText("120+80 tok")).toBeInTheDocument();
    // Failed turns render their real status, never a greenwash.
    expect(screen.getAllByText("failed").length).toBeGreaterThan(0);
  });

  it("renders a saved chart-screenshot analysis as a revisit card with its persistence boundary", async () => {
    const record = {
      kind: "chart_analysis" as const,
      saved_at: "2026-12-31T21:10:00Z",
      file: {
        file_id: "file_chart9",
        name: "btc-1h.png",
        sha256: "b".repeat(64),
        expires_at: "2026-12-31T23:00:00Z",
      },
      image: {
        format: "png",
        width: 1920,
        height: 1080,
        ocr_chars: 22,
        ocr_excerpt: "BTCUSDT 1h",
        ocr_truncated: false,
        vision_model: null,
        visual_analysis: null,
        uncertainty_note: "local extraction only",
      },
      observation: null,
      chart_tool_unavailable: "chart.parse not registered",
      confirmed: { instrument: "BTCUSDT", timeframe: "1h" },
      market_data_match: {
        result: "no persisted observations for BTCUSDT/1h",
        detail: "nothing to verify against - estimates remain estimates",
        match: false,
      },
    };
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_c1", "cnv_a", "tool", JSON.stringify(record), {
          kind: "chart_analysis",
          file_id: "file_chart9",
          sha256: "b".repeat(64),
        }),
      ],
      limit: 200,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);
    await waitFor(() =>
      expect(
        screen.getByRole("article", { name: "Saved chart screenshot analysis" }),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText("btc-1h.png")).toBeInTheDocument();
    expect(screen.getByText(/Confirmed by the user:/i)).toBeInTheDocument();
    expect(screen.getAllByText(/BTCUSDT/).length).toBeGreaterThan(0);
    expect(screen.getByText(/no persisted observations for BTCUSDT\/1h/i)).toBeInTheDocument();
    expect(screen.getByText(/Persistence boundary/i)).toBeInTheDocument();
    expect(screen.getByText(/Verbatim OCR excerpt/i)).toBeInTheDocument();
  });

  it("renders a risk-guardian veto prominently when the platform reports one", async () => {
    const turn = {
      ...agentTurnFixture(),
      risk_veto: "Proposed 2x BTCUSDT long exceeds the 1% risk limit per trade.",
    };
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "should I double my position?");
    vi.mocked(aiApi.agentTurn).mockResolvedValue(turn);
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_v1", "cnv_a", "user", "should I double my position?"),
        messageFixture(turn.assistant_message_id, "cnv_a", "assistant", turn.response, {
          roles_used: turn.roles_used,
          planner_reasoning: turn.planner_reasoning,
          disagreement: [],
          partial_failures: [],
          trace_ids: turn.trace_ids,
          risk_veto: turn.risk_veto,
        }),
      ],
      limit: 200,
      offset: 0,
    });
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText("Risk guardian veto")).toBeInTheDocument();
    expect(screen.getByText(/exceeds the 1% risk limit/i)).toBeInTheDocument();
    expect(screen.getByText(/No order was created/i)).toBeInTheDocument();
  });

  it("shows typed specialist evidence with the platform's quality label", async () => {
    const turn = {
      ...agentTurnFixture(),
      specialists: [
        {
          ...agentTurnFixture().specialists[0],
          // Canonical producer keys (Lin's SpecialistEvidence):
          // observed_facts + deterministic_calculations.
          evidence: {
            observed_facts: ["120 closed candles loaded via market.candles"],
            deterministic_calculations: ["risk per unit = 0.01 * equity"],
            interpretations: ["trend is established on the 1h window"],
            hypotheses: [],
            missing_inputs: ["current account equity"],
            tool_references: ["market.candles", "math.evaluate"],
            quality: "tool_backed",
            veto: null,
            veto_reason: "",
          },
        },
      ],
    };
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "analyse the trend");
    vi.mocked(aiApi.agentTurn).mockResolvedValue(turn);
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_e1", "cnv_a", "user", "analyse the trend"),
        messageFixture(turn.assistant_message_id, "cnv_a", "assistant", turn.response, {
          roles_used: turn.roles_used,
          planner_reasoning: turn.planner_reasoning,
          disagreement: [],
          partial_failures: [],
          trace_ids: turn.trace_ids,
        }),
      ],
      limit: 200,
      offset: 0,
    });
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));
    await waitFor(() => screen.getByRole("button", { name: /Show agent activity/i }));
    await userEvent.click(screen.getByRole("button", { name: /Show agent activity/i }));
    expect(screen.getByText(/Typed evidence · quality: tool_backed/i)).toBeInTheDocument();
    expect(screen.getByText(/observed: 120 closed candles loaded/i)).toBeInTheDocument();
    expect(screen.getByText(/deterministic: risk per unit/i)).toBeInTheDocument();
    expect(screen.getByText(/missing: current account equity/i)).toBeInTheDocument();
  });

  it("stop waiting aborts the turn, refreshes the thread and keeps the draft for retry", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "slow question");
    vi.mocked(aiApi.agentTurn).mockImplementation(
      (_id, _msg, signal) =>
        new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          );
        }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    await waitFor(() =>
      expect(screen.getByText(/Planner and specialists are working/i)).toBeInTheDocument(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Stop waiting" }));

    // Thread refreshed (the server may have finished the turn anyway).
    await waitFor(() => expect(conversations.listMessages).toHaveBeenCalledTimes(2));
    // No error banner for a user-initiated stop; draft retained for retry.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("slow question");
    expect(aiApi.agentTurn).toHaveBeenCalledWith("cnv_a", "slow question", expect.any(AbortSignal));
  });

  it("Mission 10 §4: a stalled turn auto-cancels at the bound — composer released, queue unblocked, honest notice + live roster state", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderWithProviders(<ConversationView />);
      await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

      await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
      await userEvent.type(screen.getByLabelText("Message"), "stalled question");
      // A turn that NEVER resolves on its own (the quota-stalled platform
      // retrying internally) — it only ends when the client aborts.
      vi.mocked(aiApi.agentTurn).mockImplementation(
        (_id, _msg, signal) =>
          new Promise((_resolve, reject) => {
            signal?.addEventListener("abort", () =>
              reject(new DOMException("aborted", "AbortError")),
            );
          }),
      );
      await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));
      await waitFor(() =>
        expect(screen.getByText(/Planner and specialists are working/i)).toBeInTheDocument(),
      );
      // Advance past the bound (5 minutes): the auto-abort fires.
      await vi.advanceTimersByTimeAsync(300_500);

      // Composer released; the honest timeout notice is visible.
      await waitFor(() =>
        expect(screen.getByText(/did not complete within 5 minutes/i)).toBeInTheDocument(),
      );
      expect(screen.queryByText(/Planner and specialists are working/i)).not.toBeInTheDocument();
      // The thread refreshed (the server may still have completed it).
      await waitFor(() => expect(conversations.listMessages).toHaveBeenCalled());
      // Draft preserved for retry.
      expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("stalled question");
      // The write queue is RELEASED (the M09 cascade root cause): a new
      // write enqueued after the abort runs immediately instead of
      // starving behind the stalled turn's FIFO entry.
      let queueReleased = false;
      await act(async () => {
        void enqueueWrite(async () => {
          queueReleased = true;
        }).catch(() => undefined);
        await vi.advanceTimersByTimeAsync(10);
      });
      expect(queueReleased).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("Mission 10 §4: a provider failure refreshes the roster so the live governance state shows", async () => {
    // The roster chain is armed BEFORE render: the mount consumes the
    // healthy roster; the post-failure refresh consumes the degraded one
    // (the circuit opened by the real failure). Both are consumed in-test
    // so no once-implementation leaks into later tests.
    vi.mocked(aiApi.models)
      .mockResolvedValueOnce([freeModel()])
      .mockResolvedValueOnce([
        freeModel({
          governance_state: "degraded",
          circuit_state: "open",
          provider_status: "operational",
        }),
      ]);
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "failing question");
    vi.mocked(aiApi.agentTurn).mockRejectedValueOnce(
      new ApiError({ status: 503, code: "ai_rate_limited", message: "all eligible free models failed", retryAfter: 120 }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    // The failure surfaces with the platform's own message...
    await waitFor(() =>
      expect(screen.getByText(/all eligible free models failed/i)).toBeInTheDocument(),
    );
    // ...and the roster was re-fetched: the degraded state now renders.
    await waitFor(() => expect(screen.getByText("circuit open")).toBeInTheDocument());
    expect(vi.mocked(aiApi.models).mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("surfaces agent-turn failures with their platform error code and keeps the draft", async () => {
    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole("button", { name: "✦ Ask AI" }));
    await userEvent.type(screen.getByLabelText("Message"), "another question");
    vi.mocked(aiApi.agentTurn).mockRejectedValueOnce(
      new ApiError({ status: 503, code: "ai_provider_failure", message: "provider failed" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Ask AI" }));

    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/provider failed/i)).toBeInTheDocument();
    // Draft preserved so the user can retry without retyping.
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("another question");
  });
});

describe("ConversationView evidence comparison (Mission 05 §6)", () => {
  const strategyMessage = (id: string, action: "BUY" | "SELL" | "WAIT", strength: string, candles: number) => {
    const mission = strategyMissionFixture();
    mission.mission_id = id;
    mission.summary = {
      ...mission.summary,
      kind: "trend_following",
      signal: {
        ...mission.summary.signal,
        action,
        regime_assessment: action === "WAIT" ? "insufficient structure" : "confirmed trend",
        evidence: {
          ...mission.summary.signal.evidence,
          evidence_strength: strength,
          evidence_strength_reason: `strength ${strength} reason`,
        },
        window: {
          ...mission.summary.signal.window,
          closed_candles: candles,
        },
      },
    };
    return messageFixture(id, "cnv_a", "tool", JSON.stringify(mission), {
      kind: "strategy_mission",
      mission_id: id,
    });
  };

  it("compares two strategy outputs side by side WITHOUT flattening disagreements", async () => {
    vi.mocked(conversations.listMessages).mockResolvedValue({
      items: [
        messageFixture("msg_u", "cnv_a", "user", "compare these"),
        strategyMessage("msg_s1", "BUY", "moderate", 120),
        strategyMessage("msg_s2", "WAIT", "weak", 9),
      ],
      limit: 200,
      offset: 0,
    });
    renderWithProviders(<ConversationView />);
    await waitFor(() =>
      expect(screen.getAllByRole("button", { name: "⇄ Compare" }).length).toBe(2),
    );

    // One pinned: hint shown, no panel yet.
    await userEvent.click(screen.getAllByRole("button", { name: "⇄ Compare" })[0]);
    expect(screen.getByText(/One strategy output pinned for comparison/i)).toBeInTheDocument();

    // Two pinned: the comparison panel renders with explicit disagreements.
    // (The first button relabelled to "✓ In comparison", so exactly one
    // "⇄ Compare" remains — click it.)
    await userEvent.click(screen.getByRole("button", { name: "⇄ Compare" }));
    expect(screen.getByRole("table", { name: "Side-by-side strategy outputs" })).toBeInTheDocument();
    expect(screen.getByText(/Action disagreement: run A concludes BUY, run B concludes WAIT/i)).toBeInTheDocument();
    expect(screen.getByText(/Evidence strength differs: moderate vs weak/i)).toBeInTheDocument();
    expect(screen.getByText(/Different data windows: 120 vs 9/i)).toBeInTheDocument();
    expect(
      screen.getByText(/this view computes no combined recommendation/i),
    ).toBeInTheDocument();

    // Clear returns to the plain thread.
    await userEvent.click(screen.getByRole("button", { name: "Clear comparison" }));
    expect(
      screen.queryByRole("table", { name: "Side-by-side strategy outputs" }),
    ).not.toBeInTheDocument();
  });

  it("marks a job overdue honestly when the worker's next_run_at has passed", async () => {
    vi.mocked(missionJobs.enqueue).mockResolvedValue({
      ...{
        job_id: "job_od",
        workflow: "research_question",
        status: "queued",
        attempts: 0,
        max_attempts: 3,
        idempotency_key: null,
        trace_id: null,
        mission_id: null,
        failure: null,
        next_run_at: "2020-01-01T00:00:00Z", // long past
        created_at: "2020-01-01T00:00:00Z",
        started_at: null,
        finished_at: null,
        mission: null,
      },
    });
    vi.mocked(missionJobs.get).mockResolvedValue({
      job_id: "job_od",
      workflow: "research_question",
      status: "queued",
      attempts: 0,
      max_attempts: 3,
      idempotency_key: null,
      trace_id: null,
      mission_id: null,
      failure: null,
      next_run_at: "2020-01-01T00:00:00Z",
      created_at: "2020-01-01T00:00:00Z",
      started_at: null,
      finished_at: null,
      mission: null,
    });

    renderWithProviders(<ConversationView />);
    await waitFor(() => expect(screen.getAllByText("EURUSD research").length).toBeGreaterThan(0));
    await userEvent.click(screen.getByRole("button", { name: "Math" }));
    await userEvent.click(screen.getByLabelText("Background"));
    await userEvent.type(screen.getByLabelText("Message"), "overdue check\n10 / 2");
    await userEvent.click(screen.getByRole("button", { name: "Run research" }));

    await waitFor(() => expect(screen.getByText("overdue")).toBeInTheDocument());
    // The title carries the honest derivation (the platform's own field).
    const overdueChip = screen.getByText("overdue", { exact: true });
    expect(overdueChip.getAttribute("title")).toMatch(
      /next_run_at .* has passed while this job is still queued/i,
    );
  });
});
