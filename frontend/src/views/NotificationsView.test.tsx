import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NotificationsView } from "./NotificationsView";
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
}));

import { auth, notifications } from "@/api/endpoints";
import { ApiError } from "@/api/client";

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
  vi.mocked(auth.whoami).mockResolvedValue(whoamiFixture());
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("NotificationsView", () => {
  it("lists notifications with unread styling and an unread counter", async () => {
    vi.mocked(notifications.list).mockResolvedValue({
      items: [
        {
          id: "ntf_1",
          kind: "mission_completed",
          title: "Mission completed",
          body: "research_question finished",
          data: null,
          read_at: null,
          created_at: "2025-01-02T10:00:00Z",
        },
        {
          id: "ntf_2",
          kind: "risk_limit",
          title: "Risk limit reached",
          body: "daily loss limit",
          data: null,
          read_at: "2025-01-01T10:00:00Z",
          created_at: "2025-01-01T09:00:00Z",
        },
      ],
      limit: 50,
      offset: 0,
    });
    renderWithProviders(<NotificationsView />);
    await waitFor(() => expect(screen.getByText("Mission completed")).toBeInTheDocument());
    expect(screen.getByText("Risk limit reached")).toBeInTheDocument();
    expect(screen.getByText("1 unread")).toBeInTheDocument();
    expect(screen.getByText("Mark read")).toBeInTheDocument();
  });

  it("marks a notification read only after the server confirms", async () => {
    vi.mocked(notifications.list)
      .mockResolvedValueOnce({
        items: [
          {
            id: "ntf_1",
            kind: "mission_completed",
            title: "Mission completed",
            body: "done",
            data: null,
            read_at: null,
            created_at: "2025-01-02T10:00:00Z",
          },
        ],
        limit: 50,
        offset: 0,
      })
      .mockResolvedValueOnce({
        items: [
          {
            id: "ntf_1",
            kind: "mission_completed",
            title: "Mission completed",
            body: "done",
            data: null,
            read_at: "2025-01-02T10:05:00Z",
            created_at: "2025-01-02T10:00:00Z",
          },
        ],
        limit: 50,
        offset: 0,
      });
    vi.mocked(notifications.markRead).mockResolvedValue(undefined);

    renderWithProviders(<NotificationsView />);
    await waitFor(() => expect(screen.getByText("Mark read")).toBeInTheDocument());
    await userEvent.click(screen.getByText("Mark read"));

    await waitFor(() => expect(notifications.markRead).toHaveBeenCalledWith("ntf_1"));
    // After server confirmation the list is reloaded from the source.
    await waitFor(() => expect(screen.queryByText("Mark read")).not.toBeInTheDocument());
  });

  it("surfaces API failures with a retry affordance", async () => {
    vi.mocked(notifications.list).mockRejectedValueOnce(
      new ApiError({ status: 0, code: "network_error", message: "down" }),
    );
    renderWithProviders(<NotificationsView />);
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/Cannot reach the Moneypulator server/)).toBeInTheDocument();
  });
});
