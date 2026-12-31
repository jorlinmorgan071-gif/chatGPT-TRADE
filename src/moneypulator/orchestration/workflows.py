"""Built-in workflows.

A workflow defines: validated input model, a planner (input -> TaskSpec list)
and an aggregator (outcomes -> summary with conflicting-result detection).
The engine is workflow-agnostic; new workflows only add entries to WORKFLOWS.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..agents.types import AgentCapability
from ..common import utcnow
from ..trading.backtest.costs import CostModel
from ..trading.instruments import InstrumentSpec
from ..trading.strategy.catalog import CATALOG
from ..trading.ta.ohlcv import Candle
from .models import TaskOutcome, TaskSpec, TaskStatus


class ResearchQuestionInput(BaseModel):
    """Deterministic research workflow: compute expressions, recall memory."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=2000)
    expressions: list[str] = Field(min_length=1, max_length=20)
    variables: dict[str, float] = Field(default_factory=dict)
    cross_check: bool = Field(
        default=False,
        description="Evaluate every expression twice (two tasks) and compare results.",
    )
    memory_query: str = Field(
        default="", max_length=255,
        description="Optional recall query against the user's long-term memory.",
    )


def _plan_research(input_model: ResearchQuestionInput) -> list[TaskSpec]:
    tasks: list[TaskSpec] = []
    for index, expression in enumerate(input_model.expressions):
        tasks.append(
            TaskSpec(
                task_key=f"expr-{index}",
                capability=AgentCapability.MATH,
                description=f"Evaluate: {expression}",
                input={"expression": expression, "variables": input_model.variables},
            )
        )
        if input_model.cross_check:
            tasks.append(
                TaskSpec(
                    task_key=f"expr-{index}-check",
                    capability=AgentCapability.MATH,
                    description=f"Cross-check: {expression}",
                    input={"expression": expression, "variables": input_model.variables},
                )
            )
    if input_model.memory_query:
        tasks.append(
            TaskSpec(
                task_key="memory",
                capability=AgentCapability.MEMORY,
                description=f"Recall memories for: {input_model.memory_query}",
                input={"query": input_model.memory_query},
            )
        )
    return tasks


_EPSILON = 1e-9


def _aggregate_research(
    input_model: ResearchQuestionInput, outcomes: list[TaskOutcome]
) -> dict[str, Any]:
    answers: dict[str, float] = {}
    conflicts: list[dict[str, Any]] = []

    # Group values by normalised expression for cross-check conflict detection.
    values_by_expression: dict[str, list[float]] = {}
    for outcome in outcomes:
        if (
            outcome.status is TaskStatus.SUCCEEDED
            and outcome.output
            and "expression" in outcome.output
        ):
            expression = str(outcome.output["expression"])
            value = float(outcome.output["value"])
            answers[expression] = value
            values_by_expression.setdefault(expression, []).append(value)

    for expression, values in values_by_expression.items():
        if len(values) > 1:
            spread = max(values) - min(values)
            if spread > _EPSILON:
                conflicts.append({"expression": expression, "values": values})

    memory_outcomes = [
        o
        for o in outcomes
        if o.capability == AgentCapability.MEMORY and o.status is TaskStatus.SUCCEEDED
    ]

    return {
        "question": input_model.question,
        "answers": answers,
        "computed_count": len(values_by_expression),
        "cross_check_conflicts": conflicts,
        "memory": memory_outcomes[0].output if memory_outcomes else None,
        "completed_at": utcnow().isoformat(timespec="seconds"),
    }


@dataclass(frozen=True)
class Workflow:
    name: str
    description: str
    input_model: type[BaseModel]
    plan: Callable[[Any], list[TaskSpec]]
    aggregate: Callable[[Any, list[TaskOutcome]], dict[str, Any]]


# --------------------------------------------------------------------------- #
# Zhimski: strategy research workflow
# --------------------------------------------------------------------------- #


