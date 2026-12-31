/**
 * Market SSE client — fetch/ReadableStream consumer of Eurelia's
 * GET /api/v1/market/stream (branch agent/eurelia-market, verified
 * read-only before typing).
 *
 * Contract implemented here, exactly as the platform emits it:
 * - Bearer auth via the Authorization HEADER (the browser EventSource API
 *   cannot set headers; a token in a query string would leak into logs —
 *   the platform deliberately does not offer that, and neither do we).
 * - Initial `{"type":"subscribed","stream":{...},"transport":"websocket"}`.
 * - `{"type":"quote", instrument, bid, ask, timestamp, transport}` events.
 * - `{"type":"candle", instrument, timeframe, opened_at, OHLCV, complete,
 *   transport}` events — the developing candle is explicit (`complete`
 *   false); completed candles persist server-side.
 * - Heartbeat COMMENTS `: heartbeat {stream} connected={bool}` every 15 s:
 *   liveness proof + honest upstream-connection state.
 * - 429 when the user already holds 5 concurrent streams: surfaced as an
 *   error, never auto-hammered.
 *
 * Reconnect policy: on stream drop (not user-stopped), reconnect with
 * capped exponential backoff (1s → 2s → 4s → … 15s). Staleness: if no
 * event AND no heartbeat arrive for 20 s, declare stale and reconnect.
 */
import { getAuthToken } from "./client";

export type StreamEvent =
  | {
      type: "subscribed";
      stream: {
        instrument: string;
        timeframe: string | null;
        stream: string;
        messages?: number;
        holders?: number;
        transport: string;
      };
      transport: string;
    }
  | {
      type: "quote";
      instrument: string;
      bid: number;
      ask: number;
      timestamp: string;
      transport: string;
    }
  | {
      type: "candle";
      instrument: string;
      timeframe: string;
      opened_at: string;
      open: number;
      high: number;
      low: number;
      close: number;
      volume: number;
      complete: boolean;
      transport: string;
    }
  | { type: string; [k: string]: unknown };

export type StreamPhase = "connecting" | "live" | "reconnecting" | "stopped";

/** Type guards (the catch-all event member otherwise defeats narrowing). */
export function isQuoteEvent(
  e: StreamEvent,
): e is Extract<StreamEvent, { type: "quote" }> {
  return e.type === "quote" && typeof e.bid === "number" && typeof e.ask === "number";
}

export function isCandleEvent(
  e: StreamEvent,
): e is Extract<StreamEvent, { type: "candle" }> {
  return (
    e.type === "candle" &&
    typeof e.close === "number" &&
    typeof e.opened_at === "string" &&
    typeof e.complete === "boolean"
  );
}

export interface StreamStatus {
  phase: StreamPhase;
  /** Human-readable, honest detail (last error, backoff, endpoint state). */
  detail: string | null;
  /** ms epoch of the last event of ANY kind (data or heartbeat). */
  lastActivityAt: number | null;
  /** From heartbeat comments: is the upstream WebSocket connected? */
  upstreamConnected: boolean | null;
}

export interface MarketStreamOptions {
  instrument: string;
  timeframe?: string;
  onEvent: (event: StreamEvent) => void;
  onStatus: (status: StreamStatus) => void;
  /** External abort (page unmount, user stop, tab hidden policy). */
  signal?: AbortSignal;
}

const STALE_AFTER_MS = 20_000;
const MAX_BACKOFF_MS = 15_000;

/**
 * Opens (and, on drops, reopens) the market stream until aborted.
 * Returns the controller handle; `close()` stops for good.
 */
