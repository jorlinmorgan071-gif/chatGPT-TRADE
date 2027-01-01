/**
 * LiveMarketPanel — the opt-in SSE workstation surface (Mission 05 §4)
 * against Eurelia's real GET /api/v1/market/stream.
 *
 * Honesty rules:
 * - The stream starts ONLY on explicit user action ("Start live stream") —
 *   no background subscription the user never asked for — and stops on
 *   unmount/hidden-tab policy just as explicitly.
 * - Transport is labelled what it actually is: Binance WebSocket upstream
 *   via SSE (the events' own `transport` field), never "streaming" for
 *   polling and never polling for streaming.
 * - The developing candle is rendered distinctly from completed candles
 *   (`complete: false` is explicit in every event).
 * - Heartbeat age and upstream-connection state come from the platform's
 *   own heartbeat comments — a reconnecting upstream is shown as such,
 *   never papered over with stale data.
 * - The watchlist is a LOCAL-ONLY draft (this browser's storage): the
 *   platform has no watchlist contract, and the panel says so + points at
 *   the published contract request.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import {
  isCandleEvent,
  isQuoteEvent,
  openMarketStream,
  type StreamEvent,
  type StreamStatus,
} from "@/api/marketStream";
import { useDocumentVisible } from "@/state/useDocumentVisible";

const TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h", "1d"];
const WATCHLIST_KEY = "morgaen.watchlist.draft.v1";

interface WatchItem {
  instrument: string;
  timeframe: string;
}

function loadWatchlist(): WatchItem[] {
  try {
    const raw = localStorage.getItem(WATCHLIST_KEY);
    const parsed = raw ? (JSON.parse(raw) as WatchItem[]) : [];
    return Array.isArray(parsed) ? parsed.filter((w) => typeof w.instrument === "string") : [];
  } catch {
    return [];
  }
}

export function LiveMarketPanel({ initialInstrument }: { initialInstrument: string }) {
  const [instrument, setInstrument] = useState(initialInstrument.toUpperCase());
  const [timeframe, setTimeframe] = useState("1m");
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState<StreamStatus | null>(null);
  const [quote, setQuote] = useState<{
    bid: number;
    ask: number;
    at: string;
    /** SSE v2: server-computed event age (s) and sequence/staleness flags. */
    ageSeconds: number | null;
    stale: boolean | null;
    gap: boolean | null;
    updateId: number | null;
    quality: string | null;
  } | null>(null);
  const [candle, setCandle] = useState<{
    openedAt: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume: number;
    complete: boolean;
    updates: number;
    /** SSE v2: "live" while developing, "historical" once complete; gap
     *  flags missed klines (REST-backfilled server-side). */
    quality: string | null;
    gap: boolean | null;
  } | null>(null);
  /** Any gap flag observed (quote or candle) — shown as a standing warning. */
  const [gapObserved, setGapObserved] = useState(false);
  const [eventCount, setEventCount] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const streamRef = useRef<{ close: () => void } | null>(null);

  // Hidden-tab policy: a live subscription is an explicit user choice, and
  // suspending it while the tab is hidden is shown honestly, not silently.
  const visible = useDocumentVisible();
  const userWantsStream = useRef(false);

  const stop = useCallback(() => {
    streamRef.current?.close();
    streamRef.current = null;
    userWantsStream.current = false;
    setRunning(false);
    setStatus((s) => s ?? { phase: "stopped", detail: "stopped", lastActivityAt: null, upstreamConnected: null, provider: null, lastMessageAt: null });
  }, []);

  const start = useCallback(() => {
    if (!instrument.trim()) return;
    setError(null);
    userWantsStream.current = true;
    setRunning(true);
    setQuote(null);
    setCandle(null);
    setEventCount(0);
    setGapObserved(false);
    streamRef.current?.close();
    const quotesOnly = timeframe === "quotes";
    streamRef.current = openMarketStream({
      instrument: instrument.trim().toUpperCase(),
      timeframe: quotesOnly ? undefined : timeframe,
      onEvent: (event: StreamEvent) => {
        setEventCount((n) => n + 1);
        if (isQuoteEvent(event)) {
          if (event.gap) setGapObserved(true);
          setQuote({
            bid: event.bid,
            ask: event.ask,
            at: event.timestamp,
            ageSeconds: typeof event.age_seconds === "number" ? event.age_seconds : null,
            stale: typeof event.stale === "boolean" ? event.stale : null,
            gap: typeof event.gap === "boolean" ? event.gap : null,
            updateId: typeof event.update_id === "number" ? event.update_id : null,
            quality: typeof event.quality === "string" ? event.quality : null,
          });
        } else if (isCandleEvent(event)) {
          if (event.gap) setGapObserved(true);
          setCandle((prev) => ({
            openedAt: event.opened_at,
            open: event.open,
            high: event.high,
            low: event.low,
            close: event.close,
            volume: event.volume,
            complete: event.complete,
            updates: prev && prev.openedAt === event.opened_at ? prev.updates + 1 : 1,
            quality: typeof event.quality === "string" ? event.quality : null,
            gap: typeof event.gap === "boolean" ? event.gap : null,
          }));
        }
      },
      onStatus: (s) => {
        setStatus(s);
        if (
          (s.phase === "stopped" || s.phase === "expired") &&
          s.detail &&
          /platform build|Stream cap|session is no longer valid/.test(s.detail)
        ) {
          setError(s.detail);
          userWantsStream.current = false;
          setRunning(false);
          streamRef.current?.close();
          streamRef.current = null;
        }
      },
    });
  }, [instrument, timeframe]);

  useEffect(() => {
    // Suspend while the tab is hidden; resume when visible again — the
    // status line explains the suspension instead of hiding it.
    if (!userWantsStream.current) return;
    if (!visible && streamRef.current) {
      streamRef.current.close();
      streamRef.current = null;
      setStatus({ phase: "stopped", detail: "suspended — tab hidden (resumes when you return)", lastActivityAt: null, upstreamConnected: null, provider: null, lastMessageAt: null });
    } else if (visible && !streamRef.current) {
      start();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);

  useEffect(() => {
    return () => {
      streamRef.current?.close();
      streamRef.current = null;
    };
  }, []);

  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);

  const heartbeatAge =
    status?.lastActivityAt != null ? Math.max(0, Math.round((now - status.lastActivityAt) / 1000)) : null;

  // ---- local-only watchlist drafts --------------------------------- //
  const [watchlist, setWatchlist] = useState<WatchItem[]>(loadWatchlist);
  useEffect(() => {
    try {
      localStorage.setItem(WATCHLIST_KEY, JSON.stringify(watchlist));
    } catch {
      /* storage unavailable — drafts stay in memory for this session */
    }
  }, [watchlist]);

  return (
    <section className="panel panel-pad" aria-label="Live market stream">
      <h3>Live stream · SSE</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Explicit opt-in: starting a stream opens an authenticated SSE
        connection to the platform, which multiplexes its genuine Binance
        WebSocket upstream. Quotes and the developing candle update live;
        the transport label always says what is actually carrying the data.
      </p>

      <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap", alignItems: "flex-end" }}>
        <label>
          <span className="faint">Instrument</span>
          <input
            className="input mono"
            value={instrument}
            onChange={(e) => setInstrument(e.target.value.toUpperCase())}
            placeholder="e.g. BTCUSDT"
            aria-label="Stream instrument"
            maxLength={32}
          />
        </label>
        <label>
          <span className="faint">Stream type</span>
          <select
            className="input"
            value={timeframe}
            onChange={(e) => setTimeframe(e.target.value)}
            aria-label="Stream type (timeframe, or quotes only)"
          >
            {TIMEFRAMES.map((t) => (
              <option key={t} value={t}>
                {t} candles
              </option>
            ))}
            <option value="quotes">quotes only (bookTicker)</option>
          </select>
        </label>
        {running ? (
          <button className="btn" onClick={stop}>
            Stop stream
          </button>
        ) : (
          <button className="btn btn-primary" onClick={start} disabled={!instrument.trim()}>
            Start live stream
          </button>
        )}
      </div>

      {error ? (
        <div className="banner banner-warn" role="note" style={{ marginTop: "var(--space-3)" }}>
          <div className="banner-body">{error}</div>
        </div>
      ) : null}

      {running || status ? (
        <div style={{ marginTop: "var(--space-4)", display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <span
              className={`chip ${status?.phase === "live" ? "chip-ok" : "chip-faint"}`}
              title="Connection phase: connecting / live / reconnecting / stopped."
            >
              {status?.phase ?? "…"}
            </span>
            {status?.upstreamConnected != null ? (
              <span
                className={`chip ${status.upstreamConnected ? "chip-ok" : "chip-faint"}`}
                title="From the platform's own heartbeat comments: is the upstream Binance WebSocket connected?"
              >
                upstream websocket: {status.upstreamConnected ? "connected" : "reconnecting"}
              </span>
            ) : null}
            {heartbeatAge != null ? (
              <span className="chip chip-faint" title="Seconds since the last event or heartbeat comment (heartbeats arrive every 15 s).">
                last activity: {heartbeatAge}s ago
              </span>
            ) : null}
            <span className="chip chip-faint">events received: {eventCount}</span>
            {status?.provider ? (
              <span
                className="chip chip-faint"
                title="The provider named by the stream's own events/heartbeats (SSE schema v2)."
              >
                provider: {status.provider}
              </span>
            ) : null}
            {status?.lastMessageAt ? (
              <span
                className="chip chip-faint"
                title="The upstream's last message time, from the platform's heartbeat comments (SSE schema v2)."
              >
                upstream last message: {utcTime(status.lastMessageAt)}
              </span>
            ) : null}
            {gapObserved ? (
              <span
                className="chip chip-warn"
                title="The platform flagged a missed sequence (SSE v2 gap flag): ticks/klines were skipped; candles are REST-backfilled server-side, book ticks are not. Shown as a warning — never hidden."
              >
                gap detected — missed events were flagged by the platform
              </span>
            ) : null}
            <span className="faint">
              transport: Binance WebSocket upstream → platform SSE (fetch/ReadableStream; bearer in the Authorization header, never in the URL)
              {status?.phase === "expired" ? "" : " · SSE schema v2"}
            </span>
          </div>

          {status?.phase === "expired" ? (
            <div className="banner banner-danger" role="alert">
              <div className="banner-body">
                <strong>Session expired — the stream ended.</strong>
                <div>
                  The platform re-validates credentials mid-stream (SSE v2)
                  and ended this one because the credential was revoked or
                  expired. The feed is never silently replaced by reference
                  or cached data. Sign in again to restart the stream.
                </div>
              </div>
            </div>
          ) : null}

          {quote ? (
            <div>
              <div className="quote-grid" role="group" aria-label="Live quote">
                <QuoteCell label="bid" value={quote.bid.toFixed(2)} />
                <QuoteCell label="ask" value={quote.ask.toFixed(2)} />
                <QuoteCell label="mid" value={((quote.bid + quote.ask) / 2).toFixed(2)} />
                <QuoteCell label="spread" value={(quote.ask - quote.bid).toFixed(2)} />
                <QuoteCell label="quote time" value={utcTime(quote.at)} />
                {quote.ageSeconds != null ? (
                  <QuoteCell
                    label="quote age (server)"
                    value={`${quote.ageSeconds.toFixed(1)}s`}
                  />
                ) : null}
                {quote.updateId != null ? (
                  <QuoteCell label="sequence (update_id)" value={String(quote.updateId)} />
                ) : null}
              </div>
              {quote.stale ? (
                <p
                  className="chip chip-warn"
                  style={{ marginTop: "var(--space-2)", display: "inline-block" }}
                  title="The platform's own staleness bound was exceeded (SSE v2 stale flag on the quote event)."
                >
                  stale — the platform flagged this quote as older than its staleness bound
                </p>
              ) : null}
            </div>
          ) : (
            <p className="faint">No quote yet — waiting for the first event.</p>
          )}

          {candle ? (
            <div className={`analysis-layer${candle.complete ? "" : " forming"}`}>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <strong>
                  {instrument} · {timeframe === "quotes" ? "quotes" : timeframe} candle
                </strong>
                {candle.complete ? (
                  <span className="chip chip-ok">completed</span>
                ) : (
                  <span className="chip chip-faint" title="complete:false in the event — this candle is still forming and updates live.">
                    developing (live)
                  </span>
                )}
                {candle.quality ? (
                  <span
                    className="chip chip-faint"
                    title="SSE v2 quality field: 'live' while the candle develops, 'historical' once complete — the platform's own label for what this data is."
                  >
                    quality: {candle.quality}
                  </span>
                ) : null}
                {candle.gap ? (
                  <span
                    className="chip chip-warn"
                    title="SSE v2 gap flag: klines were missed before this one; the platform REST-backfills them."
                  >
                    gap before this candle
                  </span>
                ) : null}
                <span className="faint">{candle.updates} update{candle.updates === 1 ? "" : "s"}</span>
              </div>
              <div className="md-table-wrap" style={{ marginTop: "var(--space-2)" }}>
                <table className="table md-table" aria-label="Live candle">
                  <thead>
                    <tr>
                      <th>opened at</th>
                      <th>open</th>
                      <th>high</th>
                      <th>low</th>
                      <th>close</th>
                      <th>volume</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="mono">{utcTime(candle.openedAt)}</td>
                      <td className="mono">{candle.open}</td>
                      <td className="mono">{candle.high}</td>
                      <td className="mono">{candle.low}</td>
                      <td className="mono">{candle.close}</td>
                      <td className="mono">{candle.volume}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          ) : running && timeframe !== "quotes" ? (
            <p className="faint">No candle yet — the platform fans out kline events as they arrive.</p>
          ) : running && timeframe === "quotes" ? (
            <p className="faint">
              Quotes-only subscription — the platform streams bookTicker
              updates (bid/ask) and no kline events by design.
            </p>
          ) : null}
        </div>
      ) : null}

      {/* ---------------- local-only watchlist drafts ------------------ */}
      <div style={{ marginTop: "var(--space-4)", borderTop: "1px solid var(--line)", paddingTop: "var(--space-3)" }}>
        <div className="section-title" style={{ display: "flex", gap: 8, alignItems: "center" }}>
          Watchlist
          <span className="chip chip-faint" title="Stored only in this browser: the platform has no watchlist contract yet.">
            local-only draft
          </span>
        </div>
        <p className="faint" style={{ margin: "var(--space-2) 0" }}>
          Drafts live in this browser's storage only — the platform exposes no
          watchlist persistence contract. A contract request has been
          published (see the mission report): user-scoped watchlist
          CRUD with instrument/timeframe and server-side validation.
        </p>
        <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap", alignItems: "flex-end" }}>
          <button
            className="btn btn-sm"
            onClick={() => {
              const item = { instrument: instrument.trim().toUpperCase(), timeframe };
              if (item.instrument && !watchlist.some((w) => w.instrument === item.instrument && w.timeframe === item.timeframe)) {
                setWatchlist((list) => [...list, item]);
              }
            }}
            disabled={!instrument.trim()}
          >
            Add {instrument || "instrument"} · {timeframe}
          </button>
          {watchlist.map((w) => (
            <span key={`${w.instrument}/${w.timeframe}`} className="chip chip-faint" style={{ display: "inline-flex", gap: 6 }}>
              <button
                className="btn-ghost btn-sm mono"
                style={{ padding: 0 }}
                title="Load this draft into the stream controls."
                onClick={() => {
                  setInstrument(w.instrument);
                  setTimeframe(w.timeframe);
                }}
              >
                {w.instrument} · {w.timeframe}
              </button>
              <button
                className="btn-ghost btn-sm"
                style={{ padding: 0 }}
                aria-label={`Remove ${w.instrument} ${w.timeframe} from watchlist`}
                title="Remove this local draft."
                onClick={() => setWatchlist((list) => list.filter((x) => x !== w))}
              >
                ×
              </button>
            </span>
          ))}
        </div>
      </div>
    </section>
  );
}

/** Platform timestamps are naive UTC (no suffix) — normalise before parsing. */
function utcTime(iso: string): string {
  const normalized = /Z$|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`;
  return `${new Date(normalized).toISOString().slice(11, 19)} UTC`;
}

function QuoteCell({ label, value }: { label: string; value: string }) {
  return (
    <div className="quote-cell">
      <span className="faint">{label}</span>
      <strong className="mono">{value}</strong>
    </div>
  );
}
