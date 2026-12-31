/**
 * Research — strategy research workspace over the real integrated stack.
 *
 * Flow: pick a catalog strategy (strategy.list) → fetch real candles
 * (market.candles) → review the caller-supplied instrument contract → run
 * the real strategy_research mission (deterministic engines, optional
 * cross-check) → evidence card + backtest + chart with the strategy's own
 * levels. Analysis only — no order controls; paper practice lives in the
 * Paper view, deliberately separate.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import {
  market,
  runStrategyResearch,
  strategy,
  type InstrumentSpecInput,
  type StrategyResearchMission,
} from "@/api/endpoints";
import {
  TIMEFRAMES,
  type CandlesResult,
  type StrategyDescriptor,
} from "@/api/types";
import { CandleChart, type StrategyLevels } from "@/components/CandleChart";
import { ChartIntakePanel } from "@/components/ChartIntake";
import { ResearchResultCard } from "@/components/ResearchResultCard";
import { RiskCalculator } from "@/components/RiskCalculator";
import { ErrorBanner, InfoBanner, UnavailableBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

/** Default caller-supplied contract: Binance-style crypto spot unit. */
const DEFAULT_SPEC: InstrumentSpecInput = {
  symbol: "BTCUSDT",
  asset_class: "crypto",
  base: "BTC",
  quote: "USDT",
  contract_size: "1",
  tick_size: "0.01",
  pip_size: "0.01",
  lot_step: "0.00001",
  min_volume: "0.00001",
  max_volume: "1000",
  price_precision: 2,
  volume_precision: 5,
  account_currency: "USDT",
  quote_to_account_rate: null,
};

