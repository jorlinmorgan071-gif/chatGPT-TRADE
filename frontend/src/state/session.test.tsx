import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SessionProvider, useSession } from "./session";
import {
  ApiError,
} from "@/api/client";
import { clearSessionStorage, seedSession } from "@/test/utils";

// Mock the endpoint layer at module boundary.
vi.mock("@/api/endpoints", () => ({
  auth: {
    whoami: vi.fn(),
    revokeSession: vi.fn(),
    listSessions: vi.fn(),
    listApiKeys: vi.fn(),
    revokeApiKey: vi.fn(),
  },
  loginWithApiKey: vi.fn(),
}));

import { auth, loginWithApiKey } from "@/api/endpoints";

function Probe() {
  const { stage, whoami, expiredNotice, signIn, signOut } = useSession();
  return (
    <div>
      <span data-testid="stage">{stage}</span>
      <span data-testid="username">{whoami?.username ?? "—"}</span>
      <span data-testid="expired">{String(expiredNotice)}</span>
      <button
        onClick={() =>
          void signIn("mpk_k1.secret").catch(() => {
            /* expected in failure-path tests */
          })
        }
      >
        sign-in
      </button>
      <button onClick={() => void signOut()}>sign-out</button>
    </div>
  );
}

beforeEach(() => {
  clearSessionStorage();
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("SessionProvider", () => {
  it("shows anonymous when no stored session exists", async () => {
    vi.mocked(auth.whoami).mockResolvedValue({
      user_id: "usr_1",
      username: "trader",
      role: "user",
      permissions: [],
      via: "session",
      expires_at: null,
    });
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("anonymous"));
  });

  it("hydrates a stored session via whoami", async () => {
    seedSession();
    vi.mocked(auth.whoami).mockResolvedValue({
      user_id: "usr_1",
      username: "trader",
      role: "user",
      permissions: ["memory:read"],
      via: "session",
      expires_at: "2027-01-01T00:00:00Z",
    });
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("active"));
    expect(screen.getByTestId("username").textContent).toBe("trader");
  });

  it("drops the stored session when whoami rejects with 401", async () => {
    seedSession("mps_expired");
    vi.mocked(auth.whoami).mockRejectedValue(
      new ApiError({ status: 401, code: "unauthenticated", message: "expired" }),
    );
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("anonymous"));
    // The stale token must not survive.
    expect(sessionStorage.getItem("moneypulator.session.token")).toBeNull();
  });

  it("signs in: exchanges the api key for a session and hydrates identity", async () => {
    vi.mocked(loginWithApiKey).mockResolvedValue({
      session_id: "ses_9",
      token: "mps_new",
      expires_at: "2027-01-01T00:00:00Z",
    });
    vi.mocked(auth.whoami).mockResolvedValue({
      user_id: "usr_1",
      username: "fresh",
      role: "user",
      permissions: [],
      via: "session",
      expires_at: null,
    });
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("anonymous"));

    await userEvent.click(screen.getByText("sign-in"));

    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("active"));
    expect(loginWithApiKey).toHaveBeenCalledWith("mpk_k1.secret");
    expect(sessionStorage.getItem("moneypulator.session.token")).toBe("mps_new");
  });

  it("signs out: revokes the session server-side and clears local state", async () => {
    seedSession("mps_active", "ses_42");
    vi.mocked(auth.whoami).mockResolvedValue({
      user_id: "usr_1",
      username: "trader",
      role: "user",
      permissions: [],
      via: "session",
      expires_at: null,
    });
    vi.mocked(auth.revokeSession).mockResolvedValue(undefined);
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("active"));

    await userEvent.click(screen.getByText("sign-out"));

    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("anonymous"));
    expect(auth.revokeSession).toHaveBeenCalledWith("ses_42");
    expect(sessionStorage.getItem("moneypulator.session.token")).toBeNull();
  });

  it("signs out locally even when the server revoke call fails on the network", async () => {
    seedSession("mps_active", "ses_42");
    vi.mocked(auth.whoami).mockResolvedValue({
      user_id: "usr_1",
      username: "trader",
      role: "user",
      permissions: [],
      via: "session",
      expires_at: null,
    });
    vi.mocked(auth.revokeSession).mockRejectedValue(
      new ApiError({ status: 0, code: "network_error", message: "down" }),
    );
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("active"));

    await userEvent.click(screen.getByText("sign-out"));

    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("anonymous"));
    expect(sessionStorage.getItem("moneypulator.session.token")).toBeNull();
  });

  it("failed sign-in keeps the user anonymous and surfaces no session", async () => {
    vi.mocked(loginWithApiKey).mockRejectedValue(
      new ApiError({ status: 401, code: "unauthenticated", message: "bad key" }),
    );
    render(
      <SessionProvider>
        <Probe />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("stage").textContent).toBe("anonymous"));

    await userEvent.click(screen.getByText("sign-in"));
    // Promise rejects internally; give the microtask queue a beat.
    await new Promise((r) => setTimeout(r, 10));

    expect(screen.getByTestId("stage").textContent).toBe("anonymous");
    expect(sessionStorage.getItem("moneypulator.session.token")).toBeNull();
  });
});
