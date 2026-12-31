/**
 * Typed API models — mirror the platform's OpenAPI schemas
 * (src/moneypulator/api/schemas.py). The backend is the single source of
 * truth; unknown fields must be ignored (api-conventions.md, versioning).
 */

export type ISODate = string;

export interface ListEnvelope<T> {
  items: T[];
  limit: number;
  offset: number;
}

// --------------------------------------------------------------------- //
// Auth
// --------------------------------------------------------------------- //

export interface WhoAmI {
  user_id: string;
  username: string;
  role: string;
  permissions: string[];
  via: string;
  expires_at: ISODate | null;
}

export interface SessionCreated {
  session_id: string;
  /** Shown once — kept in memory only for the life of the browser tab. */
  token: string;
  expires_at: ISODate;
}

export interface SessionOut {
  id: string;
  created_at: ISODate;
  expires_at: ISODate;
  revoked_at: ISODate | null;
  last_seen_at: ISODate | null;
}

export interface ApiKeyOut {
  id: string;
  key_id: string;
  label: string;
  revoked_at: ISODate | null;
  created_at: ISODate;
  last_used_at: ISODate | null;
}

// --------------------------------------------------------------------- //
// Conversations & messages
// --------------------------------------------------------------------- //

export type MessageRole = "user" | "assistant" | "system" | "tool";

export interface Conversation {
  id: string;
  title: string;
  status: string;
  created_at: ISODate;
  updated_at: ISODate;
}

export interface Message {
  id: string;
  conversation_id: string;
  role: MessageRole;
  content: string;
  metadata: Record<string, unknown> | null;
  created_at: ISODate;
}

// --------------------------------------------------------------------- //
// Memory
// --------------------------------------------------------------------- //

export type MemoryKind =
  | "note"
  | "preference"
  | "investigation"
  | "analysis"
  | "decision"
  | "journal";

export const MEMORY_KINDS: readonly MemoryKind[] = [
  "note",
  "preference",
  "investigation",
  "analysis",
  "decision",
  "journal",
] as const;

export interface Memory {
  id: string;
  kind: MemoryKind;
  title: string;
  content: string;
  tags: string[];
  importance: number;
  source: string;
  created_at: ISODate;
  updated_at: ISODate;
}

export interface MemoryExport {
  user_id: string;
  count: number;
  memories: Memory[];
}

// --------------------------------------------------------------------- //
// Agents & tools
// --------------------------------------------------------------------- //

export interface AgentStatus {
  agent_id: string;
  name: string;
  description: string;
  capabilities: string[];
  version: string;
  status: string;
  is_builtin: boolean;
  execution_count: number;
  failure_count: number;
  registered_at: ISODate;
  last_heartbeat_at: ISODate | null;
}

export interface ToolStatus {
  name: string;
  description: string;
  /** operational | unconfigured | unavailable — rendered truthfully. */
  status: string;
  required_permissions: string[];
  input_schema: Record<string, unknown>;
}

export interface ToolInvocation {
  tool: string;
  status: string;
  output: Record<string, unknown>;
}

// --------------------------------------------------------------------- //
// Missions
// --------------------------------------------------------------------- //

export type MissionStatus = "succeeded" | "partial" | "failed" | "running";

export interface TaskOutcome {
  task_key: string;
  capability: string;
  status: string;
  assigned_agent: string | null;
  attempts: number;
  output: Record<string, unknown> | null;
  error: { message?: string; code?: string; [k: string]: unknown } | null;
  duration_ms: number | null;
}

export interface Mission {
  mission_id: string;
  workflow: string;
  status: MissionStatus;
  trace_id: string;
  input: Record<string, unknown> | null;
  summary: {
    question?: string;
    answers?: Record<string, number>;
    cross_check_conflicts?: unknown[];
    memory?: { count: number; memories: { title: string; content: string }[] };
    computed_count?: number;
    [k: string]: unknown;
  } | null;
  error_count: number;
  created_at: ISODate | null;
  finished_at: ISODate | null;
  tasks: TaskOutcome[];
}

export interface WorkflowInfo {
  name: string;
  description: string;
}

// --------------------------------------------------------------------- //
// Telemetry
// --------------------------------------------------------------------- //

export interface Notification {
  id: string;
  kind: string;
  title: string;
  body: string;
  data: Record<string, unknown> | null;
  read_at: ISODate | null;
  created_at: ISODate;
}

export interface Readiness {
  status: "ready" | "degraded" | "not_ready";
  components: Record<string, { status: string; [k: string]: unknown }>;
  [k: string]: unknown;
}

// --------------------------------------------------------------------- //
// Error envelope (error-handling.md — single shape for every failure)
// --------------------------------------------------------------------- //

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown> | null;
    trace_id: string;
  };
}

// --------------------------------------------------------------------- //
// Mission 03: market data (Binance provider via platform tools)
// --------------------------------------------------------------------- //

/** Canonical platform timeframes — the only values the backend accepts. */
export const TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];

export interface Candle {
  opened_at: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  /** false while the candle is still forming (provider-truthful). */
  complete: boolean;
}

export interface QuoteResult {
  instrument: string;
  bid: number;
  ask: number;
  mid: number;
  timestamp: string;
  provider: string;
  quality: string;
  inserted: boolean;
}

export interface CandlesResult {
  instrument: string;
  timeframe: string;
  provider: string;
  candles: Candle[];
  freshness: {
    count: number;
    inserted_count: number;
    skipped_count: number;
    latest_opened_at: string | null;
    latest_complete: boolean | null;
  };
}

