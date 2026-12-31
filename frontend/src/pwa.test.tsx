/**
 * PWA tests (Mission 05 §5) — registration gating, update consent flow,
 * offline banner honesty. The service worker's never-cache-private-data
 * rule is enforced in public/sw.js and verified end-to-end in
 * e2e/offline.mjs (production build + real offline context).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import path from "node:path";
import { cleanup, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  SW_OFFLINE_EVENT,
  SW_UPDATE_EVENT,
  applyPendingUpdate,
  emitNetworkState,
  registerServiceWorker,
} from "./pwa";
import { ShellBanners } from "@/components/ShellBanners";
import { clearSessionStorage, renderWithProviders } from "@/test/utils";

beforeEach(() => {
  vi.resetModules();
  vi.clearAllMocks();
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  localStorage.clear();
});

describe("service worker cache policy (Mission 07 §5: never cache private data)", () => {
  it("public/sw.js passes /api/* and /health* through BEFORE any cache lookup", () => {
    const sw = readFileSync(path.join(import.meta.dirname, "..", "public", "sw.js"), "utf8");
    // The pass-through guard must exist...
    const guard = sw.indexOf(
      'url.pathname.startsWith("/api/") || url.pathname.startsWith("/health")',
    );
    expect(guard).toBeGreaterThan(-1);
    // ...and must run before the first caches.match call in the fetch
    // handler (i.e. private requests can never reach the cache).
    const fetchHandler = sw.indexOf("addEventListener(\"fetch\",");
    const firstCacheMatch = sw.indexOf("caches.match", fetchHandler);
    expect(firstCacheMatch).toBeGreaterThan(-1);
    expect(guard).toBeGreaterThan(fetchHandler);
    expect(guard).toBeLessThan(firstCacheMatch);
    // The shell cache list contains only the document shell — no API paths.
    const shellList = sw.match(/addAll\(\[([^\]]*)\]\)/);
    expect(shellList).not.toBeNull();
    expect(shellList?.[1] ?? "").not.toMatch(/api|health/);
  });
});

describe("registerServiceWorker", () => {
  it("registers only in production builds (dev stays unregistered)", () => {
    const register = vi.fn();
    vi.stubGlobal("navigator", { onLine: true, serviceWorker: { register, addEventListener: vi.fn() } });
    vi.stubGlobal("window", { addEventListener: vi.fn(), dispatchEvent: vi.fn(), location: { reload: vi.fn() } });
    // import.meta.env.PROD is false under vitest (dev mode) -> no call.
    registerServiceWorker();
    expect(register).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });

  it("never touches a browser without serviceWorker support", () => {
    vi.stubGlobal("navigator", { onLine: true });
    vi.stubGlobal("window", { addEventListener: vi.fn(), dispatchEvent: vi.fn() });
    expect(() => registerServiceWorker()).not.toThrow();
    vi.unstubAllGlobals();
  });
});

describe("applyPendingUpdate", () => {
  it("sends SKIP_WAITING to the waiting worker — user consent, never silent", async () => {
    const postMessage = vi.fn();
    const getRegistration = vi.fn(async () => ({ waiting: { postMessage } }));
    vi.stubGlobal("navigator", { serviceWorker: { getRegistration } });
    await applyPendingUpdate();
    expect(getRegistration).toHaveBeenCalled();
    expect(postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" });
    vi.unstubAllGlobals();
  });
});

describe("ShellBanners", () => {
  it("shows the honest offline banner: shell works, data does not", async () => {
    renderWithProviders(<ShellBanners />);
    // Simulate the pwa module's offline event (fired on navigator offline).
    window.dispatchEvent(
      new CustomEvent(SW_OFFLINE_EVENT, { detail: { online: false } }),
    );
    expect(await screen.findByText("Offline", { exact: true })).toBeInTheDocument();
    expect(
      screen.getByText(/nothing private is served\s+from cache/i),
    ).toBeInTheDocument();
  });

  it("shows the update banner only after the platform signals it; reload needs a click", async () => {
    renderWithProviders(<ShellBanners />);
    expect(screen.queryByText(/A new version is ready/i)).not.toBeInTheDocument();
    window.dispatchEvent(new CustomEvent(SW_UPDATE_EVENT));
    expect(await screen.findByText(/A new version is ready/i)).toBeInTheDocument();

    const postMessage = vi.fn();
    const getRegistration = vi.fn(async () => ({ waiting: { postMessage } }));
    vi.stubGlobal("navigator", { serviceWorker: { getRegistration } });
    await userEvent.click(screen.getByRole("button", { name: "Reload to update" }));
    expect(postMessage).toHaveBeenCalledWith({ type: "SKIP_WAITING" });
    vi.unstubAllGlobals();
  });

  it("renders nothing when online with no pending update", () => {
    clearSessionStorage();
    const { container } = renderWithProviders(<ShellBanners />);
    expect(container.querySelector(".banner")).toBeNull();
  });

  it("emitNetworkState reports the browser's own connectivity", () => {
    const dispatch = vi.spyOn(window, "dispatchEvent");
    emitNetworkState();
    const event = dispatch.mock.calls[0][0] as CustomEvent<{ online: boolean }>;
    expect(event.type).toBe(SW_OFFLINE_EVENT);
    expect(typeof event.detail.online).toBe("boolean");
    dispatch.mockRestore();
  });
});
