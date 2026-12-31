import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryView } from "./MemoryView";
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

import { auth, memories } from "@/api/endpoints";
import { ApiError } from "@/api/client";
import type { Memory } from "@/api/types";

const memoryA: Memory = {
  id: "mem_1",
  kind: "note",
  title: "Risk rules",
  content: "Max 1% risk per position",
  tags: ["risk"],
  importance: 8,
  source: "api",
  created_at: "2025-01-01T10:00:00Z",
  updated_at: "2025-01-01T10:00:00Z",
};

beforeEach(() => {
  clearSessionStorage();
  seedSession();
  vi.clearAllMocks();
  vi.mocked(auth.whoami).mockResolvedValue(whoamiFixture());
  vi.mocked(memories.search).mockResolvedValue({ items: [memoryA], limit: 50, offset: 0 });
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("MemoryView", () => {
  it("lists memories from the API with kind and tags", async () => {
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());
    expect(screen.getByText("Max 1% risk per position")).toBeInTheDocument();
    expect(screen.getByText("#risk")).toBeInTheDocument();
    expect(memories.search).toHaveBeenCalled();
  });

  it("searches with the query parameters the user typed", async () => {
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());

    await userEvent.type(screen.getByLabelText("Search memories"), "risk");
    await waitFor(() => {
      expect(memories.search).toHaveBeenLastCalledWith(
        expect.objectContaining({ q: "risk" }),
      );
    });
  });

  it("creates a memory through the API after filling the form", async () => {
    vi.mocked(memories.create).mockResolvedValue({
      ...memoryA,
      id: "mem_2",
      title: "Session review",
      content: "Kept stops honest",
    });
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());

    await userEvent.click(screen.getByText("+ New memory"));
    await userEvent.type(screen.getByLabelText("Title"), "Session review");
    await userEvent.type(screen.getByLabelText("Content"), "Kept stops honest");
    await userEvent.click(screen.getByText("Save"));

    await waitFor(() =>
      expect(memories.create).toHaveBeenCalledWith(
        expect.objectContaining({ title: "Session review", kind: "note" }),
      ),
    );
    await waitFor(() => expect(screen.getByText("Session review")).toBeInTheDocument());
  });

  it("corrects a memory via PATCH and renders the server's response", async () => {
    vi.mocked(memories.update).mockResolvedValue({
      ...memoryA,
      content: "Max 0.5% risk per position",
    });
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Correct"));
    const content = screen.getByLabelText("Content");
    await userEvent.clear(content);
    await userEvent.type(content, "Max 0.5% risk per position");
    await userEvent.click(screen.getByText("Save correction"));

    await waitFor(() =>
      expect(memories.update).toHaveBeenCalledWith("mem_1", expect.objectContaining({
        content: "Max 0.5% risk per position",
      })),
    );
    // UI shows the server-confirmed value.
    await waitFor(() => expect(screen.getByText("Max 0.5% risk per position")).toBeInTheDocument());
  });

  it("requires explicit confirmation before a destructive delete", async () => {
    vi.mocked(memories.delete).mockResolvedValue(undefined);
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Delete"));
    // Confirmation dialog appears; nothing deleted yet.
    expect(memories.delete).not.toHaveBeenCalled();
    expect(screen.getByText(/Delete permanently/)).toBeInTheDocument();

    await userEvent.click(screen.getByText("Delete permanently"));
    await waitFor(() => expect(memories.delete).toHaveBeenCalledWith("mem_1"));
    // Removed from the list only after the server confirmed.
    await waitFor(() => expect(screen.queryByText("Risk rules")).not.toBeInTheDocument());
  });

  it("keeps the memory listed when the server rejects the delete", async () => {
    vi.mocked(memories.delete).mockRejectedValue(
      new ApiError({ status: 500, code: "internal_error", message: "boom", traceId: "req_5" }),
    );
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Delete"));
    await userEvent.click(screen.getByText("Delete permanently"));

    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText("Risk rules")).toBeInTheDocument();
  });

  it("exports the memory store from the real export endpoint", async () => {
    vi.mocked(memories.exportAll).mockResolvedValue({
      user_id: "usr_1",
      count: 1,
      memories: [memoryA],
    });
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("Risk rules")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Export JSON"));
    await waitFor(() => expect(memories.exportAll).toHaveBeenCalled());
  });

  it("renders an honest empty state when no memories match", async () => {
    vi.mocked(memories.search).mockResolvedValue({ items: [], limit: 50, offset: 0 });
    renderWithProviders(<MemoryView />);
    await waitFor(() => expect(screen.getByText("No memories found")).toBeInTheDocument());
  });
});
