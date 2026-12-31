/**
 * Market SSE client — fetch/ReadableStream consumer of Eurelia's
 * GET /api/v1/market/stream, implementing **SSE schema v2** (branch
 * agent/eurelia-market @ fb42950, commit e7feb60, verified read-only
 * before typing; v2 is additive and backward compatible with the v1
 * fields this client already parsed).
 *
 * Contract implemented here, exactly as the platform emits it:
 * - Bearer auth via the Authorization HEADER (the browser EventSource API
 *   cannot set headers; a token in a query string would leak into logs —
 *   the platform deliberately does not offer that, and neither do we).
 * - MID-STREAM RE-AUTH (v2): the server re-validates the credential at
 *   heartbeat cadence and ENDS the stream when it was revoked/expired.
 *   The client then reconnects, receives 401, and stops with a distinct
 *   expired phase — never a reconnect loop, never a silent fallback.
 * - Initial `{"type":"subscribed","stream":{...},"transport":"websocket",
 *   schema_version":2,"provider":"binance"}`.
 * - Quote events (v2): + schema_version, provider, quality ("live"),
 *   update_id (Binance sequence u), gap (missed ticks), stale (age over
 *   the server's staleness bound) and age_seconds (server-computed).
 * - Candle events (v2): + schema_version, provider, quality — "live"
 *   while developing, "historical" once complete — and gap (missed
 *   klines, REST-backfilled server-side).
 * - Heartbeat COMMENTS every 15 s: `: heartbeat {stream}
 *   connected={bool} provider={name} last_message_at={ts}` — liveness,
 *   honest upstream-connection state, provider and last-message time.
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
      /** SSE schema v2 (fb42950): additive. */
      schema_version?: number;
      provider?: string;
    }
  | {
      type: "quote";
      instrument: string;
      bid: number;
      ask: number;
      timestamp: string;
      transport: string;
      /** SSE schema v2 (fb42950): additive, all optional for v1 servers. */
      schema_version?: number;
      provider?: string;
      quality?: string;
      /** Binance bookTicker sequence u — gap detection is the server's. */
      update_id?: number;
      /** True when ticks were missed (the book moved on; not backfillable). */
      gap?: boolean;
      /** True when the server's own staleness bound was exceeded. */
      stale?: boolean;
      /** Server-computed event age in seconds. */
      age_seconds?: number;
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
      /** SSE schema v2 (fb42950): additive. */
      schema_version?: number;
      provider?: string;
      /** "live" while the candle develops, "historical" once complete. */
      quality?: string;
      /** True when klines were missed (the server REST-backfills them). */
      gap?: boolean;
    }
  | { type: string; [k: string]: unknown };

export type StreamPhase =
  | "connecting"
  | "live"
  | "reconnecting"
  /** The credential was revoked/expired (mid-stream re-auth or 401). */
  | "expired"
  | "stopped";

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
  /** SSE v2: the provider named by events/heartbeats (e.g. "binance"). */
  provider: string | null;
  /** SSE v2: the upstream's last message time, from heartbeat comments. */
  lastMessageAt: string | null;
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
  let provider: string | null = null;
  let lastMessageAt: string | null = null;
  let staleTimer: ReturnType<typeof setInterval> | null = null;
  /** Current phase — heartbeat/event field updates re-emit it so the UI
   *  sees provider/lastMessageAt as soon as the platform reports them. */
  let currentPhase: StreamPhase = "connecting";

  const emitStatus = (phase: StreamPhase, detail: string | null = null) => {
    currentPhase = phase;
    opts.onStatus({
      phase,
      detail,
      lastActivityAt,
      upstreamConnected,
      provider,
      lastMessageAt,
    });
  };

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
    if (response.status === 401) {
      // v2 mid-stream re-auth: the server ends streams whose credential
      // was revoked/expired; the reconnect then 401s. Stop honestly —
      // never loop, never fall back to any other data source.
      emitStatus(
        "expired",
        "Your session is no longer valid — the stream ended because the credential was revoked or expired. Sign in again to continue.",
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
              const prevConnected = upstreamConnected;
              const prevProvider = provider;
              const prevLast = lastMessageAt;
              const connected = /connected=(true|false)/.exec(line);
              upstreamConnected = connected ? connected[1] === "true" : upstreamConnected;
              // v2 heartbeat fields: provider and the upstream's own
              // last-message time (freshness straight from the source).
              const hbProvider = /provider=([^\s]+)/.exec(line);
              if (hbProvider) provider = hbProvider[1];
              const hbLast = /last_message_at=([^\s]*)/.exec(line);
              if (hbLast && hbLast[1]) lastMessageAt = hbLast[1];
              // Re-emit when anything the UI renders changed — the status
              // object is the ONLY channel for these fields.
              if (
                upstreamConnected !== prevConnected ||
                provider !== prevProvider ||
                lastMessageAt !== prevLast
              ) {
                emitStatus(currentPhase);
              }
              continue;
            }
            if (line.startsWith("data:")) {
              lastActivityAt = Date.now();
              const payload = line.slice(5).trim();
              if (!payload) continue;
              try {
                const event = JSON.parse(payload) as StreamEvent;
                // v2: events name their own provider (schema_version 2).
                if (
                  (event.type === "quote" || event.type === "candle") &&
                  typeof event.provider === "string" &&
                  event.provider !== provider
                ) {
                  provider = event.provider;
                  emitStatus(currentPhase);
                }
                opts.onEvent(event);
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

/** Parse a naive-UTC ISO timestamp (platform convention) to ms epoch. */
export function streamTimeToMs(iso: string): number {
  const normalized = /Z$|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`;
  return new Date(normalized).getTime();
}
