/**
 * Trading workspace.
 *
 * Every panel here is driven by real platform endpoints:
 * - Market data state comes from GET /tools (honest statuses) and quotes are
 *   attempted through the real invoke API — today the tools are
 *   `unconfigured`, and that exact state is what the user sees.
 * - The risk calculator computes through POST /tools/math.evaluate/invoke —
 *   the platform's deterministic math service, never client-side arithmetic.
 * - Chart intake validates files locally and previews them; the analysis
 *   service does not exist yet, so the panel says exactly that.
 * - Demo/real trading panels are not active: their APIs are Eurelia's
 *   mission, not part of the platform foundation.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { missions, tools } from "@/api/endpoints";
import type { Mission, ToolStatus } from "@/api/types";
import { ErrorBanner, UnavailableBanner } from "@/components/ErrorBanner";
import { Loading, StatusChip, formatTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

const MARKET_TOOLS = ["market.quote", "market.candles"];

// Chart intake limits — client-side validation only, enforced before preview.
const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
const IMAGE_MAX_BYTES = 5 * 1024 * 1024;

export function WorkspaceView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [toolList, setToolList] = useState<ToolStatus[] | null>(null);
  const [recentMissions, setRecentMissions] = useState<Mission[] | null>(null);

  const active = stage === "active";

  const load = useCallback(async () => {
    try {
      const [t, m] = await Promise.all([tools.list(), missions.list(5)]);
      setToolList(t);
      setRecentMissions(m.items);
      clear();
    } catch (err) {
      capture(err);
    }
  }, [capture, clear]);

  useEffect(() => {
    if (active) void load();
  }, [active, load]);

  const marketTools = (toolList ?? []).filter((t) => MARKET_TOOLS.includes(t.name));

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Workspace</h1>
          <p>
            Market state, risk arithmetic and mission activity — every value on
            this page comes from the platform API in real time.
          </p>
        </div>
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void load()} />
        </div>
      ) : null}

      <div className="grid-2">
        <MarketPanel
          marketTools={marketTools}
          loading={toolList === null}
          onQuoteError={capture}
        />
        <RiskCalculator onComputeError={capture} />
        <ChartIntakePanel />
        <MissionActivity missions={recentMissions} loading={recentMissions === null} />
        <TradingPanel />
      </div>
    </div>
  );
}

// --------------------------------------------------------------------- //

function MarketPanel({
  marketTools,
  loading,
  onQuoteError,
}: {
  marketTools: ToolStatus[];
  loading: boolean;
  onQuoteError: (err: unknown) => void;
}) {
  const [instrument, setInstrument] = useState("EURUSD");
  const [quote, setQuote] = useState<Record<string, unknown> | null>(null);
  const [quoteError, setQuoteError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [fetchedAt, setFetchedAt] = useState<string | null>(null);

  const configured = marketTools.some((t) => t.status === "operational");

  async function fetchQuote() {
    setBusy(true);
    setQuote(null);
    setQuoteError(null);
    try {
      const result = await tools.invoke("market.quote", { instrument: instrument.trim() });
      setQuote(result.output);
      setFetchedAt(new Date().toISOString());
    } catch (err) {
      if (err instanceof ApiError) setQuoteError(err);
      else onQuoteError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel panel-pad" aria-label="Market data">
      <h3>Market data</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Status is read from the platform's tool registry — never assumed.
      </p>

      {loading ? (
        <Loading>Loading tool status…</Loading>
      ) : marketTools.length === 0 ? (
        <p className="faint">Market tools are not registered on this server.</p>
      ) : (
        <div style={{ display: "flex", gap: "var(--space-3)", flexWrap: "wrap", marginBottom: "var(--space-4)" }}>
          {marketTools.map((t) => (
            <div
              key={t.name}
              style={{
                padding: "var(--space-2) var(--space-3)",
                border: "1px solid var(--line)",
                borderRadius: "var(--radius-md)",
              }}
            >
              <div className="mono" style={{ fontSize: "var(--text-sm)" }}>{t.name}</div>
              <StatusChip status={t.status} />
            </div>
          ))}
        </div>
      )}

      {marketTools.some((t) => t.status === "unconfigured") ? (
        <UnavailableBanner title="Market data not connected">
          No market-data provider is configured on the server, so quotes and
          candles are unavailable. The buttons below issue real requests —
          the server's honest refusal is shown verbatim.
        </UnavailableBanner>
      ) : null}

      <div style={{ display: "flex", gap: "var(--space-3)", marginTop: "var(--space-4)", flexWrap: "wrap" }}>
        <input
          className="input mono"
          style={{ maxWidth: 160 }}
          value={instrument}
          onChange={(e) => setInstrument(e.target.value)}
          aria-label="Instrument symbol"
          placeholder="EURUSD"
          maxLength={32}
        />
        <button className="btn" disabled={busy || !instrument.trim()} onClick={() => void fetchQuote()}>
          {busy ? <span className="spinner" aria-hidden="true" /> : null}
          Fetch quote
        </button>
        {fetchedAt && quote ? (
          <span className="freshness freshness-live">fetched {formatTime(fetchedAt)}</span>
        ) : null}
      </div>

      {quoteError ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <ErrorBanner error={quoteError} />
        </div>
      ) : null}
      {quote ? (
        <dl className="kv" style={{ marginTop: "var(--space-4)" }}>
          {Object.entries(quote).map(([k, v]) => (
            <div key={k} style={{ display: "contents" }}>
              <dt>{k}</dt>
              <dd className="mono tnum">{String(v)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {configured && !quote && !quoteError && !busy ? (
        <p className="faint" style={{ marginTop: "var(--space-3)" }}>No quote fetched yet.</p>
      ) : null}
    </section>
  );
}

// --------------------------------------------------------------------- //

function RiskCalculator({ onComputeError }: { onComputeError: (err: unknown) => void }) {
  const [account, setAccount] = useState("100000");
  const [riskPct, setRiskPct] = useState("1");
  const [entry, setEntry] = useState("1.0850");
  const [stop, setStop] = useState("1.0800");
  const [result, setResult] = useState<{ expression: string; value: number } | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function compute() {
    const a = Number(account);
    const r = Number(riskPct);
    const en = Number(entry);
    const st = Number(stop);
    setError(null);
    if ([a, r, en, st].some((n) => !Number.isFinite(n))) {
      setError(
        new ApiError({
          status: 422,
          code: "validation_failed",
          message: "Enter valid numbers for account, risk %, entry and stop.",
        }),
      );
      return;
    }
    const expression = `(${a} * ${r} / 100) / abs(${en} - ${st})`;
    setBusy(true);
    setResult(null);
    try {
      const res = await tools.invoke("math.evaluate", { expression });
      const value = Number(res.output.value);
      if (!Number.isFinite(value)) throw new Error("no value");
      setResult({ expression, value });
    } catch (err) {
      if (err instanceof ApiError) setError(err);
      else
        onComputeError(
          err instanceof Error ? err : new Error("The math service returned no value."),
        );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel panel-pad" aria-label="Risk calculator">
      <h3>Risk calculator</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Position sizing computed by the platform's deterministic math service —
        the exact expression is shown, evaluated server-side.
      </p>

      <div className="grid-2" style={{ gap: "var(--space-3)" }}>
        <div>
          <label className="label" htmlFor="rc-account">Account size</label>
          <input
            id="rc-account"
            className="input mono tnum"
            inputMode="decimal"
            value={account}
            onChange={(e) => setAccount(e.target.value)}
          />
        </div>
        <div>
          <label className="label" htmlFor="rc-risk">Risk %</label>
          <input
            id="rc-risk"
            className="input mono tnum"
            inputMode="decimal"
            value={riskPct}
            onChange={(e) => setRiskPct(e.target.value)}
          />
        </div>
        <div>
          <label className="label" htmlFor="rc-entry">Entry price</label>
          <input
            id="rc-entry"
            className="input mono tnum"
            inputMode="decimal"
            value={entry}
            onChange={(e) => setEntry(e.target.value)}
          />
        </div>
        <div>
          <label className="label" htmlFor="rc-stop">Stop price</label>
          <input
            id="rc-stop"
            className="input mono tnum"
            inputMode="decimal"
            value={stop}
            onChange={(e) => setStop(e.target.value)}
          />
        </div>
      </div>

      <button
        className="btn btn-primary"
        style={{ marginTop: "var(--space-4)" }}
        disabled={busy}
        onClick={() => void compute()}
      >
        {busy ? <span className="spinner" aria-hidden="true" /> : null}
        Compute position size
      </button>

      {error ? (
        <div style={{ marginTop: "var(--space-3)" }}>
          <ErrorBanner error={error} />
        </div>
      ) : null}

      {result ? (
        <div style={{ marginTop: "var(--space-4)" }}>
          <div className="section-title">Position size (risk amount ÷ stop distance)</div>
          <div className="stat-row">
            <div className="stat">
              <div className="stat-value">{result.value.toLocaleString(undefined, { maximumFractionDigits: 4 })}</div>
              <div className="stat-label">units</div>
            </div>
          </div>
          <p className="faint mono" style={{ marginTop: "var(--space-3)", overflowWrap: "anywhere" }}>
            {result.expression} = {result.value} — computed by math.evaluate on the server.
          </p>
        </div>
      ) : null}
    </section>
  );
}

// --------------------------------------------------------------------- //

function ChartIntakePanel() {
  const [file, setFile] = useState<{ name: string; size: number; url: string } | null>(null);
  const [validation, setValidation] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);

  useEffect(() => {
    return () => {
      if (file) URL.revokeObjectURL(file.url);
    };
  }, [file]);

  function accept(f: File | null | undefined) {
    setValidation(null);
    if (!f) return;
    if (!IMAGE_TYPES.includes(f.type)) {
      setValidation(`Unsupported format “${f.type || "unknown"}”. Use PNG, JPEG or WebP.`);
      return;
    }
    if (f.size > IMAGE_MAX_BYTES) {
      setValidation(`File is ${(f.size / 1048576).toFixed(1)} MB — the limit is 5 MB.`);
      return;
    }
    if (file) URL.revokeObjectURL(file.url);
    setFile({ name: f.name, size: f.size, url: URL.createObjectURL(f) });
  }

  return (
    <section className="panel panel-pad" aria-label="Chart screenshot intake">
      <h3>Chart screenshot</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Select a chart screenshot to prepare it for analysis. Validation and
        preview happen in your browser.
      </p>

      {validation ? (
        <div style={{ marginBottom: "var(--space-3)" }}>
          <ErrorBanner error={new ApiError({ status: 422, code: "validation_failed", message: validation })} />
        </div>
      ) : null}

      {!file ? (
        <label
          className={`dropzone${dragOver ? " dragover" : ""}`}
          style={{ display: "block", cursor: "pointer" }}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            accept(e.dataTransfer.files?.[0]);
          }}
        >
          <input
            type="file"
            accept="image/png,image/jpeg,image/webp"
            style={{ display: "none" }}
            onChange={(e) => accept(e.target.files?.[0])}
          />
          <strong>Drop a chart screenshot or click to choose</strong>
          <div className="faint">PNG, JPEG or WebP · up to 5 MB</div>
        </label>
      ) : (
        <div>
          <img className="chart-preview" src={file.url} alt={`Chart screenshot ${file.name}`} />
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            {file.name} · {(file.size / 1024).toFixed(0)} KB — validated, ready for analysis.
          </p>
          <button className="btn btn-sm" onClick={() => {
            URL.revokeObjectURL(file.url);
            setFile(null);
          }}>
            Remove
          </button>
        </div>
      )}

      <div style={{ marginTop: "var(--space-4)" }}>
        <UnavailableBanner title="Chart analysis not connected">
          The platform has no chart-image analysis service yet (not part of
          Mission 01). Your file stays in this browser — it is not uploaded.
          When the analysis endpoint ships, this panel will submit the
          validated image to it and render real results.
        </UnavailableBanner>
      </div>
    </section>
  );
}

// --------------------------------------------------------------------- //

function MissionActivity({
  missions,
  loading,
}: {
  missions: Mission[] | null;
  loading: boolean;
}) {
  return (
    <section className="panel panel-pad" aria-label="Recent missions">
      <h3>Mission activity</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Latest research runs from the orchestrator.
      </p>
      {loading ? (
        <Loading>Loading missions…</Loading>
      ) : !missions || missions.length === 0 ? (
        <p className="faint">No missions run yet.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>Workflow</th>
              <th>Status</th>
              <th>Finished</th>
            </tr>
          </thead>
          <tbody>
            {missions.map((m) => (
              <tr key={m.mission_id}>
                <td className="mono">{m.workflow}</td>
                <td>
                  <StatusChip status={m.status} />
                  {m.error_count > 0 ? (
                    <span className="faint"> {m.error_count} error{m.error_count > 1 ? "s" : ""}</span>
                  ) : null}
                </td>
                <td>{formatTime(m.finished_at ?? m.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

// --------------------------------------------------------------------- //

function TradingPanel() {
  return (
    <section className="panel panel-pad" aria-label="Trading">
      <h3>Trading</h3>
      <p className="faint" style={{ marginBottom: "var(--space-4)" }}>
        Order execution is a separate, explicitly gated concern — it is never
        mixed with analysis views.
      </p>
      <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
        <div
          style={{
            border: "1px solid var(--line)",
            borderRadius: "var(--radius-md)",
            padding: "var(--space-4)",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "var(--space-3)" }}>
            <strong>Demo trading</strong>
            <span className="chip chip-faint">not connected</span>
          </div>
          <p className="faint" style={{ margin: "var(--space-2) 0 0" }}>
            Demo order and position APIs are part of the market-infrastructure
            mission (Eurelia) and are not implemented yet. No order controls
            are shown until they exist.
          </p>
        </div>
        <div
          style={{
            border: "1px solid var(--line)",
            borderRadius: "var(--radius-md)",
            padding: "var(--space-4)",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "var(--space-3)" }}>
            <strong>Real-money trading</strong>
            <span className="chip chip-danger">disabled</span>
          </div>
          <p className="faint" style={{ margin: "var(--space-2) 0 0" }}>
            Real-money operations are forbidden in this milestone. The platform
            gates the real:trade permission off at runtime; this interface
            contains no real-money controls at all.
          </p>
        </div>
      </div>
    </section>
  );
}
