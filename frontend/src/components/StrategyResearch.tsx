/**
 * StrategyResearchPanel — Zhimski's canonical strategy research workflows
 * (research.strategies + research.strategy, e9d5d86), probed per mount:
 * they are registered only on builds that ship his intelligence layer.
 *
 * Both tools analyse CALLER-SUPPLIED closed candles against the full
 * instrument contract — never a live quote dressed up as a backtest.
 *
 * Honesty rules mirrored from the tools:
 * - a strategy is RANKED only with sufficient out-of-sample trades
 *   (insufficient samples are reported, never ranked);
 * - the ranking is descriptive, not a recommendation — no profit claim,
 *   no live-execution implication, ever;
 * - WAIT is a first-class verdict when no candidate has evidence;
 * - cost stress is descriptive, never an optimiser.
 */
import { useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import {
  research,
  type ResearchStrategiesResponse,
  type ResearchStrategyResponse,
} from "@/api/research";
import type { CandlesResult } from "@/api/types";
import type { InstrumentSpecInput } from "@/api/endpoints";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Loading } from "@/components/ui";

/** The tools require 70..600 candles on the input list. */
const MIN_CANDLES = 70;
const MAX_CANDLES = 600;

function toToolCandles(candles: CandlesResult) {
  return candles.candles
    .filter((c) => c.complete)
    .slice(-MAX_CANDLES)
    .map((c) => ({
      opened_at: c.opened_at,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
      volume: c.volume,
      complete: c.complete,
    }));
}

export function StrategyResearchPanel({
  symbol,
  timeframe,
  candles,
  spec,
  equity,
  riskPct,
  onNeedCandles,
}: {
  symbol: string;
  timeframe: string;
  candles: CandlesResult | null;
  spec: InstrumentSpecInput;
  equity: string;
  riskPct: string;
  onNeedCandles: () => Promise<unknown>;
}) {
  const [strategiesAvailable, setStrategiesAvailable] = useState<boolean | null>(null);
  const [workflowAvailable, setWorkflowAvailable] = useState<boolean | null>(null);
  const [folds, setFolds] = useState(3);
  const [compare, setCompare] = useState<ResearchStrategiesResponse | null>(null);
  const [workflow, setWorkflow] = useState<ResearchStrategyResponse | null>(null);
  const [running, setRunning] = useState<"compare" | "workflow" | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  useEffect(() => {
    let cancelled = false;
    research
      .toolAvailable("research.strategies")
      .then((v) => !cancelled && setStrategiesAvailable(v))
      .catch(() => !cancelled && setStrategiesAvailable(false));
    research
      .toolAvailable("research.strategy")
      .then((v) => !cancelled && setWorkflowAvailable(v))
      .catch(() => !cancelled && setWorkflowAvailable(false));
    return () => {
      cancelled = true;
    };
  }, []);

  const closedCount = candles?.candles.filter((c) => c.complete).length ?? 0;
  const enoughCandles = closedCount >= MIN_CANDLES;

  async function ensureCandles() {
    if (!enoughCandles) await onNeedCandles();
    return closedCount >= MIN_CANDLES;
  }

  async function runCompare() {
    if (!(await ensureCandles())) return;
    setRunning("compare");
    setError(null);
    try {
      const result = await research.strategies({
        candles: toToolCandles(candles as CandlesResult),
        instrument: spec as unknown as Record<string, unknown>,
        folds,
        initial_equity: equity,
        risk_pct: (Number(riskPct) / 100).toFixed(4),
      });
      setCompare(result);
      setWorkflow(null);
    } catch (err) {
      if (err instanceof ApiError) setError(err);
      else setError(new ApiError({ status: 0, code: "unknown", message: String(err) }));
    } finally {
      setRunning(null);
    }
  }

  async function runWorkflow() {
    if (!(await ensureCandles())) return;
    setRunning("workflow");
    setError(null);
    try {
      const result = await research.strategy({
        candles: toToolCandles(candles as CandlesResult),
        instrument: spec as unknown as Record<string, unknown>,
        initial_equity: equity,
        risk_pct: (Number(riskPct) / 100).toFixed(4),
      });
      setWorkflow(result);
      setCompare(null);
    } catch (err) {
      if (err instanceof ApiError) setError(err);
      else setError(new ApiError({ status: 0, code: "unknown", message: String(err) }));
    } finally {
      setRunning(null);
    }
  }

  const anyAvailable = strategiesAvailable || workflowAvailable;

  return (
    <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Strategy research workflows">
      <h3>Strategy research workflows</h3>
      {strategiesAvailable === null || workflowAvailable === null ? (
        <Loading>Probing the platform's research tools…</Loading>
      ) : !anyAvailable ? (
        <p className="faint" style={{ marginTop: "var(--space-3)" }}>
          The platform's <code>research.strategies</code> /{" "}
          <code>research.strategy</code> workflows are not registered on this
          build. Named blocker: Zhimski's intelligence layer (branch{" "}
          <code>agent/zhimski-intelligence</code>) is not integrated into this
          branch yet. The catalog runner above remains available.
        </p>
      ) : (
        <>
          <p className="faint" style={{ marginTop: "var(--space-3)" }}>
            Compare the catalog on one candle series (out-of-sample
            walk-forward folds with regime labels, cost stress, sample-size
            gating) or run the deterministic research workflow (data quality →
            regime → candidates → evidence → verdict). Analysis only — a
            ranking is descriptive, never a recommendation or a profit claim.
          </p>
          <div className="market-controls" style={{ marginTop: "var(--space-3)" }}>
            <div className="field">
              <label className="label" htmlFor="sr-folds">Walk-forward folds</label>
              <select
                id="sr-folds"
                className="select"
                value={folds}
                onChange={(e) => setFolds(Number(e.target.value))}
                disabled={!strategiesAvailable}
              >
                {[2, 3, 4, 5].map((f) => (
                  <option key={f} value={f}>{f}</option>
                ))}
              </select>
            </div>
            <button
              className="btn"
              disabled={!strategiesAvailable || running !== null}
              onClick={() => void runCompare()}
            >
              {running === "compare" ? <span className="spinner" aria-hidden="true" /> : null}
              Compare catalog strategies
            </button>
            <button
              className="btn"
              disabled={!workflowAvailable || running !== null}
              onClick={() => void runWorkflow()}
            >
              {running === "workflow" ? <span className="spinner" aria-hidden="true" /> : null}
              Run research workflow
            </button>
            {!strategiesAvailable ? (
              <span className="chip chip-faint" title="research.strategies is not registered on this build.">
                compare unavailable
              </span>
            ) : null}
            {!workflowAvailable ? (
              <span className="chip chip-faint" title="research.strategy is not registered on this build.">
                workflow unavailable
              </span>
            ) : null}
          </div>
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            {candles
              ? `${closedCount} closed ${symbol} ${timeframe} candles loaded${enoughCandles ? "" : ` — the tools require at least ${MIN_CANDLES}`}.`
              : `No candles loaded yet — the tools require at least ${MIN_CANDLES} closed candles (fetch data above first).`}
          </p>
          {error ? (
            <div style={{ marginTop: "var(--space-3)" }}>
              <ErrorBanner error={error} />
            </div>
          ) : null}
          {compare ? <StrategiesCompareView result={compare} /> : null}
          {workflow ? <StrategyWorkflowView result={workflow} /> : null}
        </>
      )}
    </section>
  );
}

