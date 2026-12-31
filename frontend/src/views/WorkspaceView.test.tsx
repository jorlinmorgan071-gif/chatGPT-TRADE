import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { WorkspaceView } from "./WorkspaceView";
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

import { auth, missions, tools } from "@/api/endpoints";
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

function seedHonestStates() {
  vi.mocked(tools.list).mockResolvedValue([
    {
      name: "math.evaluate",
      description: "Deterministic arithmetic",
      status: "operational",
      required_permissions: ["tools:invoke"],
      input_schema: {},
    },
    {
      name: "market.quote",
      description: "Latest quote",
      status: "unconfigured",
      required_permissions: ["market:read"],
      input_schema: {},
    },
    {
      name: "market.candles",
      description: "Candles",
      status: "unconfigured",
      required_permissions: ["market:read"],
      input_schema: {},
    },
  ]);
  vi.mocked(missions.list).mockResolvedValue({ items: [], limit: 5, offset: 0 });
}

describe("WorkspaceView", () => {
  it("renders the market tools' honest unconfigured status", async () => {
    seedHonestStates();
    renderWithProviders(<WorkspaceView />);
    await waitFor(() => expect(screen.getByText("market.quote")).toBeInTheDocument());
    expect(screen.getAllByText("unconfigured").length).toBe(2);
    expect(screen.getByText("Market data not connected")).toBeInTheDocument();
  });

  it("shows the server's honest refusal when a quote is attempted while unconfigured", async () => {
    seedHonestStates();
    vi.mocked(tools.invoke).mockRejectedValue(
      new ApiError({
        status: 503,
        code: "tool_unconfigured",
        message: "market data provider not configured",
        details: { status: "unconfigured", hint: "set MONEYPULATOR_MARKET_DATA_*" },
        traceId: "req_m1",
      }),
    );
    renderWithProviders(<WorkspaceView />);
    await waitFor(() => expect(screen.getByText("Fetch quote")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Fetch quote"));

    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(screen.getByText(/not connected on the server yet/)).toBeInTheDocument();
    expect(screen.getByText(/market data provider not configured/)).toBeInTheDocument();
    expect(tools.invoke).toHaveBeenCalledWith("market.quote", { instrument: "EURUSD" });
  });

  it("renders a real quote when the tool is operational and invoked", async () => {
    seedHonestStates();
    vi.mocked(tools.invoke).mockResolvedValue({
      tool: "market.quote",
      status: "succeeded",
      output: { instrument: "EURUSD", bid: 1.0842, ask: 1.0844, mid: 1.0843 },
    });
    renderWithProviders(<WorkspaceView />);
    await waitFor(() => expect(screen.getByText("Fetch quote")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Fetch quote"));

    await waitFor(() => expect(screen.getByText("1.0843")).toBeInTheDocument());
    expect(screen.getByText("bid")).toBeInTheDocument();
    expect(screen.getByText("1.0842")).toBeInTheDocument();
  });

  it("computes position size through the real math.evaluate service", async () => {
    seedHonestStates();
    vi.mocked(tools.invoke).mockResolvedValue({
      tool: "math.evaluate",
      status: "succeeded",
      output: { value: 20000 },
    });
    renderWithProviders(<WorkspaceView />);
    await waitFor(() => expect(screen.getByText("Compute position size")).toBeInTheDocument());

    await userEvent.click(screen.getByText("Compute position size"));

    await waitFor(() => expect(screen.getByText("20,000")).toBeInTheDocument());
    const call = vi.mocked(tools.invoke).mock.calls.find(
      ([name]) => name === "math.evaluate",
    );
    expect(call).toBeDefined();
    expect(call![1].expression).toBe("(100000 * 1 / 100) / abs(1.085 - 1.08)");
    // The exact server-side expression is shown to the user.
    expect(screen.getByText(/\(100000 \* 1 \/ 100\) \/ abs\(1\.085 - 1\.08\)/)).toBeInTheDocument();
  });

  it("shows the server's validation error for malformed risk inputs", async () => {
    seedHonestStates();
    renderWithProviders(<WorkspaceView />);
    await waitFor(() => expect(screen.getByText("Compute position size")).toBeInTheDocument());

    const account = screen.getByLabelText("Account size");
    await userEvent.clear(account);
    await userEvent.type(account, "not-a-number");
    await userEvent.click(screen.getByText("Compute position size"));

    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(tools.invoke).not.toHaveBeenCalled();
  });

  it("validates chart intake files locally and states the analysis gap honestly", async () => {
    seedHonestStates();
    renderWithProviders(<WorkspaceView />);
    await waitFor(() =>
      expect(screen.getByText("Chart analysis not connected")).toBeInTheDocument(),
    );
    expect(screen.getByText(/it is not uploaded/i)).toBeInTheDocument();

    // A file above the size limit is rejected by client-side validation
    // before any preview (uploaded through the real input element).
    const input = screen.getByLabelText(/Drop a chart screenshot/i, { selector: "input" }) as HTMLInputElement;
    const oversized = new File([new ArrayBuffer(6 * 1024 * 1024)], "big.png", {
      type: "image/png",
    });
    await userEvent.upload(input, oversized);
    await waitFor(() => expect(screen.getByText(/the limit is 5 MB/)).toBeInTheDocument());

    // A wrong-format file is rejected as well (bypasses the file picker's
    // accept filter, exercising the change handler directly).
    fireEvent.change(input, {
      target: { files: [new File(["x"], "chart.gif", { type: "image/gif" })] },
    });
    await waitFor(() => expect(screen.getByText(/Unsupported format/)).toBeInTheDocument());
  });

  it("shows demo trading and real-money trading as not connected / disabled", async () => {
    seedHonestStates();
    renderWithProviders(<WorkspaceView />);
    await waitFor(() => expect(screen.getByText("Demo trading")).toBeInTheDocument());
    expect(screen.getByText("not connected")).toBeInTheDocument();
    expect(screen.getByText("Real-money trading")).toBeInTheDocument();
    expect(screen.getByText("disabled")).toBeInTheDocument();
  });
});
