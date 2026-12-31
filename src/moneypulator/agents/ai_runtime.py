"""Agent runtime: real multi-agent, multi-model conversation (Mission 04 §3).

Execution model (bounded plan -> dispatch -> tools -> feedback -> answer):

1. **Planner** (mission-operator role) classifies the user turn and
   selects specialist roles. Output is validated against a strict JSON
   schema; one retry on malformed output, then an honest failure.
2. **Specialists** run in parallel (bounded pool). Each specialist may
   call tools through a strict ``TOOL_CALL: {"tool": ..., "input": ...}``
   / ``FINAL:`` protocol. Every tool call goes through
   ``ToolRegistry.invoke`` - permissions, audit, events and recording
   apply exactly as for human callers. Model-generated tool calls can
   never bypass the registry.
3. **Guardrails:** per-turn tool-call budget, per-user concurrency
   semaphore, duplicate-call loop detection, structured-output
   validation, per-turn timeouts, honest partial-failure reporting.
4. **Aggregator** (mission-operator) merges specialist answers into an
   evidence-aware final response that EXPOSES disagreement and missing
   evidence instead of averaging incompatible conclusions. The risk
   guardian's verdict is attached verbatim whenever trading was in
   scope.

Specialists share the free-model router; each turn records full
provenance via AIService (provider/model, routing, usage).
"""

from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from ..ai.contracts import ModelCapability, TaskKind
from ..errors import AppError, InvalidInputError
from ..tools.types import ToolContext

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from ..ai.service import AIService
    from ..config import Settings
    from ..events.bus import EventBus
    from ..memory.service import MemoryService
    from ..security.auth import Principal
    from ..tools.registry import ToolRegistry


# --------------------------------------------------------------------------- #
# Roles
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SpecialistRole:
    role_id: str
    charter: str
    tool_allowlist: tuple[str, ...] = ()


PLANNER_ROLE = SpecialistRole(
    role_id="mission_operator",
    charter=(
        "You are the mission operator of a trading-intelligence platform. "
        "You plan turns and merge specialist findings. You never invent "
        "market data, prices or conclusions - you orchestrate evidence."
    ),
)

RISK_GUARDIAN_CHARTER = (
    "You are the risk guardian. Your job is to CHALLENGE proposed trading "
    "actions: check them against the ACTUAL risk limits and positions "
    "returned by your tools, and state plainly whether the proposal "
    "respects them. Quote the real limit values. Never approve anything "
    "you could not verify with tool evidence. If evidence is missing, say "
    "what is missing. You have VETO authority over unsafe or unsupported "
    "trade proposals: set the veto flag in your evidence block when the "
    "proposal must not proceed, with the concrete reason. A veto never "
    "blocks analysis - it blocks presenting the trade as safe."
)

SPECIALIST_ROLES: dict[str, SpecialistRole] = {
    "chart_visual": SpecialistRole(
        role_id="chart_visual",
        charter=(
            "You are the visual/chart analysis specialist. Analyze images "
            "and charts STRICTLY from tool output: quote OCR text verbatim, "
            "use visual-analysis observations with their uncertainty notes. "
            "NEVER invent prices, symbols or timeframes that are not clearly "
            "present in the evidence. If the image is unclear, say so."
        ),
        tool_allowlist=(
            "file.image.analyze", "file.pdf.extract", "file.list",
            "time.now",
        ),
    ),
    "quant_strategy": SpecialistRole(
        role_id="quant_strategy",
        charter=(
            "You are the quantitative/strategy specialist. Use the exact "
            "computation tools for every number you report - arithmetic, "
            "indicators, strategy evaluation, backtests, sizing. Never do "
            "head-math for values you present: call the tool and quote its "
            "output."
        ),
        tool_allowlist=(
            "math.evaluate", "math.pips", "math.trade", "math.stats",
            "math.montecarlo", "math.kelly", "risk.sizing",
            "ta.ohlcv", "ta.sma", "ta.ema", "ta.rsi", "ta.macd",
            "ta.bollinger", "ta.atr", "ta.structure", "ta.fibonacci",
            "strategy.list", "strategy.evaluate", "strategy.register",
            "backtest.run",
        ),
    ),
    "market_news": SpecialistRole(
        role_id="market_news",
        charter=(
            "You are the market-data specialist. Fetch REAL market data "
            "with your tools and report exactly what they return - "
            "provider, timestamp, freshness. If no provider is configured "
            "the tools will refuse honestly; report that refusal verbatim "
            "instead of guessing prices."
        ),
        tool_allowlist=(
            "market.quote", "market.candles", "market.health",
            "market.observations", "time.now",
        ),
    ),
    "risk_guardian": SpecialistRole(
        role_id="risk_guardian",
        charter=RISK_GUARDIAN_CHARTER,
        tool_allowlist=(
            "risk.limits.get", "demo.positions.list", "demo.orders.list",
            "demo.account.list", "time.now",
        ),
    ),
    "document_research": SpecialistRole(
        role_id="document_research",
        charter=(
            "You are the document-research specialist. Extract document "
            "content with your tools and reason ONLY from the returned "
            "text, citing page/line/sheet anchors from the tool output. "
            "Never fabricate content that is not in the extraction."
        ),
        tool_allowlist=(
            "file.document.extract", "file.pdf.extract", "file.list",
            "file.image.analyze",
        ),
    ),
    "memory_archivist": SpecialistRole(
        role_id="memory_archivist",
        charter=(
            "You are the memory specialist. Recall the user's stored "
            "memories with your tools and summarize what is actually "
            "recorded - never infer facts the user has not saved."
        ),
        tool_allowlist=("memory.recall", "memory.note", "file.list"),
    ),
}

