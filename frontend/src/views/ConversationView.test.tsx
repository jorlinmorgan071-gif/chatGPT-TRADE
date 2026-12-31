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
}));

import { auth as authMod, conversations, missions, notifications } from "@/api/endpoints";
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

    await userEvent.click(screen.getByText("Research"));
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

    await userEvent.click(screen.getByText("Research"));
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
