/**
 * Test helpers: render views inside the app's real providers with the API
 * layer mocked at the module boundary.
 */
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";
import { SessionProvider } from "@/state/session";

/** Seed a stored session so SessionProvider boots into the active stage. */
export function seedSession(token = "mps_test", sessionId = "ses_1"): void {
  sessionStorage.setItem("moneypulator.session.token", token);
  sessionStorage.setItem("moneypulator.session.id", sessionId);
}

export function clearSessionStorage(): void {
  sessionStorage.clear();
  localStorage.clear();
}

export function renderWithProviders(
  ui: ReactElement,
  { route = "/" }: { route?: string } = {},
) {
  return render(
    <SessionProvider>
      <MemoryRouter initialEntries={[route]}>{ui}</MemoryRouter>
    </SessionProvider>,
  );
}

export function whoamiFixture() {
  return {
    user_id: "usr_1",
    username: "trader",
    role: "user",
    permissions: [
      "conversations:read",
      "conversations:write",
      "memory:read",
      "memory:write",
      "missions:read",
      "missions:run",
      "tools:read",
      "tools:invoke",
      "notifications:read",
      "notifications:write",
    ],
    via: "session",
    expires_at: "2027-01-01T00:00:00Z",
  };
}

export const conversationFixture = (id: string, title: string) => ({
  id,
  title,
  status: "active",
  created_at: "2025-01-01T10:00:00Z",
  updated_at: "2025-01-02T10:00:00Z",
});

export const messageFixture = (
  id: string,
  conversationId: string,
  role: "user" | "assistant" | "system" | "tool",
  content: string,
  metadata: Record<string, unknown> | null = null,
) => ({
  id,
  conversation_id: conversationId,
  role,
  content,
  metadata,
  created_at: "2025-01-02T10:30:00Z",
});

export const missionFixture = () => ({
  mission_id: "msn_1",
  workflow: "research_question",
  status: "succeeded" as const,
  trace_id: "trc_1",
  input: null,
  summary: {
    question: "position sizing",
    answers: { "100000 * 0.01": 1000 },
    cross_check_conflicts: [],
    memory: { count: 1, memories: [{ title: "Risk rules", content: "1% max" }] },
    computed_count: 1,
  },
  error_count: 0,
  created_at: "2025-01-02T10:31:00Z",
  finished_at: "2025-01-02T10:31:01Z",
  tasks: [
    {
      task_key: "expr-0",
      capability: "math",
      status: "succeeded",
      assigned_agent: "analyst",
      attempts: 1,
      output: { expression: "100000 * 0.01", value: 1000 },
      error: null,
      duration_ms: 2,
    },
  ],
});
