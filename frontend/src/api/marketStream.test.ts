/**
 * Market SSE client tests (Mission 05 §4) — deterministic offline contract
 * tests against Eurelia's exact wire format (verified read-only on branch
 * agent/eurelia-market): data frames, heartbeat comments, the subscribed
 * initial event, 404/429 handling, reconnect after drop, staleness.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { openMarketStream } from "./marketStream";
import { getAuthToken, setTokenProvider } from "./client";

/** Build a fetch Response whose body streams the given SSE frames. */
function sseResponse(frames: string[], opts: { status?: number; headers?: Record<string, string> } = {}) {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) controller.enqueue(encoder.encode(frame));
      controller.close();
    },
  });
  return new Response(stream, {
    status: opts.status ?? 200,
    headers: { "Content-Type": "text/event-stream", ...opts.headers },
  });
}

beforeEach(() => {
  setTokenProvider(() => "tok_stream_test");
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("openMarketStream", () => {
  it("authenticates via the Authorization header, never the query string", async () => {
    const fetchMock = vi.fn(async () => sseResponse(['data: {"type":"subscribed","stream":{},"transport":"websocket"}\n\n']));
    vi.stubGlobal("fetch", fetchMock);
    const handle = openMarketStream({
      instrument: "BTCUSDT",
      timeframe: "1m",
      onEvent: () => {},
      onStatus: () => {},
    });
    await vi.advanceTimersByTimeAsync(0);

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).not.toContain("token");
    expect(url).not.toContain("Bearer");
    expect(url).toContain("instrument=BTCUSDT");
    expect(url).toContain("timeframe=1m");
    expect((init.headers as Record<string, string>)["Authorization"]).toBe("Bearer tok_stream_test");
    handle.close();
    expect(getAuthToken()).toBe("tok_stream_test");
  });

  it("parses quote and candle events, heartbeats, and the developing-candle flag", async () => {
    const events: unknown[] = [];
    const statuses: { phase: string; upstreamConnected: boolean | null }[] = [];
    const frames = [
      'data: {"type":"subscribed","stream":{"instrument":"BTCUSDT"},"transport":"websocket"}\n\n',
      ": heartbeat btcusdt@1m connected=true\n\n",
      'data: {"type":"quote","instrument":"BTCUSDT","bid":60000.5,"ask":60001.5,"timestamp":"2026-12-31T12:00:00Z","transport":"websocket"}\n\n',
      'data: {"type":"candle","instrument":"BTCUSDT","timeframe":"1m","opened_at":"2026-12-31T12:00:00Z","open":60000,"high":60010,"low":59990,"close":60005,"volume":12.5,"complete":false,"transport":"websocket"}\n\n',
      'data: {"type":"candle","instrument":"BTCUSDT","timeframe":"1m","opened_at":"2026-12-31T12:00:00Z","open":60000,"high":60012,"low":59990,"close":60008,"volume":14,"complete":true,"transport":"websocket"}\n\n',
    ];
    vi.stubGlobal("fetch", vi.fn(async () => sseResponse(frames, { headers: { "X-Transport": "websocket-upstream" } })));

    const handle = openMarketStream({
      instrument: "BTCUSDT",
      onEvent: (e) => events.push(e),
      onStatus: (s) => statuses.push({ phase: s.phase, upstreamConnected: s.upstreamConnected }),
    });
    await vi.advanceTimersByTimeAsync(0);

    expect(events).toHaveLength(4);
    expect(events[1]).toMatchObject({ type: "quote", bid: 60000.5, ask: 60001.5 });
    expect(events[2]).toMatchObject({ type: "candle", complete: false });
    expect(events[3]).toMatchObject({ type: "candle", complete: true });
    // Live phase reported, upstream state from the heartbeat comment.
    expect(statuses.some((s) => s.phase === "live")).toBe(true);
    expect(statuses[statuses.length - 1].upstreamConnected).toBe(true);
    handle.close();
  });

  it("reports the exact prerequisite when the platform build lacks the endpoint (404)", async () => {
    const statuses: { phase: string; detail: string | null }[] = [];
    vi.stubGlobal("fetch", vi.fn(async () => new Response("not found", { status: 404 })));
    const handle = openMarketStream({
      instrument: "BTCUSDT",
      onEvent: () => {},
      onStatus: (s) => statuses.push({ phase: s.phase, detail: s.detail }),
    });
    await vi.advanceTimersByTimeAsync(0);
    const stopped = statuses.find((s) => s.phase === "stopped");
    expect(stopped?.detail).toContain("/api/v1/market/stream");
    expect(stopped?.detail).toContain("agent/eurelia-market");
    handle.close();
  });

  it("surfaces the per-user stream cap (429) without auto-retrying", async () => {
    const statuses: { phase: string; detail: string | null }[] = [];
    const fetchMock = vi.fn(async () =>
      new Response("rate limited", { status: 429, headers: { "Retry-After": "1" } }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const handle = openMarketStream({
      instrument: "BTCUSDT",
      onEvent: () => {},
      onStatus: (s) => statuses.push({ phase: s.phase, detail: s.detail }),
    });
    await vi.advanceTimersByTimeAsync(0);
    const stopped = statuses.find((s) => s.phase === "stopped");
    expect(stopped?.detail).toContain("5 concurrent streams");
    // No reconnect hammering after the cap.
    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    handle.close();
  });

  it("reconnects with capped backoff after a stream drop", async () => {
    let calls = 0;
    const fetchMock = vi.fn(async () => {
      calls += 1;
      if (calls === 1) return sseResponse([": heartbeat x connected=true\n\n"]);
      return sseResponse(['data: {"type":"quote","instrument":"BTCUSDT","bid":1,"ask":2,"timestamp":"2026-12-31T12:00:00Z","transport":"websocket"}\n\n']);
    });
    vi.stubGlobal("fetch", fetchMock);

    const events: unknown[] = [];
    const statuses: string[] = [];
    const handle = openMarketStream({
      instrument: "BTCUSDT",
      onEvent: (e) => events.push(e),
      onStatus: (s) => statuses.push(s.phase),
    });
    await vi.advanceTimersByTimeAsync(0);
    // First stream ends (body closed) -> reconnecting -> second connect.
    await vi.advanceTimersByTimeAsync(1_000);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(statuses).toContain("reconnecting");
    await vi.advanceTimersByTimeAsync(10);
    expect(events.some((e) => (e as { type: string }).type === "quote")).toBe(true);
    handle.close();
  });

  it("declares staleness and reconnects when nothing arrives (no data, no heartbeat)", async () => {
    let calls = 0;
    // A never-emitting stream that honours the fetch abort signal (as a
    // REAL fetch response body does — the mock must wire it explicitly).
    const fetchMock = vi.fn(async (_url: string, init: RequestInit) => {
      calls += 1;
      const signal = init.signal as AbortSignal;
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          signal.addEventListener("abort", () =>
            controller.error(new DOMException("aborted", "AbortError")),
          );
        },
      });
      return new Response(stream, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);
    const statuses: string[] = [];
    const handle = openMarketStream({
      instrument: "BTCUSDT",
      onEvent: () => {},
      onStatus: (s) => statuses.push(s.phase),
    });
    await vi.advanceTimersByTimeAsync(0);
    // Past STALE_AFTER_MS (20 s) with zero activity: the stale watch aborts
    // and the client reconnects.
    await vi.advanceTimersByTimeAsync(25_000);
    expect(statuses).toContain("reconnecting");
    // The 1 s reconnect backoff fires within this window as well.
    await vi.advanceTimersByTimeAsync(5_000);
    expect(calls).toBeGreaterThan(1);
    handle.close();
  });
});
