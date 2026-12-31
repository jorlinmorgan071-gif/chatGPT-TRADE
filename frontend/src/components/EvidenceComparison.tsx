/**
 * EvidenceComparison — side-by-side view of TWO strategy/agent outputs
 * (Mission 05 §6) that NEVER flattens disagreements. Differences are
 * surfaced explicitly (different actions, different evidence strength,
 * different regimes); there is no merged or averaged verdict — the user
 * sees both conclusions and their supporting evidence exactly as each
 * strategy produced them.
 */
import type { StrategyResearchMission } from "@/api/endpoints";

function row(label: string, a: string, b: string, differs: boolean) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td className={differs ? "cmp-diff" : undefined}>{a}</td>
      <td className={differs ? "cmp-diff" : undefined}>{b}</td>
    </tr>
  );
}

function fmt(v: number | string | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return typeof v === "number" ? String(v) : v;
}

export function EvidenceComparison({
  left,
  right,
}: {
  left: StrategyResearchMission;
  right: StrategyResearchMission;
}) {
  const ls = left.summary;
  const rs = right.summary;
  const ld = ls?.signal ?? null;
  const rd = rs?.signal ?? null;

  const disagreements: string[] = [];
  if (ld && rd) {
    if (ld.action !== rd.action) {
      disagreements.push(
        `Action disagreement: run A concludes ${ld.action}, run B concludes ${rd.action}. Both are shown — no merged verdict is computed.`,
      );
    }
    if (ld.evidence?.evidence_strength !== rd.evidence?.evidence_strength) {
      disagreements.push(
        `Evidence strength differs: ${ld.evidence?.evidence_strength ?? "—"} vs ${rd.evidence?.evidence_strength ?? "—"} (${ld.evidence?.evidence_strength_reason ?? "no reason recorded"} / ${rd.evidence?.evidence_strength_reason ?? "no reason recorded"}).`,
      );
    }
    if (ld.regime_assessment !== rd.regime_assessment) {
      disagreements.push(
        `Regime assessment differs: “${ld.regime_assessment}” vs “${rd.regime_assessment}”.`,
      );
    }
    if (ld.window?.closed_candles !== rd.window?.closed_candles) {
      disagreements.push(
        `Different data windows: ${ld.window?.closed_candles ?? "—"} vs ${rd.window?.closed_candles ?? "—"} closed candles — the runs are not directly comparable.`,
      );
    }
  } else {
    disagreements.push(
      "One or both runs have no recorded signal — nothing to compare; no verdict is invented.",
    );
  }

  return (
    <div className="panel panel-pad" aria-label="Evidence comparison">
      <div className="section-title" style={{ display: "flex", alignItems: "center", gap: 8 }}>
        Evidence comparison
        <span className="chip chip-faint">disagreements preserved — never flattened</span>
      </div>

      {disagreements.length > 0 ? (
        <div className="banner banner-warn" role="note" style={{ margin: "var(--space-3) 0" }}>
          <div className="banner-body">
            <strong>Differences between the runs</strong>
            <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {disagreements.map((d) => (
                <li key={d}>{d}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      <div className="md-table-wrap">
        <table className="table md-table" aria-label="Side-by-side strategy outputs">
          <thead>
            <tr>
              <th />
              <th>Run A · {ls?.kind ?? left.workflow}</th>
              <th>Run B · {rs?.kind ?? right.workflow}</th>
            </tr>
          </thead>
          <tbody>
            {row("action", ld?.action ?? "—", rd?.action ?? "—", ld?.action !== rd?.action)}
            {row(
              "strategy version",
              ld ? `${ld.strategy_kind} ${ld.strategy_version}` : "—",
              rd ? `${rd.strategy_kind} ${rd.strategy_version}` : "—",
              ld?.strategy_version !== rd?.strategy_version,
            )}
            {row(
              "regime assessment",
              ld?.regime_assessment ?? "—",
              rd?.regime_assessment ?? "—",
              ld?.regime_assessment !== rd?.regime_assessment,
            )}
            {row(
              "evidence strength",
              ld?.evidence?.evidence_strength ?? "—",
              rd?.evidence?.evidence_strength ?? "—",
              ld?.evidence?.evidence_strength !== rd?.evidence?.evidence_strength,
            )}
            {row(
              "entry / stop / target",
              ld ? `${fmt(ld.entry)} / ${fmt(ld.stop)} / ${fmt(ld.target)}` : "—",
              rd ? `${fmt(rd.entry)} / ${fmt(rd.stop)} / ${fmt(rd.target)}` : "—",
              ld?.entry !== rd?.entry || ld?.stop !== rd?.stop || ld?.target !== rd?.target,
            )}
            {row(
              "window (closed candles)",
              String(ld?.window?.closed_candles ?? "—"),
              String(rd?.window?.closed_candles ?? "—"),
              ld?.window?.closed_candles !== rd?.window?.closed_candles,
            )}
            {row(
              "deterministic consistency",
              String(ls?.deterministic_consistency ?? "—"),
              String(rs?.deterministic_consistency ?? "—"),
              ls?.deterministic_consistency !== rs?.deterministic_consistency,
            )}
            {row(
              "backtest trades",
              String(ls?.backtest?.trade_count ?? "—"),
              String(rs?.backtest?.trade_count ?? "—"),
              ls?.backtest?.trade_count !== rs?.backtest?.trade_count,
            )}
            {row(
              "backtest final equity",
              fmt(ls?.backtest?.final_equity ?? null),
              fmt(rs?.backtest?.final_equity ?? null),
              String(ls?.backtest?.final_equity ?? "") !== String(rs?.backtest?.final_equity ?? ""),
            )}
            {row(
              "task failures",
              String(ls?.task_failures?.length ?? 0),
              String(rs?.task_failures?.length ?? 0),
              (ls?.task_failures?.length ?? 0) !== (rs?.task_failures?.length ?? 0),
            )}
          </tbody>
        </table>
      </div>

      <p className="faint" style={{ marginTop: "var(--space-3)", marginBottom: 0 }}>
        Both outputs are preserved verbatim above; this view computes no combined
        recommendation. Where a cell is highlighted, the runs disagree on that
        field — resolve the disagreement with the underlying evidence cards, not
        by averaging.
      </p>
    </div>
  );
}