function fmt(n: number | null | undefined, digits = 2): string {
  return n == null ? "—" : n.toFixed(digits);
}

/** Compare report: tested results per kind, ranking separate + labelled. */
function StrategiesCompareView({ result }: { result: ResearchStrategiesResponse }) {
  return (
    <div style={{ marginTop: "var(--space-4)", display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
      <div>
        <div className="section-title">
          Strategy comparison · {result.instrument}
          <span className="chip chip-faint" style={{ marginLeft: 8 }}>
            regime: {result.series_regime ?? "unknown"}
          </span>
        </div>
        <p className="faint">{result.method}</p>
      </div>

      {result.reports.map((r) => (
        <article key={r.kind} className="panel" style={{ padding: "var(--space-4)" }}>
          <div className="memory-card-head">
            <div>
              <div className="memory-title">
                <span className="mono">{r.kind}</span> v{r.catalog_version}{" "}
                {r.sample.sufficient_for_ranking ? (
                  <span className="chip chip-ok" style={{ marginLeft: 0 }}>sufficient sample</span>
                ) : (
                  <span className="chip chip-warn">insufficient sample</span>
                )}
              </div>
              <div className="faint">
                {r.sample.candles} candles · {r.sample.full_sample_trades} full-sample trades ·{" "}
                {r.sample.oos_trades} out-of-sample trades over {r.sample.oos_folds} folds
              </div>
            </div>
          </div>
          <div className="grid-2" style={{ gap: "var(--space-3)", marginTop: "var(--space-3)" }}>
            <div>
              <div className="label">Full-sample (tested)</div>
              <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                <li>net P&amp;L: {fmt(r.full_sample.net_pnl_total)}</li>
                <li>trades: {fmt(r.full_sample.metrics.trade_count, 0)}</li>
                <li>win rate: {fmt(r.full_sample.metrics.win_rate != null ? r.full_sample.metrics.win_rate * 100 : null)}%</li>
                <li>expectancy: {fmt(r.full_sample.metrics.expectancy)}</li>
                <li>profit factor: {fmt(r.full_sample.metrics.profit_factor)}</li>
                <li>max drawdown: {fmt(r.full_sample.metrics.max_drawdown_pct)}%</li>
              </ul>
            </div>
            <div>
              <div className="label">Out-of-sample folds (regime-labelled)</div>
              <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                {r.oos_folds_report.map((f) => (
                  <li key={f.fold}>
                    fold {f.fold} ({f.regime ?? "regime unknown"}): {f.trade_count} trades ·{" "}
                    net {fmt(f.net_pnl_sum)}
                  </li>
                ))}
                {r.failing_folds.length > 0 ? (
                  <li>failing folds (net &lt; 0): {r.failing_folds.join(", ")}</li>
                ) : null}
              </ul>
            </div>
          </div>
          <div style={{ marginTop: "var(--space-3)" }}>
            <div className="label">Cost stress (descriptive, never an optimiser)</div>
            <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {r.cost_stress.runs.map((run, i) => (
                <li key={i}>
                  spread {String(run.costs.spread ?? "?")}: net {fmt(run.net_pnl_total)} over{" "}
                  {run.trade_count} trades
                </li>
              ))}
              {(() => {
                const sens = r.cost_stress.sensitivity;
                if (!sens) return null;
                if (sens.unavailable === true) {
                  // Zero trades: sensitivity is UNDEFINED (Zhimski 25af18b)
                  // — the note says so; never a misleading 0.0 delta.
                  return <li>{sens.note}</li>;
                }
                return (
                  <li>
                    cheapest → costliest: {fmt(sens.delta)} net P&amp;L
                  </li>
                );
              })()}
            </ul>
          </div>
          <p className="faint" style={{ marginTop: "var(--space-3)" }}>verdict: {r.verdict}</p>
        </article>
      ))}

      {result.oos_ranking.length > 0 ? (
        <div>
          <div className="section-title">Out-of-sample ranking (sufficient samples only)</div>
          <ol className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.4rem" }}>
            {result.oos_ranking.map((r) => (
              <li key={r.kind}>
                <span className="mono">{r.kind}</span> — OOS net {fmt(r.oos_net_pnl_sum)} over{" "}
                {r.oos_trades} trades
              </li>
            ))}
          </ol>
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>{result.ranking_note}</p>
        </div>
      ) : (
        <p className="faint">{result.ranking_note}</p>
      )}

      <details className="prov-block">
        <summary className="faint">Limitations &amp; guarantees (verbatim from the tool)</summary>
        <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
          {result.limitations.map((l) => (
            <li key={l}>{l}</li>
          ))}
          {result.guarantees.map((g) => (
            <li key={g}>guarantee: {g}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}

/** The strategy-research-v1 workflow: 5 steps + verdict (WAIT is honest). */
function StrategyWorkflowView({ result }: { result: ResearchStrategyResponse }) {
  return (
    <div style={{ marginTop: "var(--space-4)", display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
      <div>
        <div className="section-title">
          Research workflow · {result.workflow}
          <span className="chip chip-faint" style={{ marginLeft: 8 }}>
            trend: {result.regime.trend_state} · volatility: {result.regime.volatility_regime ?? "—"}
          </span>
        </div>
        <p className="faint">
          Data quality first: {result.data_quality.closed_candles} closed of{" "}
          {result.data_quality.candles} candles · volume{" "}
          {result.data_quality.volume_valid ? "valid" : `INVALID (${result.data_quality.volume_missing} missing)`} ·
          spacing {result.data_quality.regular_spacing ? "regular" : "irregular"}
          {result.data_quality.issues.length > 0
            ? ` · ${result.data_quality.issues.length} issue(s): ${result.data_quality.issues.map((i) => i.code).join(", ")}`
            : ""}
        </p>
      </div>

      <div className="banner banner-info" role="note">
        <div className="banner-body">
          <strong>Verdict: {result.verdict.action}</strong>
          <div>{result.verdict.reason}</div>
          <div className="faint" style={{ marginTop: 4 }}>{result.verdict.note}</div>
        </div>
      </div>

      <div>
        <div className="section-title">Candidates &amp; tested evidence</div>
        {result.evidence.length === 0 ? (
          <p className="faint">No candidates for this regime — the catalog's own regime_fit decides.</p>
        ) : (
          <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
            {result.evidence.map((e) => (
              <li key={e.kind}>
                <span className="mono">{e.kind}</span> v{e.catalog_version} — {e.trades} trades
                (sufficient: {e.sufficient_trades ? "yes" : "no"}) · expectancy {fmt(e.expectancy)} ·
                profit factor {fmt(e.profit_factor)} · net {fmt(e.net_pnl_total)}{" "}
                {e.viable_setup ? (
                  <span className="chip chip-ok">viable setup (tested)</span>
                ) : (
                  <span className="chip chip-faint">not a setup</span>
                )}
              </li>
            ))}
          </ul>
        )}
        {result.candidates.length > 0 ? (
          <p className="faint" style={{ marginTop: "var(--space-2)" }}>
            Candidates from the catalog's regime fit: {result.candidates.join(", ")} — viability
            above is TESTED evidence (quick backtest), not an assumption.
          </p>
        ) : null}
      </div>

      <details className="prov-block">
        <summary className="faint">Workflow steps (provenance)</summary>
        <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
          {result.steps.map((s) => (
            <li key={s.step}>
              {s.step} — <span className="mono">{s.tool}</span> ({s.trace_id})
            </li>
          ))}
        </ul>
      </details>

      <details className="prov-block">
        <summary className="faint">Guarantees (verbatim from the tool)</summary>
        <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
          {result.guarantees.map((g) => (
            <li key={g}>{g}</li>
          ))}
        </ul>
      </details>
    </div>
  );
}