class StrategyResearchInput(BaseModel):
    """Research mission: strategy signal + backtest (+ deterministic check)."""

    model_config = ConfigDict(extra="forbid")

    kind: str
    candles: list[Candle] = Field(min_length=2, max_length=400)
    params: dict[str, float | int] | None = None
    instrument: InstrumentSpec
    initial_equity: Decimal = Field(default=Decimal("10000"), gt=0)
    risk_pct: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)
    costs: CostModel = Field(default_factory=CostModel)
    cross_check: bool = Field(
        default=False,
        description="Evaluate the signal twice and verify deterministic consistency.",
    )

    @field_validator("kind")
    @classmethod
    def _validate_kind(cls, value: str) -> str:
        if value not in CATALOG:
            raise ValueError(
                f"unknown strategy kind {value!r}; available: {sorted(CATALOG)}"
            )
        return value


def _plan_strategy_research(input_model: StrategyResearchInput) -> list[TaskSpec]:
    evaluate_input: dict[str, Any] = {
        "kind": input_model.kind,
        "candles": [c.model_dump(mode="json") for c in input_model.candles],
        "params": input_model.params,
    }
    tasks = [
        TaskSpec(
            task_key="signal",
            capability=AgentCapability.STRATEGY,
            description=f"Evaluate strategy {input_model.kind} on the supplied window",
            input={"tool": "strategy.evaluate", "input": evaluate_input},
        )
    ]
    if input_model.cross_check:
        tasks.append(
            TaskSpec(
                task_key="signal-check",
                capability=AgentCapability.STRATEGY,
                description="Deterministic consistency check of the same evaluation",
                input={"tool": "strategy.evaluate", "input": dict(evaluate_input)},
            )
        )
    tasks.append(
        TaskSpec(
            task_key="backtest",
            capability=AgentCapability.BACKTESTING,
            description=f"Backtest {input_model.kind} with the supplied cost model",
            input={
                "tool": "backtest.run",
                "input": {
                    "kind": input_model.kind,
                    "candles": [c.model_dump(mode="json") for c in input_model.candles],
                    "instrument": input_model.instrument.model_dump(mode="json"),
                    "params": input_model.params,
                    "initial_equity": str(input_model.initial_equity),
                    "risk_pct": str(input_model.risk_pct),
                    "costs": input_model.costs.model_dump(mode="json"),
                },
            },
        )
    )
    return tasks


def _aggregate_strategy_research(
    input_model: StrategyResearchInput, outcomes: list[TaskOutcome]
) -> dict[str, Any]:
    by_key = {o.task_key: o for o in outcomes}

    signal_outcome = by_key.get("signal")
    check_outcome = by_key.get("signal-check")
    backtest_outcome = by_key.get("backtest")
    signal_output = signal_outcome.output if signal_outcome is not None else None
    check_output = check_outcome.output if check_outcome is not None else None
    backtest_output = (
        backtest_outcome.output if backtest_outcome is not None else None
    )

    consistency: bool | None = None
    if check_output is not None and signal_output is not None:
        consistency = signal_output.get("decision") == check_output.get("decision")

    slim_backtest: dict[str, Any] | None = None
    if backtest_output:
        slim_backtest = {
            "trade_count": backtest_output.get("trade_count"),
            "rejected_orders": len(backtest_output.get("rejected_orders") or []),
            "final_equity": backtest_output.get("final_equity"),
            "initial_equity": backtest_output.get("initial_equity"),
            "metrics": backtest_output.get("metrics"),
            "benchmark_buy_hold_pct": backtest_output.get("benchmark_buy_hold_pct"),
            "catalog_version": backtest_output.get("catalog_version"),
        }

    conflicts: list[dict[str, Any]] = []
    for key in ("signal", "signal-check", "backtest"):
        outcome = by_key.get(key)
        if outcome is None or outcome.status is not TaskStatus.FAILED:
            continue
        error = outcome.error
        code = str(error.get("code")) if error else None
        conflicts.append({"task": key, "code": code})
    if consistency is False:
        conflicts.append({
            "task": "signal-check",
            "code": "deterministic_consistency",
            "detail": "identical inputs produced different evaluation outputs",
        })

    decision = signal_output.get("decision") if signal_output else None
    return {
        "kind": input_model.kind,
        "signal": decision,
        "deterministic_consistency": consistency,
        "backtest": slim_backtest,
        "task_failures": conflicts,
        "limitations": [
            # Integration honesty fix: this mission never attests data
            # liveness. Candles arrive from the requesting client (fetched
            # via market.candles when a provider is configured); the
            # previous text wrongly asserted the provider state.
            "candles are caller-supplied; the mission does not attest their liveness",
            "signal and backtest share the same deterministic engines",
        ],
        "completed_at": utcnow().isoformat(timespec="seconds"),
    }


