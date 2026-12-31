/**
 * Market — real market workspace.
 *
 * Everything here runs against the integrated platform:
 * - Provider status bar from the real `market.health` tool (provider name,
 *   state, circuit breaker, clock drift) — honestly labelled REST polling.
 * - Interactive candle chart from real `market.candles` output (Binance via
 *   the platform); symbol/timeframe limited to backend-accepted values;
 *   the still-forming candle is marked.
 * - Bid/ask/spread from real `market.quote`.
 * - Price alert rules via the real alert tools (create/list/evaluate —
 *   exactly the operations the backend exposes, no more).
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/api/client";
import { alertRules, market } from "@/api/endpoints";
import {
  TIMEFRAMES,
  type AlertKind,
  type AlertRule,
  type CandlesResult,
  type MarketHealth,
  type QuoteResult,
} from "@/api/types";
import { CandleChart } from "@/components/CandleChart";
import { LiveMarketPanel } from "@/components/LiveMarketPanel";
import { ErrorBanner, UnavailableBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, StatusChip, formatTime, relativeTime } from "@/components/ui";
import { providerLabel } from "@/api/providerLabels";
import { useApiError, useSession } from "@/state/session";
import { useDocumentVisible } from "@/state/useDocumentVisible";

const SYMBOLS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT"];
const POLL_MS = 30_000;

export function MarketView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [health, setHealth] = useState<MarketHealth | null>(null);
  const [healthAt, setHealthAt] = useState<number | null>(null);
  const [symbol, setSymbol] = useState("BTCUSDT");
  const [timeframe, setTimeframe] = useState<string>("1h");
  const [candles, setCandles] = useState<CandlesResult | null>(null);
  const [candlesLoading, setCandlesLoading] = useState(false);
  const [candlesError, setCandlesError] = useState<ApiError | null>(null);
  const [quote, setQuote] = useState<QuoteResult | null>(null);
  const [quoteAt, setQuoteAt] = useState<number | null>(null);
  const [quoteBusy, setQuoteBusy] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  // Battery-aware: suspend status polling while the tab is hidden.
  const visible = useDocumentVisible();

  const active = stage === "active";

  const loadHealth = useCallback(async () => {
    try {
      const result = await market.health();
      setHealth(result.output);
      setHealthAt(Date.now());
    } catch (err) {
      capture(err);
    }
  }, [capture]);

  const loadCandles = useCallback(
    async (instrument: string, tf: string) => {
      setCandlesLoading(true);
      setCandlesError(null);
      try {
        const result = await market.candles(instrument, tf, 200);
        setCandles(result.output);
        clear();
      } catch (err) {
        setCandles(null);
        if (err instanceof ApiError) setCandlesError(err);
        else capture(err);
      } finally {
        setCandlesLoading(false);
      }
    },
    [capture, clear],
  );

  const loadQuote = useCallback(
    async (instrument: string) => {
      setQuoteBusy(true);
      try {
        const result = await market.quote(instrument);
        setQuote(result.output);
        setQuoteAt(Date.now());
        clear();
      } catch (err) {
        capture(err);
      } finally {
        setQuoteBusy(false);
      }
    },
    [capture, clear],
  );

  useEffect(() => {
    if (!active || !visible) return;
    void loadHealth();
    const id = setInterval(() => void loadHealth(), POLL_MS);
    pollRef.current = id;
    return () => clearInterval(id);
  }, [active, visible, loadHealth]);

  useEffect(() => {
    if (active) void loadCandles(symbol, timeframe);
  }, [active, symbol, timeframe, loadCandles]);

  useEffect(() => {
    if (active) void loadQuote(symbol);
  }, [active, symbol, loadQuote]);

  // REST polling (labelled everywhere as polling, never a stream): after a
  // provider failure the SAME poll retries — a transient outage (or the
  // platform's circuit-breaker cooldown) must not leave the chart broken
  // until the user changes instruments.
  useEffect(() => {
    if (!active || !visible) return;
    const id = setInterval(() => {
      void loadCandles(symbol, timeframe);
      void loadQuote(symbol);
    }, POLL_MS);
    return () => clearInterval(id);
  }, [active, visible, symbol, timeframe, loadCandles, loadQuote]);

  const providerUnconfigured =
    health?.status === "unconfigured" || health?.status === "unavailable";

  const spread = quote ? quote.ask - quote.bid : null;
  const latest = candles?.candles[candles.candles.length - 1] ?? null;

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Market</h1>
          <p>
            Real market data through the platform's Binance provider — REST
            polling, not a stream. Statuses are the server's own.
          </p>
        </div>
        {healthAt ? (
          <span className="freshness freshness-live">
            status updated {relativeTime(new Date(healthAt).toISOString())}
          </span>
        ) : null}
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void loadHealth()} />
        </div>
      ) : null}

      {/* Live SSE workstation (Mission 05 §4) — explicit opt-in */}
      <LiveMarketPanel key={symbol} initialInstrument={symbol} />

      {/* Provider health bar — honest, from market.health */}
      <section className="provider-bar" aria-label="Market data provider status">
        {!visible ? (
          <span className="chip chip-warn" title="Polling is suspended while this tab is in the background.">
            polling paused (tab hidden)
          </span>
        ) : null}
        {health === null ? (
          <Loading>Checking provider…</Loading>
        ) : (
          <>
            <strong className="mono">{health.provider ?? "no provider"}</strong>
            {providerLabel(health.provider) ? (
              <span
                className="faint"
                title="What this provider's feed IS (derived from the provider the platform reports — never a capability it does not have)."
              >
                {providerLabel(health.provider)}
              </span>
            ) : null}
            <StatusChip status={health.status} />
            <span className="faint">{health.detail}</span>
            {health.state && health.state !== "operational" ? (
              <span className="chip chip-warn">{health.state}</span>
            ) : null}
            {typeof health.consecutive_failures === "number" && health.consecutive_failures > 0 ? (
              <span className="faint">{health.consecutive_failures} consecutive failures</span>
            ) : null}
            {health.circuit_open_until ? (
              <span className="chip chip-danger">
                circuit open until {formatTime(health.circuit_open_until)}
              </span>
            ) : null}
            {typeof health.clock_drift_seconds === "number" ? (
              <span className="faint">clock drift {health.clock_drift_seconds.toFixed(2)}s</span>
            ) : null}
            {health.quote_type ? (
              <span
                className="chip chip-faint"
                title="Cross-provider semantics from the platform: what this provider's data IS. A two-sided book is executable pricing; a single published rate is a reference — never shown as tradable intraday prices."
              >
                {health.quote_type === "two_sided_book"
                  ? "two-sided book"
                  : health.quote_type === "single_rate_reference"
                    ? "single reference rate"
                    : health.quote_type}
                {typeof health.executable_pricing === "boolean"
                  ? health.executable_pricing
                    ? " · executable"
                    : " · not executable"
                  : ""}
                {typeof health.intraday === "boolean"
                  ? health.intraday
                    ? " · intraday"
                    : " · daily"
                  : ""}
              </span>
            ) : null}
            {health.stream ? (
              <span
                className={`chip ${health.stream.connected ? "chip-ok" : "chip-warn"}`}
                title={`The platform's live stream layer (from market.health): ${health.stream.connected ? "connected" : "not connected"}${typeof health.stream.sequence_gaps === "number" ? ` · ${health.stream.sequence_gaps} sequence gaps` : ""}${typeof health.stream.reconnects === "number" ? ` · ${health.stream.reconnects} reconnects` : ""}${health.stream.last_message_at ? ` · last message ${health.stream.last_message_at}` : ""}.`}
              >
                stream layer: {health.stream.connected ? "connected" : health.stream.running ? "running" : "idle"}
                {typeof health.stream.sequence_gaps === "number" && health.stream.sequence_gaps > 0
                  ? ` · ${health.stream.sequence_gaps} gaps`
                  : ""}
                {typeof health.stream.reconnects === "number" && health.stream.reconnects > 0
                  ? ` · ${health.stream.reconnects} reconnects`
                  : ""}
              </span>
            ) : null}
            <span
              className="chip chip-faint"
              title="The platform polls REST endpoints; it never claims a live stream."
              style={{ marginLeft: "auto" }}
            >
              REST polling · not a stream
            </span>
          </>
        )}
      </section>

      {/* Controls */}
      <div className="market-controls">
        <div className="field">
          <label className="label" htmlFor="mkt-symbol">Instrument</label>
          <input
            id="mkt-symbol"
            className="input mono"
            list="mkt-symbols"
            value={symbol}
            maxLength={32}
            onChange={(e) => setSymbol(e.target.value.toUpperCase())}
            placeholder="BTCUSDT"
          />
          <datalist id="mkt-symbols">
            {SYMBOLS.map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        </div>
        <div className="field">
          <label className="label" htmlFor="mkt-tf">Timeframe</label>
          <select
            id="mkt-tf"
            className="select"
            value={timeframe}
            onChange={(e) => setTimeframe(e.target.value)}
          >
            {TIMEFRAMES.map((tf) => (
              <option key={tf} value={tf}>{tf}</option>
            ))}
          </select>
        </div>
        <button
          className="btn"
          disabled={candlesLoading}
          onClick={() => void loadCandles(symbol, timeframe)}
        >
          {candlesLoading ? <span className="spinner" aria-hidden="true" /> : null}
          Refresh candles
        </button>
        <button
          className="btn"
          disabled={quoteBusy}
          onClick={() => void loadQuote(symbol)}
        >
          {quoteBusy ? <span className="spinner" aria-hidden="true" /> : null}
          Refresh quote
        </button>
      </div>

      {/* Quote */}
      <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Current quote">
        <h3>Quote · {symbol}</h3>
        {quote ? (
          <>
            <div className="quote-grid" style={{ marginTop: "var(--space-4)" }}>
              <div className="quote-cell">
                <div className="quote-value">{quote.bid}</div>
                <div className="quote-label">bid</div>
              </div>
              <div className="quote-cell">
                <div className="quote-value">{quote.ask}</div>
                <div className="quote-label">ask</div>
              </div>
              <div className="quote-cell">
                <div className="quote-value">{quote.mid}</div>
                <div className="quote-label">mid</div>
              </div>
              <div className="quote-cell">
                <div className="quote-value">{spread != null ? spread.toPrecision(4) : "—"}</div>
                <div className="quote-label">spread</div>
              </div>
            </div>
            <p className="faint" style={{ marginTop: "var(--space-3)", marginBottom: 0 }}>
              provider {quote.provider} · quality {quote.quality} · provider
              timestamp {formatTime(quote.timestamp)}
              {quoteAt ? ` · fetched ${relativeTime(new Date(quoteAt).toISOString())}` : ""} (polled)
            </p>
          </>
        ) : (
          <p className="faint" style={{ marginTop: "var(--space-3)" }}>
            No quote fetched yet.
          </p>
        )}
      </section>

      {/* Candle chart */}
      <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Candle chart">
        <h3>
          {symbol} · {timeframe}
          {candles ? (
            <span className="faint" style={{ fontWeight: 400, marginLeft: 10 }}>
              {candles.candles.length} candles · provider {candles.provider} ·
              latest open {candles.freshness.latest_opened_at ? formatTime(candles.freshness.latest_opened_at) : "—"}
            </span>
          ) : null}
        </h3>
        <div style={{ marginTop: "var(--space-4)" }}>
          {candlesError ? (
            <ErrorBanner error={candlesError} onRetry={() => void loadCandles(symbol, timeframe)} />
          ) : candlesLoading ? (
            <Loading>Loading candles from the provider…</Loading>
          ) : candles && candles.candles.length > 0 ? (
            <CandleChart
              candles={candles.candles}
              forming={candles.freshness.latest_complete === false}
              instrument={symbol}
              timeframe={timeframe}
              ariaLabel={`${symbol} ${timeframe} candlestick chart`}
            />
          ) : candles ? (
            <EmptyState title="No candles returned" hint="The provider returned an empty series for this instrument." />
          ) : null}
        </div>
        {providerUnconfigured ? (
          <div style={{ marginTop: "var(--space-3)" }}>
            <UnavailableBanner title="Market data not connected">
              No provider is configured on the server (or its driver is
              unavailable). The controls above issue real requests — the
              server's honest refusal is shown verbatim.
            </UnavailableBanner>
          </div>
        ) : null}
        {latest && !latest.complete ? (
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            The last candle is still forming (provider reports{" "}
            <code>complete=false</code>) — drawn hollow, never treated as a
            final close.
          </p>
        ) : null}
      </section>

      <AlertsPanel symbol={symbol} onError={capture} />
    </div>
  );
}

