/**
 * Paper — explicitly simulated practice infrastructure.
 *
 * Everything in this view is SIMULATED / PAPER and labelled as such at all
 * times: demo account ledgers (local, deterministic), demo missions driven
 * only by explicit ticks, and server-side risk limits. No real-money
 * controls exist anywhere in this app. Order execution requires a demo
 * broker adapter that the platform does not ship — that truth is displayed,
 * never papered over.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@/api/client";
import { demoMissions, paper } from "@/api/endpoints";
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
  const [localError, setLocalError] = useState<ApiError | null>(null);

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
    setBusy(true);
    setLocalError(null);
    try {
      await demoMissions.create({
        demo_account_id: mAccount,
        name: mName.trim(),
        strategy_name: mStrategy,
        config: { instrument: mInstrument.trim().toUpperCase() },
      });
      setCreatingMission(false);
      setMName("");
      await load();
    } catch (err) {
      if (err instanceof ApiError) setLocalError(err);
      else capture(err);
    } finally {
      setBusy(false);
    }
  }

  async function transition(mission: DemoMission, action: "pause" | "resume" | "cancel" | "tick") {
    setBusy(true);
    setLocalError(null);
    try {
      if (action === "tick") await demoMissions.tick(mission.id);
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
        Execution requires a demo broker adapter — the platform ships none,
        so order submission is <strong>honestly unavailable</strong>. Missions
        advance only when explicitly ticked; there is no background scheduler.
        Overnight-style continuous execution would require the API and worker
        to keep running — nothing runs while they are offline.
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

      {/* Risk limits */}
      <section className="panel panel-pad" aria-label="Risk limits">
        <h3>Risk limits (server-enforced)</h3>
        {limits === null ? (
          <Loading>Loading limits…</Loading>
        ) : (
          <div style={{ overflowX: "auto", marginTop: "var(--space-4)" }}>
            <table className="table">
              <tbody>
                {Object.entries(limits).map(([k, v]) => (
                  <tr key={k}>
                    <td className="mono">{k}</td>
                    <td className="tnum">{v == null ? "—" : String(v)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="faint" style={{ marginTop: "var(--space-3)" }}>
              Limits are enforced by the platform on every paper order. The
              emergency stop and limit editing are available through the
              platform tools; this view displays the active configuration.
            </p>
          </div>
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
        </Modal>
      ) : null}
    </div>
  );
}
