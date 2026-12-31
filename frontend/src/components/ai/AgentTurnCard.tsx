/**
 * AgentTurnCard — renders one real multi-agent AI turn: the assistant's
 * markdown answer plus the provenance the backend recorded (which
 * specialists ran, their models, actual tool calls, latencies,
 * disagreements, partial failures, trace ids). Every field comes from the
 * AgentTurnResponse; nothing is invented and no successful tool call is
 * shown unless the backend reported it.
 */
import { useState } from "react";
import type { AgentTurnResponse } from "@/api/ai";
import { Markdown } from "./Markdown";
import { StatusChip } from "@/components/ui";

const ROLE_LABELS: Record<string, string> = {
  mission_operator: "Mission operator (planner)",
  chart_visual: "Chart & visual",
  quant_strategy: "Quant & strategy",
  market_news: "Market data",
  risk_guardian: "Risk guardian",
  document_research: "Document research",
  memory_archivist: "Memory",
};

function toolName(call: Record<string, unknown>): string {
  return typeof call["tool"] === "string" ? call["tool"] : "(unnamed tool)";
}

/**
 * Per-role typed evidence the platform PERSISTS on the stored assistant
 * message (Lin 7a33d94+ metadata `specialist_evidence`). The full
 * specialist turn (answer, status, model, tool calls) is NOT persisted —
 * only this evidence is, and it is rendered exactly as stored.
 */
export interface PersistedEvidence {
  /** The message metadata is a model_dump of Lin's SpecialistEvidence —
   *  the REAL keys (observed_facts / deterministic_calculations), the
   *  same contract as the live turn. */
  observed_facts?: string[];
  deterministic_calculations?: string[];
  interpretations?: string[];
  hypotheses?: string[];
  missing_inputs?: string[];
  tool_references?: string[];
  quality?: string;
  veto?: boolean | null;
  veto_reason?: string;
  [k: string]: unknown;
}

function EvidenceList({ evidence }: { evidence: PersistedEvidence }) {
  return (
    <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
      {(evidence.observed_facts ?? []).map((e) => (
        <li key={`o-${e}`}>observed: {e}</li>
      ))}
      {(evidence.deterministic_calculations ?? []).map((e) => (
        <li key={`c-${e}`}>deterministic: {e}</li>
      ))}
      {(evidence.interpretations ?? []).map((e) => (
        <li key={`i-${e}`}>interpreted: {e}</li>
      ))}
      {(evidence.hypotheses ?? []).map((e) => (
        <li key={`h-${e}`}>hypothesis: {e}</li>
      ))}
      {(evidence.missing_inputs ?? []).map((e) => (
        <li key={`m-${e}`}>missing: {e}</li>
      ))}
      {(evidence.tool_references ?? []).map((e) => (
        <li key={`t-${e}`}>tool: {e}</li>
      ))}
    </ul>
  );
}

