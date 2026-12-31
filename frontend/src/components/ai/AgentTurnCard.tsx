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

export function AgentTurnCard({ turn }: { turn: AgentTurnResponse }) {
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