STRATEGY_RESEARCH = Workflow(
    name="strategy_research",
    description=(
        "Zhimski strategy research mission: evaluate a catalog strategy over a "
        "candle window and backtest it with a cost model, via the trading "
        "tools behind the zhimski-quant agent. Deterministic - an optional "
        "cross-check verifies consistency."
    ),
    input_model=StrategyResearchInput,
    plan=_plan_strategy_research,
    aggregate=_aggregate_strategy_research,
)


RESEARCH_QUESTION = Workflow(
    name="research_question",
    description=(
        "Deterministic research mission: evaluate arithmetic expressions "
        "(optionally cross-checked for conflicting results) and recall "
        "relevant user memories. Real computation only - no fabricated data."
    ),
    input_model=ResearchQuestionInput,
    plan=_plan_research,
    aggregate=_aggregate_research,
)

# --------------------------------------------------------------------------- #
# Eurelia: persistent demo-mission tick workflow (executed by the mission
# worker on the durable mission_jobs queue; see trading/runner.py)
# --------------------------------------------------------------------------- #


class DemoMissionTickInput(BaseModel):
    """One scheduled mission tick: data -> strategy -> risk -> paper."""

    model_config = ConfigDict(extra="forbid")

    mission_id: str = Field(min_length=8, max_length=44)


def _plan_mission_tick(input_model: DemoMissionTickInput) -> list[TaskSpec]:
    return [
        TaskSpec(
            task_key="tick",
            capability=AgentCapability.TRADING,
            description="Advance the demo mission by one honest idempotent tick",
            input={
                "tool": "demo.mission.tick",
                "input": {"mission_id": input_model.mission_id},
            },
        )
    ]


def _aggregate_mission_tick(
    input_model: DemoMissionTickInput, outcomes: list[TaskOutcome]
) -> dict[str, Any]:
    by_key = {o.task_key: o for o in outcomes}
    tick = by_key.get("tick")
    summary: dict[str, Any] = {"mission_id": input_model.mission_id}
    if tick is None:
        summary["tick"] = None
        return summary
    if tick.status is TaskStatus.SUCCEEDED and tick.output:
        output = dict(tick.output)
        # The tick output already carries the honest outcome; surface the
        # decision/skip essence plus scheduling info for the job record.
        summary["tick"] = {
            key: output.get(key)
            for key in (
                "action", "order_id", "order_state", "skipped_reason",
                "paused_reason", "duplicate", "tick_id", "simulated",
                "note",
            )
        }
    else:
        summary["tick"] = {
            "status": str(tick.status),
            "error": tick.error,
        }
    summary["completed_at"] = utcnow().isoformat(timespec="seconds")
    return summary


DEMO_MISSION_TICK = Workflow(
    name="demo_mission_tick",
    description=(
        "Eurelia persistent demo-mission tick: fetch fresh provider candles, "
        "evaluate the catalog strategy, enforce the server-side risk "
        "guardian and route permitted orders to the SIMULATED paper venue. "
        "Idempotent per closed candle; scheduled by the mission worker."
    ),
    input_model=DemoMissionTickInput,
    plan=_plan_mission_tick,
    aggregate=_aggregate_mission_tick,
)


WORKFLOWS: dict[str, Workflow] = {
    RESEARCH_QUESTION.name: RESEARCH_QUESTION,
    STRATEGY_RESEARCH.name: STRATEGY_RESEARCH,
    DEMO_MISSION_TICK.name: DEMO_MISSION_TICK,
}
