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
