/**
 * Paper — explicitly simulated practice infrastructure.
 *
 * Everything in this view is SIMULATED / PAPER and labelled as such at all
 * times: demo account ledgers (local, deterministic), demo missions driven
 * only by explicit ticks, and server-side risk limits. No real-money
 * controls exist anywhere in this app. Order execution routes through the
 * platform's demo-broker seam — each account and mission below shows the
 * platform's own resolution verbatim (an internal PAPER venue on builds
 * configured with one; "no demo broker adapter configured" otherwise).
 *
 * Mission configuration (Mission 06): the platform's strictest contract
 * (Eurelia fb42950, MissionConfig + Zhimski's InstrumentSpec, both
 * `extra="forbid"`) requires instrument, timeframe, risk_pct and the FULL
 * instrument contract — the platform never guesses a spec. The form
 * therefore collects every field with editable presets for two standard
 * instruments; Lin's build (7a33d94) stores the same config verbatim.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { demoMissions, paper, tools } from "@/api/endpoints";
import type { DemoAccount, DemoMission, RiskLimits } from "@/api/types";
import { ErrorBanner, InfoBanner } from "@/components/ErrorBanner";
import { EmptyState, Loading, Modal, StatusChip, formatTime, relativeTime } from "@/components/ui";
import { useApiError, useSession } from "@/state/session";

function Simulated() {
  return (
    <span className="simulated-badge" title="Simulated paper infrastructure — never a connected external broker.">
      SIMULATED · PAPER
    </span>
  );
}

// ---- Mission config contract (Eurelia fb42950 / Zhimski 25eca0b) -------- //

/** Timeframes accepted by the platform's MissionConfig pattern. */
export const MISSION_TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h", "1d", "1w"] as const;

/** Asset classes in the platform's InstrumentSpec. */
export const ASSET_CLASSES = ["forex", "metal", "index", "equity", "crypto", "energy", "futures"] as const;

/** Editable draft of the instrument contract (all fields user-visible). */
export interface SpecDraft {
  asset_class: string;
  base: string;
  quote: string;
  contract_size: string;
  tick_size: string;
  pip_size: string;
  lot_step: string;
  min_volume: string;
  max_volume: string;
  price_precision: string;
  volume_precision: string;
  account_currency: string;
  quote_to_account_rate: string;
}

/**
 * Presets pre-fill the form with the REAL, standard contract specifications
 * of two common paper instruments. Every value stays visible and editable —
 * the platform requires the caller to supply the full contract and never
 * guesses one, and neither does this UI.
 */
export const SPEC_PRESETS: Record<"BTCUSDT" | "EURUSD", SpecDraft> = {
  // Binance spot BTC/USDT contract: 1 BTC per unit, 0.01 price tick.
  BTCUSDT: {
    asset_class: "crypto",
    base: "BTC",
    quote: "USDT",
    contract_size: "1",
    tick_size: "0.01",
    pip_size: "0.01",
    lot_step: "0.00001",
    min_volume: "0.00001",
    max_volume: "1000",
    price_precision: "2",
    volume_precision: "5",
    account_currency: "USDT",
    quote_to_account_rate: "",
  },
  // Standard interbank EUR/USD lot: 100 000 EUR, 0.00001 tick, 0.0001 pip.
  EURUSD: {
    asset_class: "forex",
    base: "EUR",
    quote: "USD",
    contract_size: "100000",
    tick_size: "0.00001",
    pip_size: "0.0001",
    lot_step: "0.01",
    min_volume: "0.01",
    max_volume: "100",
    price_precision: "5",
    volume_precision: "2",
    account_currency: "USD",
    quote_to_account_rate: "",
  },
};

/** Exact decimal string → {value, scale} (BigInt — no float error). */
function parseDecimal(s: string): { v: bigint; scale: number } | null {
  const t = s.trim();
  if (!/^\d+(\.\d+)?$/.test(t)) return null;
  const [i, f = ""] = t.split(".");
  return { v: BigInt(i + f), scale: f.length };
}

function cmpDecimal(
  a: { v: bigint; scale: number },
  b: { v: bigint; scale: number },
): number {
  const scale = Math.max(a.scale, b.scale);
  const av = a.v * 10n ** BigInt(scale - a.scale);
  const bv = b.v * 10n ** BigInt(scale - b.scale);
  return av < bv ? -1 : av > bv ? 1 : 0;
}

/** True when `pip` is an integer multiple of `tick` (the platform's rule). */
function isMultipleOf(
  pip: { v: bigint; scale: number },
  tick: { v: bigint; scale: number },
): boolean {
  const scale = Math.max(pip.scale, tick.scale);
  const p = pip.v * 10n ** BigInt(scale - pip.scale);
  const t = tick.v * 10n ** BigInt(scale - tick.scale);
  return p >= t && p % t === 0n;
}