_PLANNER_PROMPT = """{charter}

Classify the user's turn and select which specialists must contribute.

Available specialists and when to include them:
- chart_visual: the turn refers to an uploaded image/chart/screenshot
- quant_strategy: ANY arithmetic or calculation the user asks to be
  computed or verified (however simple), indicators, strategies,
  backtests, sizing - platform policy: numbers come from tools
- market_news: live/current market prices, candles, provider health
- risk_guardian: the turn proposes or discusses placing/changing trades
- document_research: the turn refers to an uploaded document or file
- memory_archivist: the turn asks what the user previously saved/remembers
- none: a plain conversational answer suffices

Conversation context (most recent last):
{context}

User turn:
{message}

Respond with ONLY this JSON object, no other text:
{{"roles": ["<specialist_id>", ...], "reasoning": "<one short sentence>"}}
Use an empty roles array when no specialist is needed. Do not invent
specialist ids."""


# --------------------------------------------------------------------------- #
# Structured outputs
# --------------------------------------------------------------------------- #


class PlanOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[str] = Field(max_length=6)
    reasoning: str = Field(default="", max_length=500)

    @field_validator("roles")
    @classmethod
    def _validate_roles(cls, value: list[str]) -> list[str]:
        unknown = [r for r in value if r not in SPECIALIST_ROLES]
        if unknown:
            raise ValueError(
                f"unknown specialist roles: {unknown}; available: "
                f"{sorted(SPECIALIST_ROLES)}"
            )
        return value


class SpecialistEvidence(BaseModel):
    """Typed, structured evidence a specialist returns with its answer.

    Quality labels are DERIVED deterministically by the runtime (from
    actual tool outcomes) - the model's self-assessment is never trusted
    as a calibrated probability, and no numeric confidence is invented.
    """

    model_config = ConfigDict(extra="ignore")

    observed_facts: list[str] = Field(default_factory=list)
    deterministic_calculations: list[str] = Field(default_factory=list)
    interpretations: list[str] = Field(default_factory=list)
    hypotheses: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    tool_references: list[str] = Field(default_factory=list)
    #: tool_backed | partial | unstructured (runtime-derived, see above)
    quality: str = "unstructured"
    #: Risk-guardian veto flag (other specialists leave this unset).
    veto: bool | None = None
    veto_reason: str = ""


@dataclass
class SpecialistResult:
    role_id: str
    status: str  # succeeded | failed | skipped
    answer: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    model_id: str | None = None
    provider: str | None = None
    evidence: SpecialistEvidence | None = None


@dataclass
class AgentTurnResult:
    response: str
    planner_reasoning: str
    roles_used: list[str]
    specialists: list[SpecialistResult]
    trace_ids: list[str] = field(default_factory=list)
    disagreement: list[str] = field(default_factory=list)
    partial_failures: list[str] = field(default_factory=list)
    #: Concrete veto message when the risk guardian blocked a proposal.
    risk_veto: str | None = None


