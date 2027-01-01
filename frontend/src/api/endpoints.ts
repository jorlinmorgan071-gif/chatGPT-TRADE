/**
 * Endpoint wrappers — one function per platform API the workstation uses.
 * Every call maps 1:1 onto a real route in src/moneypulator/api/routes/.
 */

import { ApiError, apiFetch, enqueueWrite, healthFetch } from "./client";
import type {
  AgentStatus,
  AlertRule,
  AlertsEvaluation,
  ApiKeyOut,
  CandlesResult,
  Conversation,
  DemoAccount,
  DemoMission,
  DemoOrder,
  ListEnvelope,
  MarketHealth,
  Memory,
  MemoryExport,
  Message,
  MessageRole,
  Mission,
  MissionJob,
  Notification,
  QuoteResult,
  Readiness,
  RiskLimits,
  SessionCreated,
  SessionOut,
  StrategyCatalog,
  StrategyResearchSummary,
  ToolInvocation,
  ToolStatus,
  WhoAmI,
  WorkflowInfo,
} from "./types";

// ----------------------------- Auth ----------------------------------- //

export const auth = {
  whoami: () => apiFetch<WhoAmI>("/auth/whoami"),
  listSessions: () => apiFetch<SessionOut[]>("/auth/sessions"),
  revokeSession: (id: string) =>
    apiFetch<void>(`/auth/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  listApiKeys: () => apiFetch<ApiKeyOut[]>("/auth/api-keys"),
  revokeApiKey: (keyId: string) =>
    apiFetch<void>(`/auth/api-keys/${encodeURIComponent(keyId)}`, { method: "DELETE" }),
};

/**
 * Mint an interactive session from an API key, against
 * `POST /api/v1/auth/sessions` — which authenticates the *api key itself*
 * through the bearer header (api-conventions.md). The api key never leaves
 * memory; only the resulting session token is retained.
 */
export async function loginWithApiKey(apiKey: string): Promise<SessionCreated> {
  // Session creation writes server-side: serialized with every other
  // write (see the concurrency policy note in client.ts).
  return enqueueWrite(async () => {
  let response: Response;
  try {
    response = await fetch("/api/v1/auth/sessions", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${apiKey.trim()}`,
        "Content-Type": "application/json",
      },
      body: "{}",
    });
  } catch {
    throw new ApiError({
      status: 0,
      code: "network_error",
      message: "Could not reach the server.",
    });
  }
  const text = await response.text();
  const parsed = text ? (JSON.parse(text) as { error?: Record<string, unknown> } | null) : null;
  if (!response.ok) {
    const e = parsed?.error as
      | { code?: string; message?: string; details?: Record<string, unknown> | null; trace_id?: string }
      | undefined;
    throw new ApiError({
      status: response.status,
      code: e?.code ?? `http_${response.status}`,
      message: e?.message ?? "Sign-in failed.",
      details: e?.details ?? null,
      traceId: e?.trace_id ?? null,
    });
  }
  return parsed as unknown as SessionCreated;
  });
}

// ------------------------ Conversations -------------------------------- //

export const conversations = {
  create: (title: string) =>
    apiFetch<Conversation>("/conversations", { method: "POST", body: { title } }),
  list: (limit = 50, offset = 0) =>
    apiFetch<ListEnvelope<Conversation>>(
      `/conversations?limit=${limit}&offset=${offset}`,
    ),
  get: (id: string) => apiFetch<Conversation>(`/conversations/${encodeURIComponent(id)}`),
  addMessage: (
    conversationId: string,
    role: MessageRole,
    content: string,
    metadata?: Record<string, unknown>,
  ) =>
    apiFetch<Message>(`/conversations/${encodeURIComponent(conversationId)}/messages`, {
      method: "POST",
      body: { role, content, metadata },
    }),
  listMessages: (conversationId: string, limit = 200, offset = 0) =>
    apiFetch<ListEnvelope<Message>>(
      `/conversations/${encodeURIComponent(conversationId)}/messages?limit=${limit}&offset=${offset}`,
    ),
};

// --------------------------- Memory ------------------------------------ //

export interface MemoryQuery {
  q?: string;
  kind?: string;
  tag?: string;
  limit?: number;
  offset?: number;
}

