/**
 * DocumentsResearchView — renders Zhimski's canonical `documents.research`
 * response (branch agent/zhimski-intelligence @ 25eca0b):
 *
 * - provenance (file, extraction method + tools, sha256 handling);
 * - typed ANCHORED claims — contract terms, strategy rules and formulae,
 *   each with its page/sheet/row/line locator (rendered, never collapsed);
 * - injected-passage warnings (untrusted content is reported, never obeyed);
 * - the verification block: term verdicts (match/mismatch/unverifiable/
 *   ambiguous), the sizing gate, untrusted claims, and the DETERMINISTIC
 *   FORMULA VERDICTS (parse + bind + evaluate — never an LLM opinion);
 * - the platform's guarantees, verbatim.
 *
 * Verification needs an instrument spec (the authoritative values to
 * compare against). The user supplies it — nothing is invented here.
 */
import { useState } from "react";
import type { DocumentsResearchResponse, FormulaVerification } from "@/api/research";

function locatorText(loc: Record<string, unknown> | undefined): string {
  if (!loc) return "no locator";
  const parts: string[] = [];
  if (loc.page != null) parts.push(`page ${loc.page}`);
  if (loc.sheet != null) parts.push(`sheet ${loc.sheet}`);
  if (loc.row != null) parts.push(`row ${loc.row}`);
  if (loc.line != null) parts.push(`line ${loc.line}`);
  return parts.length > 0 ? parts.join(" · ") : "no locator";
}

function verdictChip(verdict: string): string {
  if (verdict === "match" || verdict === "matches_authoritative_value") return "chip-ok";
  if (verdict === "mismatch") return "chip-warn";
  return "chip-faint";
}