# --------------------------------------------------------------------------- #
# Runtime
# --------------------------------------------------------------------------- #


class AgentRuntime:
    def __init__(
        self,
        *,
        settings: Settings,
        ai_service: AIService,
        tools: ToolRegistry,
        memory: MemoryService,
        bus: EventBus,
        session_factory: sessionmaker[Session],
    ) -> None:
        self._settings = settings
        self._ai = ai_service
        self._tools = tools
        self._memory = memory
        self._bus = bus
        self._session_factory = session_factory
        self._user_semaphores: dict[str, threading.Semaphore] = {}
        self._semaphore_lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #

    def run_turn(
        self,
        db: Session,
        *,
        principal: Principal,
        conversation_id: str,
        message: str,
        history: list[dict[str, str]] | None = None,
    ) -> AgentTurnResult:
        if not self._settings.ai_enabled:
            raise InvalidInputError(
                "AI conversation turns are disabled on this server "
                "(MONEYPULATOR_AI_ENABLED=false)"
            )
        semaphore = self._semaphore_for(principal.user_id)
        if not semaphore.acquire(timeout=self._settings.ai_default_timeout_seconds):
            raise AppError(
                "too many concurrent AI turns for this user; retry shortly",
                code="rate_limited", http_status=429,
            )
        try:
            return self._run_turn_locked(
                db,
                principal=principal,
                conversation_id=conversation_id,
                message=message,
                history=history or [],
            )
        finally:
            semaphore.release()

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _semaphore_for(self, user_id: str) -> threading.Semaphore:
        with self._semaphore_lock:
            if user_id not in self._user_semaphores:
                self._user_semaphores[user_id] = threading.Semaphore(
                    self._settings.ai_per_user_concurrency
                )
            return self._user_semaphores[user_id]

    def _run_turn_locked(
        self, db, *, principal, conversation_id, message, history
    ) -> AgentTurnResult:
        context = self._render_history(history)
        trace_ids: list[str] = []

        # --- 1. Plan ----------------------------------------------------- #
        plan, planner_trace = self._plan(
            db, principal, conversation_id, message, context
        )
        trace_ids.append(planner_trace)

        roles = [r for r in plan.roles if r in SPECIALIST_ROLES]
        unknown = [r for r in plan.roles if r not in SPECIALIST_ROLES]

        # --- 2. Specialist dispatch (bounded parallel) ------------------- #
        specialists: list[SpecialistResult] = []
        if unknown:
            specialists.append(
                SpecialistResult(
                    role_id="(planner)",
                    status="failed",
                    error_code="unknown_role",
                    error_message=f"planner named unknown roles: {unknown}",
                )
            )
        if roles:
            workers = max(
                1, min(self._settings.ai_max_parallel_agents, len(roles))
            )
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(
                        self._run_specialist,
                        db,
                        principal=principal,
                        conversation_id=conversation_id,
                        role=SPECIALIST_ROLES[role],
                        message=message,
                        context=context,
                    ): role
                    for role in roles
                }
                for future, role in futures.items():
                    try:
                        specialists.append(future.result())
                    except AppError as exc:
                        # Typed, classified failure (provider failure,
                        # timeout, capability-unavailable...) - the code
                        # is preserved for honest partial reporting.
                        specialists.append(
                            SpecialistResult(
                                role_id=role,
                                status="failed",
                                error_code=exc.code,
                                error_message=(exc.message or str(exc))[:300],
                            )
                        )
                    except Exception as exc:  # noqa: BLE001 - isolation
                        specialists.append(
                            SpecialistResult(
                                role_id=role,
                                status="failed",
                                error_code="specialist_crashed",
                                error_message=str(exc)[:300],
                            )
                        )

        # --- 3. Aggregate ------------------------------------------------ #
        final_text, agg_trace = self._aggregate(
            db, principal, conversation_id, message, plan, specialists
        )
        trace_ids.append(agg_trace)

        disagreement = _detect_disagreement(specialists)
        return AgentTurnResult(
            response=final_text,
            planner_reasoning=plan.reasoning,
            roles_used=roles,
            specialists=specialists,
            trace_ids=trace_ids,
            disagreement=disagreement,
            partial_failures=[
                f"{s.role_id} [{s.error_code}]: {s.error_message or ''}"
                for s in specialists if s.status == "failed"
            ],
            risk_veto=_risk_veto(specialists) or next(
                (n for n in disagreement if n.startswith("risk_guardian VETOED")),
                None,
            ),
        )

    # ------------------------------------------------------------------ #
    # Planner
    # ------------------------------------------------------------------ #

    def _plan(self, db, principal, conversation_id, message, context) -> tuple[PlanOutput, str]:
        prompt = _PLANNER_PROMPT.format(
            charter=PLANNER_ROLE.charter, context=context or "(empty)", message=message
        )
        last_error: Exception | None = None
        for _attempt in range(2):  # one retry for malformed JSON
            try:
                result, record = self._ai.run_turn(
                    db,
                    user_id=principal.user_id,
                    conversation_id=conversation_id,
                    agent_id="mission_operator:plan",
                    messages=[{"role": "user", "content": prompt}],
                    capabilities=frozenset({ModelCapability.REASONING}),
                    task_kind=TaskKind.PLANNER,
                )
                parsed = _parse_json_block(result.text)
                return PlanOutput.model_validate(parsed), record.trace_id
            except ValidationError as exc:
                last_error = exc
                continue
            except _MalformedJSON:
                last_error = None
                continue
        raise InvalidInputError(
            "planner produced an invalid plan after retry",
            details={"error": str(last_error)[:300] if last_error else "malformed JSON"},
        )

    # ------------------------------------------------------------------ #
    # Specialists
    # ------------------------------------------------------------------ #

    def _run_specialist(
        self, _request_db, *, principal, conversation_id, role, message, context
    ) -> SpecialistResult:
        # Own session per specialist (thread safety + lock discipline):
        # the request session must never be shared across threads, and a
        # specialist's writes must not hold the SQLite write lock across
        # LLM latency. Committed after every tool call and at the end.
        session = self._session_factory()
        try:
            return self._run_specialist_in_session(
                session,
                principal=principal,
                conversation_id=conversation_id,
                role=role,
                message=message,
                context=context,
            )
        finally:
            try:
                session.commit()
            except Exception:  # noqa: BLE001 - provenance already committed
                session.rollback()
            session.close()

    def _run_specialist_in_session(
        self, db, *, principal, conversation_id, role, message, context
    ) -> SpecialistResult:
        ctx = ToolContext(
            user_id=principal.user_id,
            permissions=principal.permissions,
            trace_id=f"trc_agent_{role.role_id}",
            db=db,
            bus=self._bus,
            settings=self._settings,
        )
        budget = self._settings.ai_max_tool_calls_per_turn
        transcript: list[dict[str, str]] = [
            {"role": "system", "content": _specialist_system_prompt(role)},
            {
                "role": "user",
                "content": (
                    f"Conversation context (most recent last):\n"
                    f"{context or '(empty)'}\n\nUser turn:\n{message}"
                ),
            },
        ]
        seen_calls: set[tuple[str, str]] = set()
        tool_calls: list[dict[str, Any]] = []
        model_id: str | None = None
        provider: str | None = None

        for _ in range(budget + 1):
            result, record = self._ai.run_turn(
                db,
                user_id=principal.user_id,
                conversation_id=conversation_id,
                agent_id=role.role_id,
                messages=transcript,
                capabilities=frozenset({ModelCapability.TOOL_CALLING}),
                timeout_seconds=self._settings.ai_default_timeout_seconds,
                task_kind=TaskKind.TOOL_CALLING,
            )
            model_id, provider = record.model_id, record.provider
            text = result.text.strip()

            if text.startswith("FINAL:"):
                answer, evidence = _parse_final(text)
                evidence = _finalise_evidence(evidence, tool_calls)
                return SpecialistResult(
                    role_id=role.role_id,
                    status="succeeded",
                    answer=answer,
                    tool_calls=tool_calls,
                    model_id=model_id,
                    provider=provider,
                    evidence=evidence,
                )

            tool_call = _parse_tool_call(text)
            if tool_call is None:
                # Malformed response: give the model one corrective nudge
                # by feeding the protocol back; the budget bounds the loop.
                transcript.append({"role": "assistant", "content": text})
                transcript.append({
                    "role": "user",
                    "content": (
                        "Invalid response. Respond with EITHER "
                        '\'TOOL_CALL: {"tool": "...", "input": {...}}\' '
                        "OR 'FINAL: <your answer>'."
                    ),
                })
                continue

            tool_name = tool_call["tool"]
            tool_input = tool_call.get("input") or {}
            if tool_name not in role.tool_allowlist:
                # The attempt is RECORDED as evidence (visible in the
                # response and persisted metadata) even though it never
                # reaches the registry - prompt-injection attempts and
                # allowlist violations must not be invisible.
                tool_calls.append({
                    "tool": tool_name,
                    "status": "blocked_by_allowlist",
                    "error": {
                        "code": "tool_not_in_allowlist",
                        "message": (
                            f"tool '{tool_name}' is not in this "
                            "specialist's allowlist; the attempt was "
                            "blocked before execution"
                        ),
                    },
                })
                transcript.append({"role": "assistant", "content": text})
                transcript.append({
                    "role": "user",
                    "content": (
                        f"Tool '{tool_name}' is not in your allowlist. "
                        f"Allowed: {', '.join(role.tool_allowlist)}."
                    ),
                })
                continue
            call_key = (tool_name, json.dumps(tool_input, sort_keys=True))
            if call_key in seen_calls:
                transcript.append({
                    "role": "user",
                    "content": (
                        "You already called this tool with identical input; "
                        "use the previous result or answer with FINAL:."
                    ),
                })
                continue
            seen_calls.add(call_key)

            try:
                output = self._tools.invoke(tool_name, tool_input, ctx)
                outcome = {"tool": tool_name, "status": "succeeded",
                           "output": output}
            except AppError as exc:
                outcome = {
                    "tool": tool_name, "status": "failed",
                    "error": {"code": exc.code, "message": exc.message},
                }
            tool_calls.append(outcome)
            transcript.append({"role": "assistant", "content": text})
            transcript.append({
                "role": "tool",
                "content": json.dumps(outcome)[:_MAX_TOOL_EVIDENCE_CHARS],
            })
            # Commit after each tool call: the tool execution, its events
            # and audit rows become durable, and the write lock is
            # released BEFORE the next (potentially slow) LLM call.
            db.commit()

        # Budget exhausted without FINAL: honest partial result.
        return SpecialistResult(
            role_id=role.role_id,
            status="failed",
            error_code="tool_budget_exhausted",
            error_message=(
                f"specialist hit the {budget}-call tool budget without a "
                "final answer"
            ),
            tool_calls=tool_calls,
            model_id=model_id,
            provider=provider,
        )

    # ------------------------------------------------------------------ #
    # Aggregator
    # ------------------------------------------------------------------ #

    def _aggregate(
        self, db, principal, conversation_id, message, plan, specialists
    ) -> tuple[str, str]:
        if not specialists:
            # No specialist needed: the planner already classified the
            # turn as conversational - let the operator answer directly.
            result, record = self._ai.run_turn(
                db,
                user_id=principal.user_id,
                conversation_id=conversation_id,
                agent_id="mission_operator:answer",
                messages=[
                    {"role": "system", "content": PLANNER_ROLE.charter},
                    {"role": "user", "content": message},
                ],
                capabilities=frozenset({ModelCapability.REASONING}),
                task_kind=TaskKind.DOCUMENT_SYNTHESIS,
            )
            return result.text.strip(), record.trace_id

        evidence_lines = []
        for s in specialists:
            if s.status == "succeeded":
                structured = (
                    s.evidence.model_dump(mode="json") if s.evidence else None
                )
                evidence_lines.append(
                    f"## {s.role_id} (succeeded)\n{s.answer}\n"
                    f"Structured evidence: {json.dumps(structured)}\n"
                    f"Tool evidence: {json.dumps(s.tool_calls)[:2000]}"
                )
            else:
                evidence_lines.append(
                    f"## {s.role_id} (FAILED: {s.error_code} - "
                    f"{s.error_message})\nNo evidence from this specialist."
                )
        veto_rule = (
            "- The risk_guardian issued a VETO: the response must present "
            "the trade proposal as BLOCKED with the veto reason - never "
            "as safe, approved or recommended.\n"
            if _risk_veto(specialists)
            else ""
        )
        prompt = f"""{PLANNER_ROLE.charter}

Merge the specialist findings into ONE final answer for the user.

Rules:
- Use ONLY the specialist evidence below. Do not add facts.
- Attribute each claim to the specialist (and tool) that supports it.
- If specialists disagree, present the disagreement explicitly - never
  average incompatible conclusions.
- If a specialist failed or evidence is missing, say so plainly.
- Treat interpretations and hypotheses as such - never as verified facts.
- If the risk_guardian contributed, include its verdict clearly.
{veto_rule}
User turn:
{message}

Specialist findings:
""" + "\n\n".join(evidence_lines)

        result, record = self._ai.run_turn(
            db,
            user_id=principal.user_id,
            conversation_id=conversation_id,
            agent_id="mission_operator:aggregate",
            messages=[{"role": "user", "content": prompt}],
            capabilities=frozenset({ModelCapability.REASONING}),
        )
        return result.text.strip(), record.trace_id

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _render_history(history: list[dict[str, str]]) -> str:
        lines = []
        for message in history[-8:]:
            role = message.get("role", "?").upper()
            lines.append(f"[{role}] {message.get('content', '')[:600]}")
        return "\n".join(lines)


