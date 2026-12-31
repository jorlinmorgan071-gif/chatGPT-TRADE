/**
 * Risk calculator — position sizing computed by the platform's deterministic
 * math.evaluate service; the exact expression is shown, evaluated server-side.
 */
import { useState } from "react";
import { ApiError } from "@/api/client";
import { tools } from "@/api/endpoints";
import { ErrorBanner } from "./ErrorBanner";

export function RiskCalculator({ onComputeError }: { onComputeError: (err: unknown) => void }) {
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