export function openMarketStream(opts: MarketStreamOptions): { close: () => void } {
  const controller = new AbortController();
  const onAbort = () => controller.abort();
  opts.signal?.addEventListener("abort", onAbort, { once: true });

  let closedByUser = false;
  let backoffMs = 1_000;
  let lastActivityAt: number | null = null;
  let connectedAt: number | null = null;
  let upstreamConnected: boolean | null = null;
  let staleTimer: ReturnType<typeof setInterval> | null = null;

  const emitStatus = (phase: StreamPhase, detail: string | null = null) =>
    opts.onStatus({ phase, detail, lastActivityAt, upstreamConnected });

  /**
   * Per-CONNECTION controller: the outer controller belongs to the user
   * (stop/abort). A stale or dropped connection aborts only its own
   * controller and reconnects; a user abort never reconnects.
   */
  let connection: AbortController | null = null;

  const armStaleWatch = () => {
    if (staleTimer) clearInterval(staleTimer);
    staleTimer = setInterval(() => {
      // Stale = no event AND no heartbeat for STALE_AFTER_MS — including
      // the never-received-anything case (measured from connect time).
      const baseline = lastActivityAt ?? connectedAt;
      if (baseline !== null && Date.now() - baseline > STALE_AFTER_MS) {
        connection?.abort();
      }
    }, 5_000);
  };

  async function connect(): Promise<void> {
    if (closedByUser || controller.signal.aborted) return;
    emitStatus("connecting");
    connection = new AbortController();
    const onOuterAbort = () => connection?.abort();
    controller.signal.addEventListener("abort", onOuterAbort, { once: true });

    const token = getAuthToken();
    const params = new URLSearchParams({ instrument: opts.instrument });
    if (opts.timeframe) params.set("timeframe", opts.timeframe);
    const url = `/api/v1/market/stream?${params.toString()}`;

    let response: Response;
    try {
      response = await fetch(url, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        signal: connection.signal,
        cache: "no-store",
      });
    } catch (err) {
      controller.signal.removeEventListener("abort", onOuterAbort);
      if (closedByUser || controller.signal.aborted) return;
      emitStatus("reconnecting", `connection failed: ${String(err)}`);
      await new Promise((r) => setTimeout(r, backoffMs));
      backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
      return connect();
    }

    if (response.status === 404) {
      // The connected platform build does not serve the stream endpoint.
      emitStatus(
        "stopped",
        "This platform build does not serve /api/v1/market/stream — prerequisite: Eurelia's streaming module (branch agent/eurelia-market) integrated by the lead architect.",
      );
      return;
    }
    if (response.status === 429) {
      const retryAfter = Number(response.headers.get("Retry-After") ?? "1");
      emitStatus(
        "stopped",
        `Stream cap reached: the platform allows 5 concurrent streams per user. Close another stream and retry (~${retryAfter}s).`,
      );
      return;
    }
    if (!response.ok || !response.body) {
      controller.signal.removeEventListener("abort", onOuterAbort);
      emitStatus("reconnecting", `stream returned HTTP ${response.status}`);
      await new Promise((r) => setTimeout(r, backoffMs));
      backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
      return connect();
    }

    emitStatus("live", `upstream: ${response.headers.get("X-Transport") ?? "sse"}`);
    connectedAt = Date.now();
    armStaleWatch();

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        // SSE framing: events are separated by a blank line. Comments
        // (heartbeats) start with ':' and carry the upstream state.
        let separator: number;
        while ((separator = buffer.indexOf("\n\n")) !== -1) {
          const rawFrame = buffer.slice(0, separator);
          buffer = buffer.slice(separator + 2);
          for (const line of rawFrame.split("\n")) {
            if (line.startsWith(":")) {
              lastActivityAt = Date.now();
              const connected = /connected=(true|false)/.exec(line);
              upstreamConnected = connected ? connected[1] === "true" : upstreamConnected;
              continue;
            }
            if (line.startsWith("data:")) {
              lastActivityAt = Date.now();
              const payload = line.slice(5).trim();
              if (!payload) continue;
              try {
                opts.onEvent(JSON.parse(payload) as StreamEvent);
              } catch {
                // A partial/malformed frame is dropped verbatim — never
                // fabricated into an event.
              }
            }
          }
        }
      }
      // Stream ended without a user abort: reconnect.
      controller.signal.removeEventListener("abort", onOuterAbort);
      if (staleTimer) clearInterval(staleTimer);
      if (!closedByUser && !controller.signal.aborted) {
        emitStatus("reconnecting", "stream ended; reconnecting");
        await new Promise((r) => setTimeout(r, backoffMs));
        backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
        return connect();
      }
    } catch {
      controller.signal.removeEventListener("abort", onOuterAbort);
      if (staleTimer) clearInterval(staleTimer);
      if (!closedByUser && !controller.signal.aborted) {
        emitStatus("reconnecting", "connection lost; reconnecting");
        await new Promise((r) => setTimeout(r, backoffMs));
        backoffMs = Math.min(backoffMs * 2, MAX_BACKOFF_MS);
        return connect();
      }
    }
  }

  void connect();

  return {
    close: () => {
      closedByUser = true;
      controller.abort();
      opts.signal?.removeEventListener("abort", onAbort);
      if (staleTimer) clearInterval(staleTimer);
      emitStatus("stopped", "stopped by the user");
    },
  };
}