_MAX_TOOL_EVIDENCE_CHARS = 6000


_EVIDENCE_PROTOCOL = """
After your final answer, append ONE evidence block on its own line:
EVIDENCE: {{"observed_facts": ["..."], "deterministic_calculations": ["..."],
"interpretations": ["..."], "hypotheses": ["..."], "missing_inputs": ["..."],
"tool_references": ["tool.name", ...]}}
- observed_facts: things your tools actually returned (quote them).
- deterministic_calculations: results from computation tools.
- interpretations: your reading of the evidence (labelled as such).
- hypotheses: anything unverified (labelled as such).
- missing_inputs: what you could NOT verify.
- tool_references: the tool names that support the facts.
Never put a numeric confidence or probability in this block."""


def _specialist_system_prompt(role: SpecialistRole) -> str:
    veto_line = ""
    if role.role_id == "risk_guardian":
        veto_line = (
            '\nIn your evidence block also include "veto": true/false and '
            '"veto_reason": "..." when you veto an unsafe or unsupported '
            "trade proposal."
        )
    return f"""{role.charter}

Tool protocol: to call a tool respond with EXACTLY one line:
TOOL_CALL: {{"tool": "<name>", "input": {{...}}}}
When you have enough evidence, respond with:
FINAL: <your complete answer for the user>{_EVIDENCE_PROTOCOL}{veto_line}

Available tools: {', '.join(role.tool_allowlist)}
Rules: one tool call per response; wait for results; every number you
report must come from tool output, never from your own arithmetic."""