function FormulaVerdictRow({ fv }: { fv: FormulaVerification }) {
  return (
    <div className="analysis-layer" style={{ padding: "var(--space-2) var(--space-3)" }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <code className="mono">{fv.formula}</code>
        <span className={`chip ${verdictChip(fv.verdict)}`}>{fv.verdict}</span>
        {fv.computed != null ? (
          <span className="faint">computed: {fv.computed}</span>
        ) : null}
        {fv.matched_authority ? (
          <span className="faint">matches: {fv.matched_authority}</span>
        ) : null}
      </div>
      {fv.variables.length > 0 ? (
        <div className="faint" style={{ marginTop: 4 }}>
          variables: {fv.variables.join(", ")}
          {fv.unbound.length > 0 ? (
            <span className="chip chip-warn" style={{ marginLeft: 6 }}>
              unbound: {fv.unbound.join(", ")}
            </span>
          ) : null}
        </div>
      ) : null}
      <div className="faint" style={{ marginTop: 4 }}>{fv.note}</div>
    </div>
  );
}

const INSTRUMENT_FIELDS: { key: string; label: string; placeholder: string }[] = [
  { key: "symbol", label: "Symbol", placeholder: "e.g. BTCUSDT" },
  { key: "asset_class", label: "Asset class", placeholder: "e.g. crypto" },
  { key: "contract_size", label: "Contract size", placeholder: "e.g. 1" },
  { key: "tick_size", label: "Tick size", placeholder: "e.g. 0.01" },
  { key: "pip_size", label: "Pip size", placeholder: "e.g. 0.01" },
  { key: "lot_step", label: "Lot step", placeholder: "e.g. 0.001" },
  { key: "min_volume", label: "Min volume", placeholder: "e.g. 0.001" },
  { key: "max_volume", label: "Max volume", placeholder: "e.g. 1000" },
  { key: "price_precision", label: "Price precision", placeholder: "e.g. 2" },
  { key: "volume_precision", label: "Volume precision", placeholder: "e.g. 3" },
  { key: "account_currency", label: "Account currency", placeholder: "e.g. USD" },
];

export function DocumentsResearchView({
  result,
  onVerify,
  verifyBusy,
}: {
  result: DocumentsResearchResponse;
  onVerify?: (instrument: Record<string, unknown>) => void;
  verifyBusy?: boolean;
}) {
  const [showInstrumentForm, setShowInstrumentForm] = useState(false);
  const [instrumentDraft, setInstrumentDraft] = useState<Record<string, string>>({
    symbol: "",
    asset_class: "crypto",
    contract_size: "1",
    tick_size: "0.01",
    pip_size: "0.01",
    lot_step: "0.001",
    min_volume: "0.001",
    max_volume: "1000",
    price_precision: "2",
    volume_precision: "3",
    account_currency: "USD",
  });

  const v = result.verification;
  const claims = result.claims;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }} aria-label="Canonical document research">
      {/* ---------------- provenance -------------------------------------- */}
      <div className="analysis-layer">
        <div className="section-title" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          Document research · canonical pipeline
          <span className="chip chip-faint">{claims.extraction_method}</span>
        </div>
        <div className="faint">
          {result.provenance.file_name ?? result.provenance.file_id} ·{" "}
          {result.provenance.mime_type} · extracted via{" "}
          {result.provenance.extraction_tools.join(" → ")}
        </div>
        <div className="faint">
          {result.provenance.source_sha256
            ? `source sha256 ${result.provenance.source_sha256.slice(0, 16)}… (caller-supplied)`
            : result.provenance.sha256_note}
        </div>
        {result.document.title ? (
          <div className="faint">title: {result.document.title}</div>
        ) : null}
        {result.document.injected_passages.length > 0 ? (
          <div className="banner banner-warn" role="note" style={{ marginTop: "var(--space-2)" }}>
            <div className="banner-body">
              <strong>Prompt-injection-suspect passages found ({result.document.injected_passages.length})</strong>
              <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                {result.document.injected_passages.slice(0, 5).map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
              <div className="faint" style={{ marginTop: 4 }}>{result.document.untrusted_note}</div>
            </div>
          </div>
        ) : null}
      </div>

      {/* ---------------- anchored claims --------------------------------- */}
      <div className="analysis-layer">
        <div className="section-title">
          Anchored claims · {claims.contract_terms.length} contract terms ·{" "}
          {claims.strategy_rules.length} strategy rules · {claims.formulae.length} formulae
        </div>
        {claims.contract_terms.length > 0 ? (
          <div className="md-table-wrap" style={{ maxHeight: 260, overflow: "auto", marginTop: "var(--space-2)" }}>
            <table className="table md-table" aria-label="Contract term claims">
              <thead>
                <tr>
                  <th>term</th>
                  <th>claimed value</th>
                  <th>source anchor</th>
                  {v ? <th>verdict</th> : null}
                </tr>
              </thead>
              <tbody>
                {claims.contract_terms.map((c, i) => {
                  const verdict = v?.verdicts.find((tv) => tv.term === c.term);
                  return (
                    <tr key={`${c.term}-${i}`}>
                      <td>{c.term}{c.untrusted ? " ⚠" : ""}</td>
                      <td className="mono">{c.value ?? "(no numeric value)"}</td>
                      <td className="faint">{locatorText(c.locator)}</td>
                      {v && verdict ? (
                        <td>
                          <span className={`chip ${verdictChip(verdict.verdict)}`}>{verdict.verdict}</span>
                        </td>
                      ) : null}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="faint" style={{ margin: 0 }}>
            No contract-term claims were detected in this document.
          </p>
        )}

        {claims.strategy_rules.length > 0 ? (
          <div style={{ marginTop: "var(--space-2)" }}>
            <strong className="faint">Strategy rules (inventoried as untested):</strong>
            <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {claims.strategy_rules.map((r, i) => (
                <li key={i}>
                  {r.rule} <span className="faint">({locatorText(r.locator)})</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}

        {claims.formulae.length > 0 ? (
          <div style={{ marginTop: "var(--space-2)" }}>
            <strong className="faint">Formulae quoted from the document:</strong>
            <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {claims.formulae.map((f, i) => (
                <li key={i}>
                  <code className="mono">{f.formula}</code>{" "}
                  {f.variables.length > 0 ? `(variables: ${f.variables.join(", ")})` : ""}{" "}
                  <span className="faint">({locatorText(f.locator)})</span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>

      {/* ---------------- verification + formula verdicts ----------------- */}
      <div className="analysis-layer">
        <div className="section-title" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          Verification against the authoritative instrument
          {v ? (
            <span className={`chip ${v.sizing_gate === "permitted" ? "chip-ok" : "chip-warn"}`}>
              sizing gate: {v.sizing_gate}
            </span>
          ) : (
            <span className="chip chip-faint">not run — needs an instrument</span>
          )}
        </div>

        {!v ? (
          <div>
            <p className="faint" style={{ margin: "0 0 var(--space-2)" }}>
              Supply the authoritative instrument specification to compare the
              claimed contract terms and run the deterministic formula
              verification (parse + bind + evaluate — never an LLM opinion).
              Documents never override authoritative metadata for sizing.
            </p>
            {onVerify ? (
              <>
                <button className="btn btn-sm" onClick={() => setShowInstrumentForm((x) => !x)}>
                  {showInstrumentForm ? "Hide instrument form" : "Provide instrument spec"}
                </button>
                {showInstrumentForm ? (
                  <div style={{ marginTop: "var(--space-3)", display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
                    <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
                      {INSTRUMENT_FIELDS.map((f) => (
                        <label key={f.key}>
                          <span className="faint">{f.label}</span>
                          <input
                            className="input mono"
                            value={instrumentDraft[f.key] ?? ""}
                            onChange={(e) =>
                              setInstrumentDraft((d) => ({ ...d, [f.key]: e.target.value }))
                            }
                            placeholder={f.placeholder}
                            aria-label={`Instrument ${f.label}`}
                          />
                        </label>
                      ))}
                    </div>
                    <button
                      className="btn btn-primary"
                      disabled={verifyBusy || !instrumentDraft.symbol.trim()}
                      onClick={() => {
                        const spec: Record<string, unknown> = {
                          symbol: instrumentDraft.symbol.trim().toUpperCase(),
                        };
                        for (const f of INSTRUMENT_FIELDS) {
                          if (f.key === "symbol") continue;
                          const raw = (instrumentDraft[f.key] ?? "").trim();
                          if (raw === "") continue;
                          spec[f.key] = /^\d+$/.test(raw) ? Number(raw) : raw;
                        }
                        onVerify(spec);
                      }}
                    >
                      {verifyBusy ? "Verifying…" : "Verify claims + formulae"}
                    </button>
                  </div>
                ) : null}
              </>
            ) : null}
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
            {v.sizing_gate === "blocked" ? (
              <div className="banner banner-warn" role="note">
                <div className="banner-body">
                  <strong>Sizing is blocked by the platform</strong>
                  <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                    {v.blocking_reasons.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                  </ul>
                </div>
              </div>
            ) : (
              <div className="banner banner-ok" role="status">
                <div className="banner-body">
                  <strong>Sizing permitted</strong>
                  <div>
                    Every sizing-critical term was claimed exactly once,
                    consistently, and matches the authoritative values.
                  </div>
                </div>
              </div>
            )}
            <div className="faint">
              matched: {v.matched.length > 0 ? v.matched.join(", ") : "—"} · mismatched:{" "}
              {v.mismatched.length > 0 ? v.mismatched.join(", ") : "—"} · unverifiable:{" "}
              {v.unverifiable.length > 0 ? v.unverifiable.join(", ") : "—"} · ambiguous:{" "}
              {v.ambiguous.length > 0 ? v.ambiguous.join(", ") : "—"} · missing terms:{" "}
              {v.missing_terms.length > 0 ? v.missing_terms.join(", ") : "—"}
            </div>
            {v.untrusted_claims.length > 0 ? (
              <div className="faint">
                untrusted claims (injection-suspect passages): {v.untrusted_claims.join(", ")}
              </div>
            ) : null}

            {/* -------- deterministic formula verdicts --------------------- */}
            {v.formula_verifications.length > 0 ? (
              <div>
                <strong className="faint">
                  Formula verification verdicts ({v.formula_verifications.length}) —
                  deterministic parse + bind + evaluate:
                </strong>
                <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)", marginTop: "var(--space-2)" }}>
                  {v.formula_verifications.map((fv, i) => (
                    <FormulaVerdictRow key={`${fv.formula}-${i}`} fv={fv} />
                  ))}
                </div>
              </div>
            ) : claims.formulae.length > 0 ? (
              <p className="faint">
                {claims.formulae.length} formula claim(s) produced no verdict —
                the engine never fakes a verification.
              </p>
            ) : null}
            <p className="faint" style={{ margin: 0 }}>{v.method}</p>
          </div>
        )}
      </div>

      {/* ---------------- guarantees -------------------------------------- */}
      <p className="faint" style={{ margin: 0 }}>
        Platform guarantees: {result.guarantees.join(" · ")}
      </p>
    </div>
  );
}