/**
 * Pre-submission validation mirroring the platform's demo.mission.create
 * contract: strategy_name is REQUIRED (min_length=1 on both Lin's and
 * Eurelia's input models). Returns the actionable error or null.
 */
export function validateMissionSubmission(input: {
  strategyName: string;
}): string | null {
  if (!input.strategyName.trim()) {
    return "A catalog strategy is required — the platform refuses a mission without one.";
  }
  return null;
}

export interface MissionConfigPayload {
  instrument: string;
  timeframe: string;
  risk_pct: number;
  instrument_spec: Record<string, unknown>;
}

/**
 * Build and validate the mission config against the platform's published
 * contract (client-side pre-flight with exact decimal arithmetic; the
 * server remains the authority and its precise errors are surfaced).
 */
export function buildMissionConfig(input: {
  instrument: string;
  timeframe: string;
  riskPct: string;
  spec: SpecDraft;
}): { config: MissionConfigPayload } | { error: string } {
  const instrument = input.instrument.trim().toUpperCase();
  if (!instrument) return { error: "Instrument is required." };
  if (!/^[A-Z0-9./-]{1,32}$/.test(instrument)) {
    return {
      error:
        "Instrument must be 1–32 characters from A–Z, 0–9, '.', '/', '-' (the platform's symbol pattern).",
    };
  }
  if (!(MISSION_TIMEFRAMES as readonly string[]).includes(input.timeframe)) {
    return { error: "Timeframe must be one of 1m, 5m, 15m, 30m, 1h, 4h, 1d, 1w." };
  }
  const pct = Number(input.riskPct);
  if (!Number.isFinite(pct) || pct <= 0 || pct > 100) {
    return { error: "Risk per trade must be greater than 0 and at most 100 (percent)." };
  }

  const s = input.spec;
  if (!(ASSET_CLASSES as readonly string[]).includes(s.asset_class)) {
    return { error: "Asset class must be one of the platform's seven classes." };
  }
  const upperOk = (v: string) => /^[A-Z]{1,12}$/.test(v.trim());
  if (s.asset_class === "forex" || s.asset_class === "crypto") {
    if (!upperOk(s.base) || !upperOk(s.quote)) {
      return { error: `${s.asset_class} instruments require base and quote currencies (A–Z).` };
    }
  }
  const accountCurrency = s.account_currency.trim().toUpperCase();
  if (!/^[A-Z]{1,12}$/.test(accountCurrency)) {
    return { error: "Account currency is required (A–Z)." };
  }

  const pos = (v: string, label: string) => {
    const d = parseDecimal(v);
    return !d || d.v <= 0n ? `${label} must be a positive decimal number.` : d;
  };
  const nonNeg = (v: string, label: string) => {
    const d = parseDecimal(v);
    if (!d) return `${label} must be a decimal number.`;
    return d.v < 0n ? `${label} cannot be negative.` : d;
  };
  const contractSize = pos(s.contract_size, "Contract size");
  const tickSize = pos(s.tick_size, "Tick size");
  const pipSize = pos(s.pip_size, "Pip size");
  const lotStep = pos(s.lot_step, "Lot step");
  const minVolume = nonNeg(s.min_volume, "Min volume");
  const maxVolume = pos(s.max_volume, "Max volume");
  const bad = [contractSize, tickSize, pipSize, lotStep, minVolume, maxVolume].find(
    (r) => typeof r === "string",
  );
  if (typeof bad === "string") return { error: bad };

  // Coherence rules mirrored from the platform's InstrumentSpec validator.
  if (!isMultipleOf(pipSize as { v: bigint; scale: number }, tickSize as { v: bigint; scale: number })) {
    return { error: "Pip size must be an integer multiple of the tick size." };
  }
  if (cmpDecimal(maxVolume as { v: bigint; scale: number }, minVolume as { v: bigint; scale: number }) < 0) {
    return { error: "Max volume must be greater than or equal to min volume." };
  }
  if (cmpDecimal(lotStep as { v: bigint; scale: number }, maxVolume as { v: bigint; scale: number }) > 0) {
    return { error: "Lot step exceeds max volume (the volume grid would be unreachable)." };
  }

  const pp = Number(s.price_precision.trim());
  if (!Number.isInteger(pp) || pp < 0 || pp > 12) {
    return { error: "Price precision must be an integer from 0 to 12." };
  }
  const vp = Number(s.volume_precision.trim());
  if (!Number.isInteger(vp) || vp < 0 || vp > 8) {
    return { error: "Volume precision must be an integer from 0 to 8." };
  }

  const quote = s.quote.trim().toUpperCase();
  const rateRaw = s.quote_to_account_rate.trim();
  let rate: string | null = null;
  if (quote && quote !== accountCurrency) {
    if (!rateRaw) {
      return {
        error: `Quote → account rate is required when the quote currency (${quote}) differs from the account currency (${accountCurrency}).`,
      };
    }
    const r = parseDecimal(rateRaw);
    if (!r || r.v <= 0n) return { error: "Quote → account rate must be a positive decimal number." };
    rate = rateRaw;
  } else if (rateRaw) {
    const r = parseDecimal(rateRaw);
    if (!r || r.v <= 0n) return { error: "Quote → account rate must be a positive decimal number." };
    rate = rateRaw;
  }

  const instrument_spec: Record<string, unknown> = {
    symbol: instrument,
    asset_class: s.asset_class,
    // Decimal fields are sent exactly as typed (string form — the platform
    // parses Decimal; no binary-float rounding is introduced here).
    contract_size: s.contract_size.trim(),
    tick_size: s.tick_size.trim(),
    pip_size: s.pip_size.trim(),
    lot_step: s.lot_step.trim(),
    min_volume: s.min_volume.trim(),
    max_volume: s.max_volume.trim(),
    price_precision: pp,
    volume_precision: vp,
    account_currency: accountCurrency,
  };
  if (s.base.trim()) instrument_spec.base = s.base.trim().toUpperCase();
  if (quote) instrument_spec.quote = quote;
  if (rate) instrument_spec.quote_to_account_rate = rate;

  return { config: { instrument, timeframe: input.timeframe, risk_pct: pct / 100, instrument_spec } };
}