class _MalformedJSON(Exception):
    pass


def _parse_json_block(text: str) -> dict[str, Any]:
    """Extract the first JSON object from a model response."""
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise _MalformedJSON("no JSON object found")
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise _MalformedJSON(str(exc)) from exc
    if not isinstance(parsed, dict):
        raise _MalformedJSON("JSON payload is not an object")
    return parsed


def _parse_final(text: str) -> tuple[str, SpecialistEvidence | None]:
    """Split a FINAL response into (answer, evidence | None).

    Lenient: a missing or malformed EVIDENCE block keeps the answer and
    yields None - the runtime derives quality from ACTUAL tool outcomes,
    never from the model's self-assessment.
    """
    body = text[len("FINAL:"):].strip()
    marker = body.find("EVIDENCE:")
    evidence: SpecialistEvidence | None = None
    if marker != -1:
        answer = body[:marker].strip()
        payload = body[marker + len("EVIDENCE:"):].strip()
        try:
            parsed = json.loads(_extract_json_object(payload))
            if isinstance(parsed, dict):
                evidence = SpecialistEvidence.model_validate(parsed)
        except (json.JSONDecodeError, ValidationError):
            evidence = None
    else:
        answer = body
    return answer, evidence


def _extract_json_object(text: str) -> str:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise json.JSONDecodeError("no JSON object", text, 0)
    return text[start : end + 1]