export function AgentTurnCard({
  turn,
  persistedEvidence,
}: {
  turn: AgentTurnResponse;
  /** Evidence the platform persisted on the STORED message (by role id) —
   *  rendered from the stored record, never from the live turn. */
  persistedEvidence?: Record<string, PersistedEvidence | null>;
}) {
  const [showActivity, setShowActivity] = useState(false);
  // Stored thread messages carry the turn summary (roles, planner reasoning,
  // trace ids) without per-specialist detail — the drawer is offered for
  // those too, and says plainly what is and isn't stored.
  const hasProv =
    turn.specialists.length > 0 ||
    turn.roles_used.length > 0 ||
    turn.trace_ids.length > 0 ||
    turn.planner_reasoning.length > 0 ||
    turn.disagreement.length > 0 ||
    turn.partial_failures.length > 0;

  return (
    <article className="agent-turn-card" aria-label="AI assistant answer">
      <div className="agent-turn-answer">
        <Markdown text={turn.response} />
      </div>

      {turn.risk_veto ? (
        <div className="banner banner-danger" role="alert">
          <div className="banner-body">
            <strong>Risk guardian veto</strong>
            <div>{turn.risk_veto}</div>
            <div className="faint" style={{ marginTop: 4 }}>
              The platform's risk guardian blocked a trade proposal in this
              turn. No order was created.
            </div>
          </div>
        </div>
      ) : null}

      {turn.disagreement.length > 0 ? (
        <div className="banner banner-warn" role="note">
          <div className="banner-body">
            <strong>Disagreement between specialists</strong>
            <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {turn.disagreement.map((d, i) => (
                <li key={i}>{d}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {turn.partial_failures.length > 0 ? (
        <div className="banner banner-danger" role="note">
          <div className="banner-body">
            <strong>Partial failures</strong>
            <ul style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
              {turn.partial_failures.map((p, i) => (
                <li key={i}>{p}</li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {hasProv ? (
        <div className="agent-turn-prov">
          <button
            className="btn btn-ghost btn-sm"
            aria-expanded={showActivity}
            onClick={() => setShowActivity((v) => !v)}
          >
            {showActivity ? "Hide" : "Show"} agent activity ({turn.roles_used.length}{" "}
            specialist{turn.roles_used.length === 1 ? "" : "s"})
          </button>

          {showActivity ? (
            <div className="agent-turn-detail">
              {turn.planner_reasoning ? (
                <details className="prov-block">
                  <summary className="faint">Planner reasoning</summary>
                  <p className="faint" style={{ whiteSpace: "pre-wrap" }}>
                    {turn.planner_reasoning}
                  </p>
                </details>
              ) : null}

              {turn.specialists.length === 0 && turn.roles_used.length > 0 ? (
                <p className="faint" style={{ margin: "2px 0 0" }}>
                  This thread message stores the turn summary only — the
                  per-specialist answers, models and tool calls live in the
                  platform's turn records (AI models panel).
                </p>
              ) : null}

              {persistedEvidence
                ? Object.entries(persistedEvidence).map(([roleId, evidence]) =>
                    evidence ? (
                      <details className="prov-block" key={`pe-${roleId}`}>
                        <summary className="faint">
                          Persisted evidence · {ROLE_LABELS[roleId] ?? roleId}
                          {evidence.quality ? ` · quality: ${evidence.quality}` : ""}
                        </summary>
                        <p className="faint" style={{ margin: "4px 0 0" }}>
                          Typed evidence the platform stored with this message
                          (the specialist's answer itself is not persisted).
                        </p>
                        <EvidenceList evidence={evidence} />
                      </details>
                    ) : null,
                  )
                : null}

              {turn.specialists.map((s) => (
                <div key={s.role_id} className="prov-specialist">
                  <div className="prov-head">
                    <strong>{ROLE_LABELS[s.role_id] ?? s.role_id}</strong>
                    <StatusChip status={s.status} />
                    {s.model_id ? (
                      <span className="chip chip-faint" title={`provider ${s.provider ?? "—"}`}>
                        {s.model_id}
                      </span>
                    ) : null}
                  </div>
                  {s.tool_calls.length > 0 ? (
                    <ul className="prov-tools">
                      {s.tool_calls.map((call, i) => (
                        <li key={i} className="mono faint">
                          {toolName(call)}
                          {typeof call["status"] === "string" ? ` — ${call["status"]}` : ""}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="faint" style={{ margin: "2px 0 0" }}>
                      no tool calls recorded
                    </p>
                  )}
                  {s.evidence ? (
                    <details className="prov-block">
                      <summary className="faint">
                        Typed evidence{s.evidence.quality ? ` · quality: ${s.evidence.quality}` : ""}
                      </summary>
                      <ul className="faint" style={{ margin: "4px 0 0", paddingLeft: "1.1rem" }}>
                        {(s.evidence.observed_facts ?? []).map((e) => (
                          <li key={`o-${e}`}>observed: {e}</li>
                        ))}
                        {(s.evidence.deterministic_calculations ?? []).map((e) => (
                          <li key={`c-${e}`}>deterministic: {e}</li>
                        ))}
                        {(s.evidence.interpretations ?? []).map((e) => (
                          <li key={`i-${e}`}>interpreted: {e}</li>
                        ))}
                        {(s.evidence.hypotheses ?? []).map((e) => (
                          <li key={`h-${e}`}>hypothesis: {e}</li>
                        ))}
                        {(s.evidence.missing_inputs ?? []).map((e) => (
                          <li key={`m-${e}`}>missing: {e}</li>
                        ))}
                        {(s.evidence.tool_references ?? []).map((e) => (
                          <li key={`t-${e}`}>tool: {e}</li>
                        ))}
                        {s.evidence.veto_reason ? (
                          <li key="veto-reason">risk veto: {s.evidence.veto_reason}</li>
                        ) : null}
                      </ul>
                    </details>
                  ) : null}

                  {s.error_message ? (
                    <div className="timeline-error">
                      {s.error_code ? <span className="mono">{s.error_code}: </span> : null}
                      {s.error_message}
                    </div>
                  ) : null}
                </div>
              ))}

              {turn.trace_ids.length > 0 ? (
                <p className="faint prov-trace">
                  trace {turn.trace_ids.map((t) => (
                    <code key={t}>{t}</code>
                  ))}
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}