export function ResearchView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [catalog, setCatalog] = useState<StrategyDescriptor[] | null>(null);
  const [kind, setKind] = useState("");
  const [symbol, setSymbol] = useState("BTCUSDT");
  const [timeframe, setTimeframe] = useState("1h");
  const [candleCount, setCandleCount] = useState(120);
  const [equity, setEquity] = useState("10000");
  const [riskPct, setRiskPct] = useState("1");
  const [crossCheck, setCrossCheck] = useState(true);
  const [spec, setSpec] = useState<InstrumentSpecInput>(DEFAULT_SPEC);
  const [showSpec, setShowSpec] = useState(false);
  const [candles, setCandles] = useState<CandlesResult | null>(null);
  const [mission, setMission] = useState<StrategyResearchMission | null>(null);
  const [running, setRunning] = useState(false);
  const [fetching, setFetching] = useState(false);
  const [runError, setRunError] = useState<ApiError | null>(null);

  const active = stage === "active";

  useEffect(() => {
    if (!active) return;
    strategy
      .catalog()
      .then((result) => {
        setCatalog(result.output.strategies);
        setKind((k) => k || result.output.strategies[0]?.kind || "");
        clear();
      })
      .catch(capture);
  }, [active, capture, clear]);

  // Keep the spec symbol in sync with the selected research symbol.
  useEffect(() => {
    setSpec((s) => ({ ...s, symbol }));
  }, [symbol]);

  const fetchCandles = useCallback(async () => {
    setFetching(true);
    setRunError(null);
    try {
      const result = await market.candles(symbol, timeframe, candleCount);
      setCandles(result.output);
      clear();
    } catch (err) {
      setCandles(null);
      if (err instanceof ApiError) setRunError(err);
      else capture(err);
    } finally {
      setFetching(false);
    }
  }, [symbol, timeframe, candleCount, capture, clear]);

  const selected = catalog?.find((c) => c.kind === kind) ?? null;

  async function run() {
    if (!candles) {
      await fetchCandles();
    }
    const series = candles?.candles.filter((c) => c.complete) ?? [];
    if (series.length < 2) {
      setRunError(
        new ApiError({
          status: 422,
          code: "validation_failed",
          message: "Need at least 2 completed candles — fetch data first.",
        }),
      );
      return;
    }
    setRunning(true);
    setRunError(null);
    try {
      const result = await runStrategyResearch({
        kind,
        candles: series.slice(-400).map((c) => ({
          opened_at: c.opened_at,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
          volume: c.volume,
          complete: c.complete,
        })),
        instrument: spec,
        initial_equity: equity,
        risk_pct: (Number(riskPct) / 100).toFixed(4),
        cross_check: crossCheck,
      });
      setMission(result);
      clear();
    } catch (err) {
      if (err instanceof ApiError) setRunError(err);
      else capture(err);
    } finally {
      setRunning(false);
    }
  }

  const levels: StrategyLevels | null =
    mission?.summary?.signal && candles
      ? {
          label: `${mission.summary.signal.strategy_kind} v${mission.summary.signal.strategy_version} · ${timeframe} · result ${mission.mission_id}`,
          entry: mission.summary.signal.entry,
          stop: mission.summary.signal.stop,
          target: mission.summary.signal.target,
        }
      : null;

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Research</h1>
          <p>
            Deterministic strategy evaluation and backtesting through the
            platform's zhimski-quant engines — every number below is computed
            by the server from the fetched candles.
          </p>
        </div>
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void fetchCandles()} />
        </div>
      ) : null}

      <InfoBanner>
        Research results are <strong>analysis only</strong> — they are never
        orders. Paper practice is a separate, explicitly simulated workflow in
        the Paper view.
      </InfoBanner>

      {/* Runner */}
      <section className="panel panel-pad" style={{ marginTop: "var(--space-4)", marginBottom: "var(--space-5)" }} aria-label="Strategy research runner">
        <h3>Run a strategy research mission</h3>
        {catalog === null ? (
          <Loading>Loading strategy catalog…</Loading>
        ) : catalog.length === 0 ? (
          <EmptyState title="No strategies in the catalog" />
        ) : (
          <>
            <div className="market-controls" style={{ marginTop: "var(--space-4)" }}>
              <div className="field" style={{ minWidth: 220 }}>
                <label className="label" htmlFor="res-kind">Strategy (catalog)</label>
                <select
                  id="res-kind"
                  className="select"
                  value={kind}
                  onChange={(e) => setKind(e.target.value)}
                >
                  {catalog.map((s) => (
                    <option key={s.kind} value={s.kind}>
                      {s.name} ({s.kind}) v{s.version}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label className="label" htmlFor="res-symbol">Instrument</label>
                <input
                  id="res-symbol"
                  className="input mono"
                  value={symbol}
                  maxLength={32}
                  onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="res-tf">Timeframe</label>
                <select
                  id="res-tf"
                  className="select"
                  value={timeframe}
                  onChange={(e) => setTimeframe(e.target.value)}
                >
                  {TIMEFRAMES.map((tf) => (
                    <option key={tf} value={tf}>{tf}</option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label className="label" htmlFor="res-count">Candles</label>
                <input
                  id="res-count"
                  className="input mono tnum"
                  type="number"
                  min={10}
                  max={400}
                  value={candleCount}
                  onChange={(e) => setCandleCount(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="res-equity">Initial equity</label>
                <input
                  id="res-equity"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={equity}
                  onChange={(e) => setEquity(e.target.value)}
                />
              </div>
              <div className="field">
                <label className="label" htmlFor="res-risk">Risk % per trade</label>
                <input
                  id="res-risk"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={riskPct}
                  onChange={(e) => setRiskPct(e.target.value)}
                />
              </div>
            </div>

            <div className="market-controls">
              <label style={{ display: "flex", gap: 8, alignItems: "center", fontSize: "var(--text-sm)" }}>
                <input
                  type="checkbox"
                  checked={crossCheck}
                  onChange={(e) => setCrossCheck(e.target.checked)}
                />
                cross-check (evaluate twice, verify determinism)
              </label>
              <button className="btn" disabled={fetching} onClick={() => void fetchCandles()}>
                {fetching ? <span className="spinner" aria-hidden="true" /> : null}
                {candles ? "Refetch candles" : "Fetch candles"}
              </button>
              <button
                className="btn btn-primary"
                disabled={running || !kind}
                onClick={() => void run()}
              >
                {running ? <span className="spinner" aria-hidden="true" /> : null}
                Run research
              </button>
              <button className="btn btn-ghost btn-sm" onClick={() => setShowSpec((v) => !v)}>
                {showSpec ? "Hide" : "Show"} instrument contract
              </button>
            </div>

            {selected ? (
              <p className="faint" style={{ marginTop: "var(--space-2)" }}>
                {selected.description} · regime fit:{" "}
                {Object.entries(selected.regime_fit)
                  .map(([regime, note]) => `${regime} (${note})`)
                  .join(" · ")}{" "}
                · requires ≥{String(selected.data_requirements.min_closed_candles ?? "?")} closed
                candles
                {Array.isArray(selected.data_requirements.indicators)
                  ? ` · indicators: ${selected.data_requirements.indicators.join(", ")}`
                  : ""}
              </p>
            ) : null}

            {candles ? (
              <p className="faint" style={{ marginTop: "var(--space-2)" }}>
                Loaded {candles.candles.length} real candles ({candles.candles.filter((c) => !c.complete).length}{" "}
                forming) from provider {candles.provider} — the mission receives
                the completed ones; liveness is not attested by the platform.
              </p>
            ) : null}

            {/* Caller-supplied instrument contract — explicit, never hidden */}
            {showSpec ? (
              <details open className="spec-editor" style={{ marginTop: "var(--space-3)" }}>
                <summary className="faint">
                  Caller-supplied instrument contract (the platform validates it)
                </summary>
                <div className="grid-2" style={{ gap: "var(--space-3)", marginTop: "var(--space-3)" }}>
                  {(
                    [
                      ["symbol", "Symbol"],
                      ["asset_class", "Asset class"],
                      ["base", "Base ccy"],
                      ["quote", "Quote ccy"],
                      ["contract_size", "Contract size"],
                      ["tick_size", "Tick size"],
                      ["pip_size", "Pip size"],
                      ["lot_step", "Lot step"],
                      ["min_volume", "Min volume"],
                      ["max_volume", "Max volume"],
                    ] as const
                  ).map(([key, label]) => (
                    <div key={key}>
                      <label className="label" htmlFor={`spec-${key}`}>{label}</label>
                      <input
                        id={`spec-${key}`}
                        className="input mono"
                        value={(spec[key] as string) ?? ""}
                        onChange={(e) =>
                          setSpec((s) => ({ ...s, [key]: e.target.value || null }))
                        }
                      />
                    </div>
                  ))}
                  <div>
                    <label className="label" htmlFor="spec-price_precision">Price precision</label>
                    <input
                      id="spec-price_precision"
                      className="input mono tnum"
                      type="number"
                      min={0}
                      max={12}
                      value={spec.price_precision}
                      onChange={(e) =>
                        setSpec((s) => ({ ...s, price_precision: Number(e.target.value) }))
                      }
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="spec-volume_precision">Volume precision</label>
                    <input
                      id="spec-volume_precision"
                      className="input mono tnum"
                      type="number"
                      min={0}
                      max={8}
                      value={spec.volume_precision}
                      onChange={(e) =>
                        setSpec((s) => ({ ...s, volume_precision: Number(e.target.value) }))
                      }
                    />
                  </div>
                  <div>
                    <label className="label" htmlFor="spec-account_currency">Account currency</label>
                    <input
                      id="spec-account_currency"
                      className="input mono"
                      value={spec.account_currency}
                      onChange={(e) =>
                        setSpec((s) => ({ ...s, account_currency: e.target.value.toUpperCase() }))
                      }
                    />
                  </div>
                </div>
              </details>
            ) : null}

            {runError ? (
              <div style={{ marginTop: "var(--space-3)" }}>
                <ErrorBanner error={runError} onRetry={() => void run()} />
              </div>
            ) : null}
          </>
        )}
      </section>

      {/* Result */}
      {mission ? (
        <section style={{ marginBottom: "var(--space-5)" }} aria-label="Research result">
          <ResearchResultCard mission={mission} />
        </section>
      ) : (
        <EmptyState
          title="No research run yet"
          hint="Fetch candles and run a mission — the result appears here with full evidence."
        />
      )}

      {/* Chart with the strategy's own levels */}
      {candles && candles.candles.length > 0 ? (
        <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Research chart">
          <h3>
            {symbol} · {timeframe}
            {levels ? (
              <span className="faint" style={{ fontWeight: 400, marginLeft: 10 }}>
                with levels from the strategy result
              </span>
            ) : null}
          </h3>
          <div style={{ marginTop: "var(--space-4)" }}>
            <CandleChart
              candles={candles.candles}
              forming={candles.freshness.latest_complete === false}
              levels={levels}
              instrument={symbol}
              timeframe={timeframe}
              ariaLabel={`${symbol} ${timeframe} chart with strategy levels`}
            />
          </div>
        </section>
      ) : null}

      <div className="grid-2">
        <RiskCalculator onComputeError={capture} />
        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
          <ChartIntakePanel />
          <section className="panel panel-pad" aria-label="Document workspace">
            <h3>Documents</h3>
            <UnavailableBanner title="Document reading is not available">
              <p style={{ margin: "6px 0 0" }}>
                The platform has no document-processing contracts — no
                upload, extraction or OCR endpoints for PDF, TXT, Markdown,
                DOCX, CSV or XLSX. Files are never uploaded or routed to any
                external model. Prerequisite: real backend contracts with
                anchored extraction (PDF page, heading, sheet/row/column) and
                explicit disclosure of any external routing.
              </p>
            </UnavailableBanner>
          </section>
        </div>
      </div>
    </div>
  );
}