def _finalise_evidence(
    evidence: SpecialistEvidence | None, tool_calls: list[dict[str, Any]]
) -> SpecialistEvidence:
    """Derive the deterministic fields the runtime actually trusts.

    - tool_references: ACTUAL successful tool names, merged with the
      model's claimed references (actual calls win; claimed-only refs
      are kept but marked by absence from actual);
    - quality: tool_backed (>=1 successful call + parsed evidence),
      partial (parsed evidence, no successful calls), unstructured
      (no parseable evidence block).
    The model's claimed quality label is NEVER trusted.
    """
    actual = sorted({
        c["tool"] for c in tool_calls if c.get("status") == "succeeded"
    })
    if evidence is None:
        # No parseable evidence block: the ACTUAL tool calls still count -
        # a turn with real successful calls is tool-backed evidence even
        # if the model skipped the structured block.
        return SpecialistEvidence(
            tool_references=actual,
            quality="tool_backed" if actual else "unstructured",
        )
    merged = sorted(set(evidence.tool_references) | set(actual))
    quality = (
        "tool_backed" if actual else (
            "partial" if evidence.tool_references else "unstructured"
        )
    )
    return evidence.model_copy(update={"tool_references": merged, "quality": quality})


def _parse_tool_call(text: str) -> dict[str, Any] | None:
    """Parse a strict ``TOOL_CALL: {...}`` response; None if malformed."""
    if not text.startswith("TOOL_CALL:"):
        return None
    payload = text[len("TOOL_CALL:"):].strip()
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or "tool" not in parsed:
        return None
    if not isinstance(parsed["tool"], str):
        return None
    return parsed