export interface MarketHealth {
  provider: string | null;
  status: string;
  detail: string;
  streaming: boolean;
  polling_only: boolean;
  state?: string;
  consecutive_failures?: number;
  last_success_at?: string | null;
  circuit_open_until?: string | null;
  clock_drift_seconds?: number;
  note?: string;
  /** Cross-provider semantics (Eurelia fb42950): what this provider's
   *  data IS — a two-sided executable book vs a single published
   *  reference rate; whether it is intraday. Rendered, never guessed. */
  quote_type?: "two_sided_book" | "single_rate_reference" | string;
  executable_pricing?: boolean;
  intraday?: boolean;
  /** Honest stream-layer description (distinct from adapter transport). */
  stream_layer?: string;
  /** The live stream dashboard, when the platform runs a stream manager. */
  stream?: {
    running?: boolean;
    connected?: boolean;
    transport?: string;
    connect_attempts?: number;
    reconnects?: number;
    last_connected_at?: string | null;
    last_message_at?: string | null;
    last_error?: string | null;
    messages?: number;
    quotes_persisted?: number;
    candles_persisted?: number;
    sequence_gaps?: number;
    backfills?: number;
    dropped_events?: number;
    subscriptions?: { instrument?: string; timeframe?: string | null; stream?: string; holders?: number }[];
    [k: string]: unknown;
  } | null;
  [k: string]: unknown;
}

// --------------------------------------------------------------------- //
// Strategy research (Zhimski)
// --------------------------------------------------------------------- //

export interface StrategyParameterSpec {
  default: number;
  minimum: number;
  maximum: number;
  [k: string]: unknown;
}

export interface StrategyDescriptor {
  kind: string;
  name: string;
  version: string;
  description: string;
  /** Regime -> fitness note, e.g. { up: "designed regime", ranging: "unfit - whipsaw risk" }. */
  regime_fit: Record<string, string>;
  /** Structured requirements: min_closed_candles, requires_volume, indicators[]. */
  data_requirements: Record<string, unknown>;
  parameters: Record<string, StrategyParameterSpec>;
  [k: string]: unknown;
}

export interface StrategyCatalog {
  count: number;
  strategies: StrategyDescriptor[];
  note: string;
}

export interface StrategyEvidence {
  observed_facts: string[];
  calculations: string[];
  interpretations: string[];
  hypotheses: string[];
  missing_inputs: string[];
  conflicting_evidence: string[];
  evidence_strength: "strong" | "moderate" | "weak";
  evidence_strength_reason: string;
  probability: null;
  probability_note: string;
}

export interface StrategyDecision {
  action: "BUY" | "SELL" | "WAIT";
  strategy_kind: string;
  strategy_version: string;
  regime_assessment: string;
  entry: number | null;
  stop: number | null;
  target: number | null;
  parameters: Record<string, number>;
  window: {
    closed_candles: number;
    first_opened_at: string;
    last_opened_at: string;
    incomplete_last_excluded: boolean;
  };
  evidence: StrategyEvidence;
  limitations: string[];
  invalidation: string;
  notes: string[];
  deterministic: boolean;
}

export interface BacktestSlim {
  trade_count: number | null;
  rejected_orders: number;
  final_equity: number | string | null;
  initial_equity: number | string | null;
  metrics: Record<string, number> | null;
  benchmark_buy_hold_pct: number | null;
  catalog_version: string | null;
  [k: string]: unknown;
}

/** strategy_research mission summary (workflow aggregate). */
export interface StrategyResearchSummary {
  kind: string;
  signal: StrategyDecision | null;
  deterministic_consistency: boolean | null;
  backtest: BacktestSlim | null;
  task_failures: { task: string; code: string | null; detail?: string }[];
  limitations: string[];
  completed_at: string;
}

// --------------------------------------------------------------------- //
// Paper trading (demo accounts, missions, risk limits) — SIMULATED
// --------------------------------------------------------------------- //

export interface DemoAccount {
  id: string;
  label: string;
  currency: string;
  starting_balance: number;
  current_balance: number;
  status: string;
  created_at: string;
  ledger: string;
  execution: string;
}

export interface DemoMission {
  id: string;
  name: string;
  demo_account_id: string;
  strategy: {
    name: string;
    version: string;
    engine_available: boolean;
  };
  config: Record<string, unknown>;
  state: "paused" | "running" | "completed" | "cancelled" | string;
  state_reason: string;
  started_at: string | null;
  ended_at: string | null;
  last_tick_at: string | null;
  execution_gate: {
    broker: string;
    scheduler: string;
  };
  created_at: string;
  events?: { kind: string; payload: Record<string, unknown>; occurred_at: string }[];
}

export interface RiskLimits {
  [k: string]: unknown;
}

export interface DemoOrder {
  [k: string]: unknown;
}

// --------------------------------------------------------------------- //
// Price alert rules (Eurelia)
// --------------------------------------------------------------------- //

export type AlertKind = "price_above" | "price_below" | "percent_change";

export interface AlertRule {
  id: string;
  instrument: string;
  kind: AlertKind;
  threshold: number;
  window_minutes: number;
  cooldown_seconds: number;
  status: string;
  last_triggered_at: string | null;
  last_value: number | null;
}

export interface AlertsEvaluation {
  evaluated: number;
  triggered: number;
  results: {
    rule_id: string;
    instrument: string;
    kind: string;
    triggered: boolean;
    value: number | null;
    note?: string;
    [k: string]: unknown;
  }[];
}

// --------------------------------------------------------------------- //
// Async mission jobs (worker)
// --------------------------------------------------------------------- //

export interface MissionJob {
  job_id: string;
  workflow: string;
  status: string;
  attempts: number;
  max_attempts: number;
  idempotency_key: string | null;
  trace_id: string | null;
  mission_id: string | null;
  failure: Record<string, unknown> | null;
  next_run_at: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  mission: Record<string, unknown> | null;
}
