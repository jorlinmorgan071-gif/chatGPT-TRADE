"""Built-in workflows.

A workflow defines: validated input model, a planner (input -> TaskSpec list)
and an aggregator (outcomes -> summary with conflicting-result detection).
The engine is workflow-agnostic; new workflows only add entries to WORKFLOWS.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..agents.types import AgentCapability
from ..common import utcnow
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

WORKFLOWS: dict[str, Workflow] = {RESEARCH_QUESTION.name: RESEARCH_QUESTION}