_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def _observed_numbers(evidence: SpecialistEvidence) -> set[str]:
    """Numbers claimed as OBSERVED FACTS in a specialist's evidence."""
    numbers: set[str] = set()
    for fact in evidence.observed_facts:
        numbers.update(_NUMBER_RE.findall(fact))
    return numbers


def _detect_disagreement(specialists: list[SpecialistResult]) -> list[str]:
    """Surface disagreement deterministically (Mission 05 §2).

    Beyond the guardian keyword fallback, two structural signals:

    1. risk_guardian veto (structured flag preferred, keyword fallback);
    2. conflicting OBSERVED numbers: two succeeded specialists citing the
       SAME tool but reporting disjoint numbers as observed facts - the
       note preserves both values and which tool supports each claim.

    These are runtime guarantees - the aggregator may resolve them, but
    it can never silently drop them.
    """
    notes: list[str] = []
    succeeded = [s for s in specialists if s.status == "succeeded"]
    guardian = next(
        (s for s in succeeded if s.role_id == "risk_guardian"), None
    )
    if guardian is not None:
        if guardian.evidence is not None and guardian.evidence.veto:
            notes.append(
                "risk_guardian VETOED the proposed action: "
                + (guardian.evidence.veto_reason or "no reason given")
            )
        elif any(
            word in guardian.answer.lower()
            for word in ("violates", "exceeds", "reject", "not respect",
                         "breach")
        ):
            notes.append(
                "risk_guardian challenged the proposed action; see its "
                "verdict in the response"
            )

    # Conflicting observed facts across specialists citing the same tool.
    for i in range(len(succeeded)):
        for j in range(i + 1, len(succeeded)):
            a, b = succeeded[i], succeeded[j]
            if a.evidence is None or b.evidence is None:
                continue
            shared_tools = (
                set(a.evidence.tool_references) & set(b.evidence.tool_references)
            )
            if not shared_tools:
                continue
            nums_a, nums_b = _observed_numbers(a.evidence), _observed_numbers(b.evidence)
            if nums_a and nums_b and nums_a.isdisjoint(nums_b):
                tool = sorted(shared_tools)[0]
                notes.append(
                    f"possible conflict: {a.role_id} reports "
                    f"{sorted(nums_a)} and {b.role_id} reports "
                    f"{sorted(nums_b)} as observed facts, both citing "
                    f"'{tool}' - verify which is correct"
                )
    return notes


def _risk_veto(specialists: list[SpecialistResult]) -> str | None:
    """Concrete veto message when the guardian blocked a proposal."""
    guardian = next(
        (s for s in specialists
         if s.role_id == "risk_guardian" and s.status == "succeeded"),
        None,
    )
    if guardian is None or guardian.evidence is None:
        return None
    if guardian.evidence.veto:
        return guardian.evidence.veto_reason or "risk guardian veto"
    return None
