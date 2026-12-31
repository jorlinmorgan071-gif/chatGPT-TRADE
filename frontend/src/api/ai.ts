/**
 * AI contracts — typed against Lin's actual source
 * (src/moneypulator/api/routes/ai.py + ai/contracts.py + ai/router.py,
 * branch agent/lin-platform @ 99cf7e1 — the v1.1 five-state governance
 * roster, verified read-only before typing; earlier shapes remain valid).
 *
 * Honesty rules mirrored from the backend:
 * - `free_tier` is a hard routing gate; the UI never offers a paid model.
 * - provider_status is the platform's own live state, never assumed.
 * - Turn provenance (models, tool calls, disagreements, partial failures,
 *   trace ids) is rendered exactly as the backend recorded it.
 */
import { apiFetch } from "./client";

// --------------------------------------------------------------------- //
// Model roster (GET /api/v1/ai/models)
// --------------------------------------------------------------------- //

export type ModelCapability =
  | "reasoning"
  | "tool_calling"
  | "vision"
  | "long_context"
  | "coding";

/**
 * Five-state governance (Lin 99cf7e1, Mission 06 workstream 3):
 * - configured   in the roster (presence is never proof of health)
 * - verified_free free-tier AND recorded verification evidence
 * - reachable    provider operational AND circuit closed
 * - degraded     provider operational but circuit open
 * - unavailable  provider down (or unconfigured)
 */
export type GovernanceState =
  | "reachable"
  | "degraded"
  | "unavailable"
  | "unconfigured"
  | string;

export interface AIModel {
  model_id: string;
  provider: string;
  kind: "zai_cli" | "openai_compat" | string;
  capabilities: ModelCapability[];
  /** Hard routing gate — paid models are never eligible. */
  free_tier: boolean;
  context_limit_tokens: number | null;
  /** Primary-source provenance: live-observed response or official docs. */
  source: string;
  notes: string;
  provider_status: "operational" | "unconfigured" | "unavailable" | "degraded" | string;
  routing_eligible: boolean;
  /** v1.1 governance fields (99cf7e1, additive — absent on older builds). */
  verified_at?: string | null;
  observed_quota?: string | null;
  /** True when the free-tier verification evidence is older than the
   *  platform's staleness window (the platform's own flag, not a guess). */
  stale?: boolean;
  circuit_state?: "open" | "closed" | string;
  last_error_code?: string | null;
  last_success_at?: string | null;
  verified_free?: boolean;
  governance_state?: GovernanceState;
}

/**
 * The model's LIVE routability, exactly as the backend's router decides it
 * (ai/router.py _eligible @ 99cf7e1): free_tier AND provider operational
 * AND circuit closed — which is precisely governance_state "reachable" on
 * v1.1 rosters. Falls back to the provider_status-only view on older
 * builds (pre-governance rosters had no circuit visibility).
 */
export function modelRoutingState(m: AIModel): GovernanceState {
  if (typeof m.governance_state === "string") return m.governance_state;
  // Legacy shape: no circuit information was exposed.
  return m.provider_status === "operational" ? "reachable" : m.provider_status;
}

// --------------------------------------------------------------------- //
// Turn provenance history (GET /api/v1/ai/turns)
// --------------------------------------------------------------------- //

export interface AITurnRecord {
  id: string;
  trace_id: string;
  conversation_id: string;
  agent_id: string;
  provider: string;
  model_id: string;
  routing: {
    attempts?: {
      provider: string;
      model_id: string;
      status: string;
      error_code: string | null;
      error_message: string | null;
      latency_ms: number | null;
    }[];
    [k: string]: unknown;
  } | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  latency_ms: number | null;
  status: string;
  error_code: string | null;
  provider_request_id: string | null;
  created_at: string;
}

// --------------------------------------------------------------------- //
// Agent turn (POST /api/v1/ai/conversations/{id}/agent-turn)
// --------------------------------------------------------------------- //

export interface SpecialistTurn {
  role_id: string;
  status: string;
  answer: string;
  tool_calls: {
    tool?: string;
    status?: string;
    [k: string]: unknown;
  }[];
  error_code: string | null;
  error_message: string | null;
  model_id: string | null;
  provider: string | null;
  /** Typed structured evidence (Lin's SpecialistEvidence @ 5c5b768,
   *  verified read-only from source — identical field names at 7a33d94):
   *  observed_facts, deterministic_calculations, interpretations,
   *  hypotheses, missing inputs, tool references, a runtime-derived
   *  quality label, and the risk guardian's veto flag. Null when the
   *  specialist failed. NOTE: the deterministic-calculations property is
   *  `deterministic_calculations` on THIS contract — Zhimski's strategy/
   *  chart evidence uses `calculations`; the two are deliberately NOT
   *  aliased (no speculative masks). */
  evidence: {
    observed_facts?: string[];
    deterministic_calculations?: string[];
    interpretations?: string[];
    hypotheses?: string[];
    missing_inputs?: string[];
    tool_references?: string[];
    quality?: string;
    /** Risk-guardian veto flag (other specialists leave this unset). */
    veto?: boolean | null;
    veto_reason?: string;
    [k: string]: unknown;
  } | null;
}

export interface AgentTurnResponse {
  conversation_id: string;
  response: string;
  planner_reasoning: string;
  roles_used: string[];
  specialists: SpecialistTurn[];
  disagreement: string[];
  partial_failures: string[];
  trace_ids: string[];
  assistant_message_id: string;
  /** Concrete veto message when the risk guardian blocked a trade proposal
   *  in this turn (Lin 7a33d94, additive; null otherwise). */
  risk_veto: string | null;
}

// --------------------------------------------------------------------- //
// Endpoints
// --------------------------------------------------------------------- //

export const ai = {
  models: () => apiFetch<AIModel[]>("/ai/models"),
  turns: (conversationId?: string, limit = 50) =>
    apiFetch<{ items: AITurnRecord[]; limit: number; offset: number }>(
      `/ai/turns?limit=${limit}${conversationId ? `&conversation_id=${encodeURIComponent(conversationId)}` : ""}`,
    ),
  /** One multi-agent turn; the backend stores both messages and provenance. */
  agentTurn: (conversationId: string, message: string, signal?: AbortSignal) =>
    apiFetch<AgentTurnResponse>(
      `/ai/conversations/${encodeURIComponent(conversationId)}/agent-turn`,
      { method: "POST", body: { message }, signal },
    ),
};
