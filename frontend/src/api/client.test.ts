import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, apiFetch, setTokenProvider } from "./client";

function mockFetchOnce(status: number, body: unknown, headers: Record<string, string> = {}) {
  return vi.fn().mockResolvedValue(
    new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers,
    }),
  );
}

beforeEach(() => {
  setTokenProvider(() => null);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("ApiError", () => {
  it("maps codes to friendly user messages", () => {
    const err = new ApiError({ status: 429, code: "rate_limited", message: "slow down" });
    expect(err.userMessage()).toContain("Too many requests");
    expect(err.retryAfter).toBeNull();
  });

  it("detects unauthenticated errors", () => {
    expect(
      new ApiError({ status: 401, code: "unauthenticated", message: "x" }).isUnauthenticated,
    ).toBe(true);
    expect(
      new ApiError({ status: 403, code: "forbidden", message: "x" }).isUnauthenticated,
    ).toBe(false);
  });
});

describe("apiFetch", () => {
  it("sends the bearer token from the registered provider", async () => {
    setTokenProvider(() => "mps_test");
    const fetchMock = mockFetchOnce(200, { ok: true });
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/auth/whoami");
    const [, init] = fetchMock.mock.calls[0];
    expect(init.headers["Authorization"]).toBe("Bearer mps_test");
  });

  it("parses the platform error envelope into an ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      mockFetchOnce(404, {
        error: { code: "not_found", message: "conversation not found", details: null, trace_id: "req_123" },
      }),
    );
    const err = (await apiFetch("/conversations/cnv_missing").catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(404);
    expect(err.code).toBe("not_found");
    expect(err.traceId).toBe("req_123");
    expect(err.userMessage()).toContain("does not exist");
  });

  it("carries Retry-After on 429", async () => {
    vi.stubGlobal(
      "fetch",
      mockFetchOnce(
        429,
        { error: { code: "rate_limited", message: "too many", details: { retry_after_seconds: 7 }, trace_id: "req_1" } },
        { "Retry-After": "7" },
      ),
    );
    const err = (await apiFetch("/memories").catch((e) => e)) as ApiError;
    expect(err.retryAfter).toBe(7);
    expect(err.userMessage()).toContain("7s");
  });

  it("converts network failures into a network_error ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = (await apiFetch("/conversations").catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe("network_error");
    expect(err.status).toBe(0);
  });

  it("returns undefined for 204 responses", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(apiFetch("/memories/mem_1", { method: "DELETE" })).resolves.toBeUndefined();
  });

  it("serialises the request body as JSON with the content type", async () => {
    const fetchMock = mockFetchOnce(201, { id: "cnv_1" });
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/conversations", { method: "POST", body: { title: "Test" } });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/conversations");
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ title: "Test" });
  });
});

describe("request concurrency (Mission 05: reads parallel, writes serialized)", () => {
  it("runs READS concurrently — no blanket FIFO", async () => {
    setTokenProvider(() => null);
    let active = 0;
    let maxConcurrent = 0;
    const fetchMock = vi.fn().mockImplementation(async () => {
      active += 1;
      maxConcurrent = Math.max(maxConcurrent, active);
      await new Promise((r) => setTimeout(r, 10));
      active -= 1;
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const results = await Promise.all([apiFetch("/a"), apiFetch("/b"), apiFetch("/c")]);
    expect(results).toEqual([{ ok: true }, { ok: true }, { ok: true }]);
    expect(maxConcurrent).toBeGreaterThan(1); // genuinely parallel
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("serializes WRITES — this branch's platform checkpoint still locks SQLite on concurrent writes (reproduced 2026-12-31)", async () => {
    setTokenProvider(() => null);
    const order: string[] = [];
    let active = 0;
    let maxConcurrent = 0;
    const fetchMock = vi.fn().mockImplementation(async (_url: string, init: RequestInit) => {
      active += 1;
      maxConcurrent = Math.max(maxConcurrent, active);
      await new Promise((r) => setTimeout(r, 10));
      active -= 1;
      order.push(String(init.method ?? "GET"));
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);

    await Promise.all([
      apiFetch("/w1", { method: "POST", body: {} }),
      apiFetch("/w2", { method: "POST", body: {} }),
      apiFetch("/w3", { method: "DELETE" }),
    ]);
    expect(maxConcurrent).toBe(1); // writes never overlap
    expect(order).toEqual(["POST", "POST", "DELETE"]);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("advances the queue after a failed request (no head-of-line poison)", async () => {
    setTokenProvider(() => null);
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockImplementationOnce(() => Promise.reject(new TypeError("boom")))
        .mockImplementationOnce(
          () => Promise.resolve(new Response(JSON.stringify({ ok: 1 }), { status: 200 })),
        ),
    );
    const first = apiFetch("/fails").catch((e) => e);
    const second = await apiFetch("/after-failure");
    expect(second).toEqual({ ok: 1 });
    expect(await first).toBeInstanceOf(ApiError);
    expect((await first as ApiError).code).toBe("network_error");
  });
});