// --------------------------------------------------------------------- //

/**
 * Price alert rules — create/list/evaluate, exactly the operations the
 * backend exposes. Platform notifications (mission completion etc.) are a
 * separate concept and live in the Notifications view.
 */
function AlertsPanel({
  symbol,
  onError,
}: {
  symbol: string;
  onError: (err: unknown) => void;
}) {
  const [rules, setRules] = useState<AlertRule[] | null>(null);
  const [kind, setKind] = useState<AlertKind>("price_above");
  const [threshold, setThreshold] = useState("");
  const [instrument, setInstrument] = useState(symbol);
  const [busy, setBusy] = useState(false);
  const [evalResult, setEvalResult] = useState<string | null>(null);
  const [localError, setLocalError] = useState<ApiError | null>(null);

  useEffect(() => setInstrument(symbol), [symbol]);

  const load = useCallback(async () => {
    try {
      const result = await alertRules.list();
      setRules(result.output.rules);
    } catch (err) {
      onError(err);
    }
  }, [onError]);

  useEffect(() => {
    void load();
  }, [load]);

  async function createRule() {
    const t = Number(threshold);
    if (!Number.isFinite(t) || t <= 0) {
      setLocalError(
        new ApiError({
          status: 422,
          code: "validation_failed",
          message: "Threshold must be a positive number.",
        }),
      );
      return;
    }
    setBusy(true);
    setLocalError(null);
    try {
      await alertRules.set({ instrument: instrument.trim(), kind, threshold: t });
      setThreshold("");
      await load();
    } catch (err) {
      if (err instanceof ApiError) setLocalError(err);
      else onError(err);
    } finally {
      setBusy(false);
    }
  }

  async function evaluate() {
    setBusy(true);
    setEvalResult(null);
    try {
      const result = await alertRules.evaluate();
      const { evaluated, triggered } = result.output;
      setEvalResult(
        `Evaluated ${evaluated} active rule(s) against persisted observations — ${triggered} triggered. Triggered rules send you a platform notification (subject to cooldown).`,
      );
    } catch (err) {
      if (err instanceof ApiError) setLocalError(err);
      else onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel panel-pad" aria-label="Price alert rules">
      <h3>Price alerts</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Rules are evaluated against persisted market observations when you (or
        the platform) run an evaluation — polling, not continuous monitoring.
        Triggered rules create platform notifications.
      </p>

      {localError ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner error={localError} />
        </div>
      ) : null}
      {evalResult ? (
        <div className="banner banner-info" role="status" style={{ marginBottom: "var(--space-3)" }}>
          <div className="banner-body">{evalResult}</div>
        </div>
      ) : null}

      <div className="market-controls">
        <div className="field">
          <label className="label" htmlFor="alert-instrument">Instrument</label>
          <input
            id="alert-instrument"
            className="input mono"
            value={instrument}
            maxLength={32}
            onChange={(e) => setInstrument(e.target.value.toUpperCase())}
          />
        </div>
        <div className="field">
          <label className="label" htmlFor="alert-kind">Condition</label>
          <select
            id="alert-kind"
            className="select"
            value={kind}
            onChange={(e) => setKind(e.target.value as AlertKind)}
          >
            <option value="price_above">price above</option>
            <option value="price_below">price below</option>
            <option value="percent_change">% change in window</option>
          </select>
        </div>
        <div className="field">
          <label className="label" htmlFor="alert-threshold">Threshold</label>
          <input
            id="alert-threshold"
            className="input mono tnum"
            inputMode="decimal"
            value={threshold}
            onChange={(e) => setThreshold(e.target.value)}
            placeholder="e.g. 60000"
          />
        </div>
        <button className="btn btn-primary" disabled={busy || !threshold} onClick={() => void createRule()}>
          {busy ? <span className="spinner" aria-hidden="true" /> : null}
          Create rule
        </button>
        <button className="btn" disabled={busy} onClick={() => void evaluate()}>
          Evaluate now
        </button>
      </div>

      {rules === null ? (
        <Loading>Loading rules…</Loading>
      ) : rules.length === 0 ? (
        <EmptyState title="No alert rules" hint="Create one above — it persists on the server." />
      ) : (
        <div>
          {rules.map((r) => (
            <div className="rule-row" key={r.id}>
              <span className="mono">{r.instrument}</span>
              <span>
                {r.kind === "price_above"
                  ? "above"
                  : r.kind === "price_below"
                    ? "below"
                    : "% change"}{" "}
                <strong className="tnum">{r.threshold}</strong>
              </span>
              <span className="faint">
                window {r.window_minutes}m · cooldown {r.cooldown_seconds}s
              </span>
              {r.last_value != null ? (
                <span className="faint tnum">last value {r.last_value}</span>
              ) : null}
              <StatusChip status={r.status} />
              {r.last_triggered_at ? (
                <span className="faint">triggered {relativeTime(r.last_triggered_at)}</span>
              ) : null}
            </div>
          ))}
          <p className="faint" style={{ marginTop: "var(--space-3)" }}>
            The backend exposes create, list and evaluate for rules — disable
            and delete are not part of the platform contract yet, so they are
            deliberately absent here.
          </p>
        </div>
      )}
    </section>
  );
}
