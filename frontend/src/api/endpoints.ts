/**
 * Endpoint wrappers — one function per platform API the workstation uses.
 * Every call maps 1:1 onto a real route in src/moneypulator/api/routes/.
 */

import { ApiError, apiFetch, healthFetch } from "./client";
import type {
  AgentStatus,
  ApiKeyOut,
  Conversation,
  ListEnvelope,
  Memory,
  MemoryExport,
  Message,
  MessageRole,
  Mission,
  Notification,
  Readiness,
  SessionCreated,
  SessionOut,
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