export const memories = {
  search: (query: MemoryQuery = {}) => {
    const params = new URLSearchParams();
    if (query.q) params.set("q", query.q);
    if (query.kind) params.set("kind", query.kind);
    if (query.tag) params.set("tag", query.tag);
    params.set("limit", String(query.limit ?? 50));
    params.set("offset", String(query.offset ?? 0));
    return apiFetch<ListEnvelope<Memory>>(`/memories?${params.toString()}`);
  },
  create: (body: {
    title: string;
    content: string;
    kind: string;
    tags: string[];
    importance: number;
  }) => apiFetch<Memory>("/memories", { method: "POST", body }),
  update: (
    id: string,
    body: Partial<{
      title: string;
      content: string;
      kind: string;
      tags: string[];
      importance: number;
    }>,
  ) =>
    apiFetch<Memory>(`/memories/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  delete: (id: string) =>
    apiFetch<void>(`/memories/${encodeURIComponent(id)}`, { method: "DELETE" }),
  exportAll: () => apiFetch<MemoryExport>("/memories/export"),
};

// ------------------------ Agents & tools ------------------------------- //

export const agents = {
  list: () => apiFetch<AgentStatus[]>("/agents"),
};

export const tools = {
  list: () => apiFetch<ToolStatus[]>("/tools"),
  invoke: (name: string, input: Record<string, unknown>) =>
    apiFetch<ToolInvocation>(`/tools/${encodeURIComponent(name)}/invoke`, {
      method: "POST",
      body: { input },
    }),
};

// --------------------------- Missions ---------------------------------- //

export const missions = {
  listWorkflows: () => apiFetch<WorkflowInfo[]>("/missions/workflows"),
  run: (workflow: string, input: Record<string, unknown>) =>
    apiFetch<Mission>("/missions", { method: "POST", body: { workflow, input } }),
  list: (limit = 50, offset = 0) =>
    apiFetch<ListEnvelope<Mission>>(`/missions?limit=${limit}&offset=${offset}`),
  get: (id: string) => apiFetch<Mission>(`/missions/${encodeURIComponent(id)}`),
};

// ------------------------- Telemetry ----------------------------------- //

export const notifications = {
  list: (limit = 50) =>
    apiFetch<ListEnvelope<Notification>>(`/notifications?limit=${limit}`),
  markRead: (id: string) =>
    apiFetch<void>(`/notifications/${encodeURIComponent(id)}/read`, { method: "POST" }),
};

export const health = {
  readiness: () => healthFetch<Readiness>("/health/ready"),
};

// ---------------------- Mission 03: market data ------------------------ //

export const market = {
  quote: (instrument: string) =>
    tools.invoke("market.quote", { instrument }) as Promise<
      ToolInvocation & { output: QuoteResult }
    >,
  candles: (instrument: string, timeframe: string, limit = 200) =>
    tools.invoke("market.candles", { instrument, timeframe, limit }) as Promise<
      ToolInvocation & { output: CandlesResult }
    >,
  health: () =>
    tools.invoke("market.health", {}) as Promise<
      ToolInvocation & { output: MarketHealth }
    >,
};

// ------------------- Mission 03: strategy research --------------------- //

export const strategy = {
  catalog: () =>
    tools.invoke("strategy.list", {}) as Promise<
      ToolInvocation & { output: StrategyCatalog }
    >,
};

/** Caller-supplied instrument contract (the platform validates it). */
export interface InstrumentSpecInput {
  symbol: string;
  asset_class: string;
  base: string | null;
  quote: string | null;
  contract_size: string;
  tick_size: string;
  pip_size: string;
  lot_step: string;
  min_volume: string;
  max_volume: string;
  price_precision: number;
  volume_precision: number;
  account_currency: string;
  quote_to_account_rate: string | null;
}

/** Run the real strategy_research workflow over caller-fetched candles. */
export function runStrategyResearch(input: {
  kind: string;
  candles: { opened_at: string; open: number; high: number; low: number; close: number; volume: number; complete: boolean }[];
  instrument: InstrumentSpecInput;
  params?: Record<string, number>;
  initial_equity?: string;
  risk_pct?: string;
  cross_check?: boolean;
}): Promise<StrategyResearchMission> {
  return missions.run(
    "strategy_research",
    input as unknown as Record<string, unknown>,
  ) as unknown as Promise<StrategyResearchMission>;
}

/** A Mission whose summary is the strategy_research aggregate. */
export type StrategyResearchMission = Omit<Mission, "summary"> & {
  summary: StrategyResearchSummary | null;
};

// -------------------- Mission 03: paper trading ------------------------ //

export const paper = {
  createAccount: (starting_balance: number, currency: string, label: string) =>
    tools.invoke("demo.account.create", { starting_balance, currency, label }) as Promise<
      ToolInvocation & { output: DemoAccount }
    >,
  listAccounts: () =>
    tools.invoke("demo.account.list", {}) as Promise<
      ToolInvocation & { output: { accounts: DemoAccount[]; count: number } }
    >,
  listOrders: (demo_account_id?: string) =>
    tools.invoke("demo.orders.list", demo_account_id ? { demo_account_id } : {}) as Promise<
      ToolInvocation & { output: { orders: DemoOrder[]; [k: string]: unknown } }
    >,
  listPositions: (demo_account_id?: string) =>
    tools.invoke("demo.positions.list", demo_account_id ? { demo_account_id } : {}) as Promise<
      ToolInvocation & { output: { positions: DemoOrder[]; [k: string]: unknown } }
    >,
  getRiskLimits: () =>
    tools.invoke("risk.limits.get", {}) as Promise<
      ToolInvocation & { output: RiskLimits }
    >,
  setRiskLimits: (limits: Record<string, unknown>) =>
    tools.invoke("risk.limits.set", limits) as Promise<
      ToolInvocation & { output: RiskLimits }
    >,
  emergencyStop: (activate: boolean, reason: string) =>
    tools.invoke("risk.emergency_stop", { activate, reason }) as Promise<
      ToolInvocation & { output: Record<string, unknown> }
    >,
};

export const demoMissions = {
  create: (input: {
    demo_account_id: string;
    name: string;
    strategy_name: string;
    strategy_version?: string;
    config?: Record<string, unknown>;
  }) => tools.invoke("demo.mission.create", input) as Promise<
    ToolInvocation & { output: DemoMission }
  >,
  get: (mission_id: string, include_events = true) =>
    tools.invoke("demo.mission.get", { mission_id, include_events }) as Promise<
      ToolInvocation & { output: DemoMission }
    >,
  list: (limit = 100) =>
    tools.invoke("demo.mission.list", { limit }) as Promise<
      ToolInvocation & { output: { missions: DemoMission[]; count: number } }
    >,
  pause: (mission_id: string, reason = "") =>
    tools.invoke("demo.mission.pause", { mission_id, reason }) as Promise<
      ToolInvocation & { output: DemoMission }
    >,
  resume: (mission_id: string, reason = "") =>
    tools.invoke("demo.mission.resume", { mission_id, reason }) as Promise<
      ToolInvocation & { output: DemoMission }
    >,
  cancel: (mission_id: string, reason = "") =>
    tools.invoke("demo.mission.cancel", { mission_id, reason }) as Promise<
      ToolInvocation & { output: DemoMission }
    >,
  tick: (mission_id: string) =>
    tools.invoke("demo.mission.tick", { mission_id }) as Promise<
      ToolInvocation & { output: DemoMission & Record<string, unknown> }
    >,
  /** Eurelia's build: transition to running AND schedule the first worker
   *  tick (Lin's durable queue) — the mission then advances via the worker.
   *  Absent on Lin's build (resume + manual ticks there); probe before use. */
  start: (mission_id: string, reason = "started from workstation") =>
    tools.invoke("demo.mission.start", { mission_id, reason }) as Promise<
      ToolInvocation & { output: DemoMission & Record<string, unknown> }
    >,
};

// ------------------- Mission 03: price alert rules --------------------- //

export const alertRules = {
  set: (input: {
    instrument: string;
    kind: string;
    threshold: number;
    window_minutes?: number;
    cooldown_seconds?: number;
  }) => tools.invoke("alerts.rule.set", input) as Promise<
    ToolInvocation & { output: AlertRule }
  >,
  list: () =>
    tools.invoke("alerts.rules.list", {}) as Promise<
      ToolInvocation & { output: { rules: AlertRule[]; count: number } }
    >,
  evaluate: () =>
    tools.invoke("alerts.evaluate", {}) as Promise<
      ToolInvocation & { output: AlertsEvaluation }
    >,
};

// ------------------- Mission 03: async mission jobs -------------------- //

export const missionJobs = {
  enqueue: (workflow: string, input: Record<string, unknown>) =>
    apiFetch<MissionJob>("/mission-jobs", { method: "POST", body: { workflow, input } }),
  list: (limit = 50) =>
    apiFetch<{ items: MissionJob[]; limit: number; offset: number }>(
      `/mission-jobs?limit=${limit}`,
    ),
  get: (jobId: string) => apiFetch<MissionJob>(`/mission-jobs/${encodeURIComponent(jobId)}`),
  cancel: (jobId: string) =>
    apiFetch<MissionJob>(`/mission-jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    }),
};