export function PaperView() {
  const { stage } = useSession();
  const { error, capture, clear } = useApiError();
  const [accounts, setAccounts] = useState<DemoAccount[] | null>(null);
  const [missions, setMissions] = useState<DemoMission[] | null>(null);
  const [limits, setLimits] = useState<RiskLimits | null>(null);
  const [creating, setCreating] = useState(false);
  const [newBalance, setNewBalance] = useState("10000");
  const [newCurrency, setNewCurrency] = useState("USD");
  const [newLabel, setNewLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [creatingMission, setCreatingMission] = useState(false);
  const [mName, setMName] = useState("");
  const [mAccount, setMAccount] = useState("");
  const [mStrategy, setMStrategy] = useState("trend_following");
  const [mInstrument, setMInstrument] = useState("BTCUSDT");
  const [mTimeframe, setMTimeframe] = useState<string>("1h");
  const [mRiskPct, setMRiskPct] = useState("1");
  const [mPreset, setMPreset] = useState<string>("BTCUSDT");
  const [mSpec, setMSpec] = useState<SpecDraft>(SPEC_PRESETS.BTCUSDT);
  const [formError, setFormError] = useState<string | null>(null);
  const [localError, setLocalError] = useState<ApiError | null>(null);
  /** The honest outcome of the last explicit tick (action / skipped_reason
   *  / order id) — from the tool's real output, never summarised away. */
  const [lastTick, setLastTick] = useState<Record<string, unknown> | null>(null);
  /** Emergency-stop control state (the real risk.emergency_stop tool). */
  const [estopOpen, setEstopOpen] = useState(false);
  const [estopReason, setEstopReason] = useState("");
  const [estopBusy, setEstopBusy] = useState(false);
  /** Eurelia's demo.mission.start (running + worker-scheduled ticks) —
   *  probed; Lin's build has resume + manual ticks instead. */
  const [startAvailable, setStartAvailable] = useState<boolean | null>(null);

  const active = stage === "active";

  const load = useCallback(async () => {
    try {
      const [acc, mis, lim] = await Promise.all([
        paper.listAccounts(),
        demoMissions.list(),
        paper.getRiskLimits(),
      ]);
      setAccounts(acc.output.accounts);
      setMissions(mis.output.missions);
      setLimits(lim.output);
      clear();
    } catch (err) {
      capture(err);
    }
  }, [capture, clear]);

  useEffect(() => {
    if (active) void load();
  }, [active, load]);

  useEffect(() => {
    if (!active) return;
    let cancelled = false;
    tools
      .list()
      .then((list) => {
        if (cancelled) return;
        setStartAvailable(list.some((t) => t.name === "demo.mission.start" && t.status === "operational"));
      })
      .catch(() => {
        if (!cancelled) setStartAvailable(false);
      });
    return () => {
      cancelled = true;
    };
  }, [active]);

  async function createAccount() {
    setBusy(true);
    setLocalError(null);
    try {
      await paper.createAccount(Number(newBalance), newCurrency.trim().toUpperCase(), newLabel.trim());
      setCreating(false);
      setNewLabel("");
      await load();
    } catch (err) {
      if (err instanceof ApiError) setLocalError(err);
      else capture(err);
    } finally {
      setBusy(false);
    }
  }

  async function createMission() {
    setFormError(null);
    const invalid = validateMissionSubmission({ strategyName: mStrategy });
    if (invalid) {
      setFormError(invalid);
      return;
    }
    const strategyName = mStrategy.trim();
    const built = buildMissionConfig({
      instrument: mInstrument,
      timeframe: mTimeframe,
      riskPct: mRiskPct,
      spec: mSpec,
    });
    if ("error" in built) {
      setFormError(built.error);
      return;
    }
    setBusy(true);
    setLocalError(null);
    try {
      await demoMissions.create({
        demo_account_id: mAccount,
        name: mName.trim(),
        strategy_name: strategyName,
        config: built.config as unknown as Record<string, unknown>,
      });
      setCreatingMission(false);
      setMName("");
      await load();
    } catch (err) {
      // The platform is the authority: its precise validation error is
      // shown inside the form (the modal stays open for correction).
      if (err instanceof ApiError) setFormError(err.message);
      else if (err instanceof Error) setFormError(err.message);
      else capture(err);
    } finally {
      setBusy(false);
    }
  }

  /** Activate/clear the SERVER-enforced emergency stop (risk.emergency_stop).
   *  While active, every demo order attempt is refused by the platform's
   *  risk guardian — an honest fail-closed control, rendered as such. */
  async function toggleEmergencyStop(activate: boolean) {
    setEstopBusy(true);
    setLocalError(null);
    try {
      await paper.emergencyStop(activate, estopReason.trim() || (activate ? "activated from workstation" : ""));
      setEstopOpen(false);
      setEstopReason("");
      await load();
    } catch (err) {
      if (err instanceof ApiError) setLocalError(err);
      else capture(err);
    } finally {
      setEstopBusy(false);
    }
  }

  function applyPreset(preset: string) {
    setMPreset(preset);
    if (preset === "BTCUSDT" || preset === "EURUSD") {
      setMSpec(SPEC_PRESETS[preset]);
      setMInstrument(preset);
    }
  }

  async function transition(
    mission: DemoMission,
    action: "pause" | "resume" | "cancel" | "tick" | "start",
  ) {
    setBusy(true);
    setLocalError(null);
    setLastTick(null);
    try {
      if (action === "start") await demoMissions.start(mission.id);
      // The tick's honest outcome (action, order id, skipped_reason — a
      // risk refusal or sizing rejection is an honest RESULT, not an
      // error) is shown to the user, never summarised away.
      if (action === "tick") {
        const outcome = await demoMissions.tick(mission.id);
        setLastTick((outcome.output ?? null) as Record<string, unknown> | null);
      }
      if (action === "pause") await demoMissions.pause(mission.id, "paused from workstation");
      if (action === "resume") await demoMissions.resume(mission.id, "resumed from workstation");
      if (action === "cancel") await demoMissions.cancel(mission.id, "cancelled from workstation");
      await load();
    } catch (err) {
      if (err instanceof ApiError) setLocalError(err);
      else capture(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="content-inner">
      <div className="page-head">
        <div>
          <h1>Paper <Simulated /></h1>
          <p>
            Practice infrastructure: simulated account ledgers, explicit-tick
            missions and server-side risk limits. Nothing here touches real
            money or an external broker.
          </p>
        </div>
      </div>

      {error ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={error} onRetry={() => void load()} />
        </div>
      ) : null}
      {localError ? (
        <div style={{ marginBottom: "var(--space-4)" }}>
          <ErrorBanner error={localError} />
        </div>
      ) : null}

      <InfoBanner>
        Order execution routes through the platform's demo-broker seam — each
        account and mission below shows the platform's own resolution verbatim
        (an <strong>internal PAPER venue, SIMULATED</strong> on builds
        configured with one; “no demo broker adapter configured” otherwise).
        Missions advance only when explicitly ticked; there is no background
        scheduler. Overnight-style continuous execution would require the API
        and worker to keep running — nothing runs while they are offline.
      </InfoBanner>

      {/* Accounts */}
      <section className="panel panel-pad" style={{ marginTop: "var(--space-4)", marginBottom: "var(--space-5)" }} aria-label="Paper accounts">
        <div className="page-head" style={{ marginBottom: "var(--space-3)" }}>
          <h3 style={{ margin: 0 }}>Paper accounts <Simulated /></h3>
          <button className="btn btn-primary btn-sm" onClick={() => setCreating(true)}>
            + New paper account
          </button>
        </div>
        {accounts === null ? (
          <Loading>Loading accounts…</Loading>
        ) : accounts.length === 0 ? (
          <EmptyState title="No paper accounts" hint="Create a simulated ledger to practise with." />
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Account</th>
                  <th>Label</th>
                  <th>Balance</th>
                  <th>Status</th>
                  <th>Execution</th>
                </tr>
              </thead>
              <tbody>
                {accounts.map((a) => (
                  <tr key={a.id}>
                    <td className="mono">{a.id}</td>
                    <td>{a.label || "—"}</td>
                    <td className="tnum">
                      {a.current_balance.toLocaleString()} {a.currency}
                      <div className="faint">started {a.starting_balance.toLocaleString()}</div>
                    </td>
                    <td><StatusChip status={a.status} /></td>
                    <td className="faint" style={{ maxWidth: "30ch" }}>{a.execution}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="faint" style={{ marginTop: "var(--space-2)" }}>
              Ledger: local simulated ledger — not a broker connection.
            </p>
          </div>
        )}
      </section>

      {/* Missions */}
      <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Paper missions">
        <div className="page-head" style={{ marginBottom: "var(--space-3)" }}>
          <h3 style={{ margin: 0 }}>Paper missions <Simulated /></h3>
          <button
            className="btn btn-primary btn-sm"
            disabled={!accounts || accounts.length === 0}
            onClick={() => {
              setMAccount(accounts?.[0]?.id ?? "");
              setCreatingMission(true);
            }}
          >
            + New mission
          </button>
        </div>
        {missions === null ? (
          <Loading>Loading missions…</Loading>
        ) : missions.length === 0 ? (
          <EmptyState
            title="No paper missions"
            hint={accounts?.length ? "Create one — it starts paused, never auto-running." : "Create a paper account first."}
          />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
            {missions.map((m) => (
              <article key={m.id} className="panel" style={{ padding: "var(--space-4)" }}>
                <div className="memory-card-head">
                  <div>
                    <div className="memory-title">
                      {m.name} <StatusChip status={m.state} />
                    </div>
                    <div className="faint">
                      strategy <span className="mono">{m.strategy.name}</span>
                      {m.strategy.version ? ` v${m.strategy.version}` : ""} ·{" "}
                      {m.strategy.engine_available ? (
                        <span className="chip chip-ok" style={{ marginLeft: 0 }}>engine available</span>
                      ) : (
                        <span className="chip chip-warn">engine not registered</span>
                      )}
                      {" "}· created {formatTime(m.created_at)}
                      {m.last_tick_at ? ` · last tick ${relativeTime(m.last_tick_at)}` : " · never ticked"}
                    </div>
                  </div>
                  <div className="mission-controls">
                    <button className="btn btn-sm" disabled={busy || m.state !== "running"} onClick={() => void transition(m, "pause")}>
                      Pause
                    </button>
                    <button className="btn btn-sm" disabled={busy || m.state !== "paused"} onClick={() => void transition(m, "resume")}>
                      Resume
                    </button>
                    {startAvailable ? (
                      <button
                        className="btn btn-sm"
                        disabled={busy || m.state !== "paused"}
                        title="Transition to running AND schedule the first worker tick — the mission then advances via the mission worker's scheduled jobs (resume = manual ticks only)."
                        onClick={() => void transition(m, "start")}
                      >
                        Start (worker)
                      </button>
                    ) : null}
                    <button className="btn btn-sm" disabled={busy || m.state === "completed"} onClick={() => void transition(m, "tick")}>
                      Tick once
                    </button>
                    <button className="btn btn-sm btn-danger" disabled={busy || m.state === "completed"} onClick={() => void transition(m, "cancel")}>
                      Cancel
                    </button>
                  </div>
                </div>
                {m.state_reason ? (
                  <p className="faint" style={{ margin: "var(--space-2) 0 0" }}>reason: {m.state_reason}</p>
                ) : null}
                <div className="mission-gate">
                  execution gate — broker: {m.execution_gate.broker}
                  <br />
                  scheduler: {m.execution_gate.scheduler}
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

  {/* Last tick outcome: the honest result of the last explicit tick. */}
  {lastTick ? (
    <section className="panel panel-pad" style={{ marginBottom: "var(--space-5)" }} aria-label="Last tick outcome" role="status">
      <h3>Last tick outcome</h3>
      <p className="faint" style={{ marginTop: "var(--space-2)" }}>
        The honest result of the tick you ran — straight from the platform.
        A skipped order (risk refusal, sizing rejection, missing levels or
        an unavailable venue) is an honest tick RESULT, not an error: the
        mission keeps its cadence.
      </p>
      <div style={{ overflowX: "auto", marginTop: "var(--space-3)" }}>
        <table className="table">
          <tbody>
            {Object.entries(lastTick)
              .filter(([, v]) => v !== null && v !== undefined)
              .map(([k, v]) => (
                <tr key={k}>
                  <td className="mono">{k}</td>
                  <td className="mono">{typeof v === "object" ? JSON.stringify(v) : String(v)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </section>
  ) : null}

      {/* Risk limits */}
      <section className="panel panel-pad" aria-label="Risk limits">
        <h3>Risk limits (server-enforced)</h3>
        {limits === null ? (
          <Loading>Loading limits…</Loading>
        ) : (
          <>
          <div style={{ overflowX: "auto", marginTop: "var(--space-4)" }}>
            <table className="table">
              <tbody>
                {Object.entries(limits).map(([k, v]) => (
                  <tr key={k}>
                    <td className="mono">{k}</td>
                    <td className="tnum" style={{ whiteSpace: "pre-wrap" }}>
                      {v == null
                        ? "—"
                        : typeof v === "object"
                          ? JSON.stringify(v, null, 1)
                          : String(v)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="faint" style={{ marginTop: "var(--space-3)" }}>
              Limits are enforced by the platform on every paper order.
              Nested values are shown as the platform returns them.
            </p>
          </div>
          {(() => {
            const estop = limits.emergency_stop as
              | { active?: boolean; activated_at?: string | null; reason?: string | null }
              | undefined;
            const active = estop?.active === true;
            return (
              <div
                className="panel"
                style={{
                  marginTop: "var(--space-4)",
                  padding: "var(--space-4)",
                  borderColor: active ? "var(--danger)" : undefined,
                }}
                aria-label="Emergency stop"
              >
                <div className="memory-card-head">
                  <div>
                    <div className="memory-title">
                      Emergency stop{" "}
                      {active ? (
                        <span className="chip chip-danger" style={{ marginLeft: 0 }}>
                          ACTIVE — all demo order submission refused
                        </span>
                      ) : (
                        <span className="chip chip-ok" style={{ marginLeft: 0 }}>inactive</span>
                      )}
                    </div>
                    <div className="faint">
                      {active
                        ? `activated ${estop?.activated_at ? formatTime(estop.activated_at) : ""}${
                            estop?.reason ? ` — “${estop.reason}”` : ""
                          } — every order attempt (including mission ticks) is refused by the platform's risk guardian`
                        : "Server-enforced fail-closed control (risk.emergency_stop): while active, every demo order attempt is refused by the risk guardian; missions keep their cadence and report the refusal honestly."}
                    </div>
                  </div>
                  {active ? (
                    <button
                      className="btn btn-sm"
                      disabled={estopBusy}
                      onClick={() => void toggleEmergencyStop(false)}
                    >
                      {estopBusy ? <span className="spinner" aria-hidden="true" /> : null}
                      Clear emergency stop
                    </button>
                  ) : (
                    <button
                      className="btn btn-sm btn-danger"
                      onClick={() => setEstopOpen(true)}
                    >
                      Activate emergency stop…
                    </button>
                  )}
                </div>
              </div>
            );
          })()}
          </>
        )}
      </section>

      {creating ? (
        <Modal
          title="New paper account (simulated)"
          onClose={() => setCreating(false)}
          footer={
            <>
              <button className="btn" onClick={() => setCreating(false)}>Cancel</button>
              <button
                className="btn btn-primary"
                disabled={busy || !Number(newBalance)}
                onClick={() => void createAccount()}
              >
                {busy ? <span className="spinner" aria-hidden="true" /> : null}
                Create
              </button>
            </>
          }
        >
          <p className="faint">
            This creates a <strong>local simulated ledger</strong> on the
            server. It is not a broker account and holds no real funds.
          </p>
          <div className="field">
            <label className="label" htmlFor="paper-balance">Starting balance</label>
            <input
              id="paper-balance"
              className="input mono tnum"
              inputMode="decimal"
              value={newBalance}
              onChange={(e) => setNewBalance(e.target.value)}
            />
          </div>
          <div className="field">
            <label className="label" htmlFor="paper-currency">Currency</label>
            <input
              id="paper-currency"
              className="input mono"
              value={newCurrency}
              maxLength={8}
              onChange={(e) => setNewCurrency(e.target.value.toUpperCase())}
            />
          </div>
          <div className="field">
            <label className="label" htmlFor="paper-label">Label</label>
            <input
              id="paper-label"
              className="input"
              value={newLabel}
              maxLength={128}
              onChange={(e) => setNewLabel(e.target.value)}
              placeholder="e.g. trend practice"
            />
          </div>
        </Modal>
      ) : null}

      {estopOpen ? (
        <Modal
          title="Activate emergency stop (server-enforced)"
          onClose={() => setEstopOpen(false)}
          footer={
            <>
              <button className="btn" onClick={() => setEstopOpen(false)}>Cancel</button>
              <button
                className="btn btn-danger"
                disabled={estopBusy || !estopReason.trim()}
                onClick={() => void toggleEmergencyStop(true)}
              >
                {estopBusy ? <span className="spinner" aria-hidden="true" /> : null}
                Activate — refuse all demo orders
              </button>
            </>
          }
        >
          <p className="faint">
            While active, the platform's risk guardian refuses <strong>every</strong>{" "}
            demo order attempt for your account — including BUY/SELL decisions in
            paper missions (each tick then reports an honest skipped_reason and the
            mission keeps its cadence). This is a safety control, not a delete.
          </p>
          <div className="field">
            <label className="label" htmlFor="estop-reason">Reason (required)</label>
            <input
              id="estop-reason"
              className="input"
              value={estopReason}
              maxLength={200}
              onChange={(e) => setEstopReason(e.target.value)}
              placeholder="e.g. reviewing strategy behaviour"
            />
          </div>
        </Modal>
      ) : null}

      {creatingMission ? (
        <Modal
          title="New paper mission (simulated)"
          onClose={() => setCreatingMission(false)}
          footer={
            <>
              <button className="btn" onClick={() => setCreatingMission(false)}>Cancel</button>
              <button
                className="btn btn-primary"
                disabled={busy || !mName.trim() || !mAccount}
                onClick={() => void createMission()}
              >
                {busy ? <span className="spinner" aria-hidden="true" /> : null}
                Create (paused)
              </button>
            </>
          }
        >
          <p className="faint">
            Missions are created <strong>paused</strong> and only advance on
            explicit ticks — no autonomous execution exists.
          </p>
          <div className="field">
            <label className="label" htmlFor="pm-name">Name</label>
            <input
              id="pm-name"
              className="input"
              value={mName}
              maxLength={128}
              onChange={(e) => setMName(e.target.value)}
              placeholder="e.g. BTC trend practice"
            />
          </div>
          <div className="field">
            <label className="label" htmlFor="pm-account">Paper account</label>
            <select
              id="pm-account"
              className="select"
              value={mAccount}
              onChange={(e) => setMAccount(e.target.value)}
            >
              {(accounts ?? []).map((a) => (
                <option key={a.id} value={a.id}>
                  {a.label || a.id} ({a.current_balance} {a.currency})
                </option>
              ))}
            </select>
          </div>
          <div className="grid-2" style={{ gap: "var(--space-3)" }}>
            <div>
              <label className="label" htmlFor="pm-strategy">Strategy (catalog engine)</label>
              <select
                id="pm-strategy"
                className="select"
                value={mStrategy}
                onChange={(e) => setMStrategy(e.target.value)}
              >
                {["trend_following", "mean_reversion", "momentum_breakout", "breakout_retest"].map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="pm-instrument">Instrument to watch</label>
              <input
                id="pm-instrument"
                className="input mono"
                value={mInstrument}
                maxLength={32}
                onChange={(e) => setMInstrument(e.target.value.toUpperCase())}
              />
            </div>
          </div>
          <div className="grid-2" style={{ gap: "var(--space-3)", marginTop: "var(--space-3)" }}>
            <div>
              <label className="label" htmlFor="pm-timeframe">Timeframe</label>
              <select
                id="pm-timeframe"
                className="select"
                value={mTimeframe}
                onChange={(e) => setMTimeframe(e.target.value)}
              >
                {MISSION_TIMEFRAMES.map((t) => (
                  <option key={t} value={t}>{t}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="label" htmlFor="pm-risk">Risk per trade (%)</label>
              <input
                id="pm-risk"
                className="input mono tnum"
                inputMode="decimal"
                value={mRiskPct}
                onChange={(e) => setMRiskPct(e.target.value)}
                title="Fraction of equity risked per trade — the platform requires 0 < risk ≤ 1 (100%)."
              />
            </div>
          </div>
          <fieldset
            style={{
              marginTop: "var(--space-4)",
              border: "1px solid var(--border)",
              borderRadius: "var(--radius)",
              padding: "var(--space-3)",
            }}
          >
            <legend className="label" style={{ padding: "0 var(--space-2)" }}>
              Instrument contract (required by the platform — never guessed)
            </legend>
            <p className="faint" style={{ marginTop: 0 }}>
              The platform's mission contract requires the full instrument
              specification (tick/pip sizes, lot grid, precisions, account
              currency) for position sizing and P&L conversion. Presets fill
              the real, standard specifications of two common instruments —
              every field stays editable, and the spec's symbol follows the
              instrument field above.
            </p>
            <div className="field">
              <label className="label" htmlFor="pm-preset">Preset (fills the fields below)</label>
              <select
                id="pm-preset"
                className="select"
                value={mPreset}
                onChange={(e) => applyPreset(e.target.value)}
              >
                <option value="BTCUSDT">BTCUSDT — crypto, Binance spot contract</option>
                <option value="EURUSD">EURUSD — forex, standard 100 000 lot</option>
                <option value="custom">Custom (edit the fields below)</option>
              </select>
            </div>
            <div className="grid-2" style={{ gap: "var(--space-3)" }}>
              <div>
                <label className="label" htmlFor="pm-asset-class">Asset class</label>
                <select
                  id="pm-asset-class"
                  className="select"
                  value={mSpec.asset_class}
                  onChange={(e) => setMSpec({ ...mSpec, asset_class: e.target.value })}
                >
                  {ASSET_CLASSES.map((c) => (
                    <option key={c} value={c}>{c}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="label" htmlFor="pm-account-currency">Account currency</label>
                <input
                  id="pm-account-currency"
                  className="input mono"
                  value={mSpec.account_currency}
                  maxLength={12}
                  onChange={(e) => setMSpec({ ...mSpec, account_currency: e.target.value.toUpperCase() })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-base">Base currency</label>
                <input
                  id="pm-base"
                  className="input mono"
                  value={mSpec.base}
                  maxLength={12}
                  onChange={(e) => setMSpec({ ...mSpec, base: e.target.value.toUpperCase() })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-quote">Quote currency</label>
                <input
                  id="pm-quote"
                  className="input mono"
                  value={mSpec.quote}
                  maxLength={12}
                  onChange={(e) => setMSpec({ ...mSpec, quote: e.target.value.toUpperCase() })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-contract-size">Contract size (units per 1.0 lot)</label>
                <input
                  id="pm-contract-size"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={mSpec.contract_size}
                  onChange={(e) => setMSpec({ ...mSpec, contract_size: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-tick-size">Tick size</label>
                <input
                  id="pm-tick-size"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={mSpec.tick_size}
                  onChange={(e) => setMSpec({ ...mSpec, tick_size: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-pip-size">Pip size</label>
                <input
                  id="pm-pip-size"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={mSpec.pip_size}
                  onChange={(e) => setMSpec({ ...mSpec, pip_size: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-lot-step">Lot step</label>
                <input
                  id="pm-lot-step"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={mSpec.lot_step}
                  onChange={(e) => setMSpec({ ...mSpec, lot_step: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-min-volume">Min volume</label>
                <input
                  id="pm-min-volume"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={mSpec.min_volume}
                  onChange={(e) => setMSpec({ ...mSpec, min_volume: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-max-volume">Max volume</label>
                <input
                  id="pm-max-volume"
                  className="input mono tnum"
                  inputMode="decimal"
                  value={mSpec.max_volume}
                  onChange={(e) => setMSpec({ ...mSpec, max_volume: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-price-precision">Price precision (0–12)</label>
                <input
                  id="pm-price-precision"
                  className="input mono tnum"
                  inputMode="numeric"
                  value={mSpec.price_precision}
                  onChange={(e) => setMSpec({ ...mSpec, price_precision: e.target.value })}
                />
              </div>
              <div>
                <label className="label" htmlFor="pm-volume-precision">Volume precision (0–8)</label>
                <input
                  id="pm-volume-precision"
                  className="input mono tnum"
                  inputMode="numeric"
                  value={mSpec.volume_precision}
                  onChange={(e) => setMSpec({ ...mSpec, volume_precision: e.target.value })}
                />
              </div>
              <div style={{ gridColumn: "1 / -1" }}>
                <label className="label" htmlFor="pm-quote-rate">
                  Quote → account rate (required when quote ≠ account currency)
                </label>
                <input
                  id="pm-quote-rate"
                  className="input mono tnum"
                  inputMode="decimal"
                  placeholder="e.g. 1.0850"
                  value={mSpec.quote_to_account_rate}
                  onChange={(e) => setMSpec({ ...mSpec, quote_to_account_rate: e.target.value })}
                />
              </div>
            </div>
          </fieldset>
          {formError ? (
            <div className="banner banner-danger" role="alert" style={{ marginTop: "var(--space-3)" }}>
              <div className="banner-body">{formError}</div>
            </div>
          ) : null}
        </Modal>
      ) : null}
    </div>
  );
}
