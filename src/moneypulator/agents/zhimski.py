"""Zhimski Quant: deterministic trading-intelligence agent.

Dispatches task inputs of the shape ``{"tool": "<trading tool name>",
"input": {...}}`` to the tool registry, so every capability runs through the
full platform pipeline (validation, permissions, timeouts, recording,
events). The whitelist is closed: the agent never invents tools.

ANALYSIS_COMPLETED (already in the validated event catalogue, reserved for
"analysis agents once integrated") is emitted at the agent level after a
successful strategy/backtest dispatch - the tool registry emits the
TOOL_EXECUTION_* events for the underlying tool work.
"""

from __future__ import annotations

from typing import Any

from ..errors import InvalidInputError
from ..events.ambient import bind_session
from ..events.contracts import EventName
from ..tools.registry import ToolRegistry
from ..tools.types import ToolContext
from .types import AgentCapability, AgentDefinition

ZHIMSKI_TOOLS = frozenset({
    "math.pips",
    "math.trade",
    "math.stats",
    "math.montecarlo",
    "math.kelly",
    "risk.sizing",
    "ta.ohlcv",
    "ta.sma",
    "ta.ema",
    "ta.rsi",
    "ta.macd",
    "ta.bollinger",
    "ta.atr",
    "ta.structure",
    "ta.fibonacci",
    "strategy.list",
    "strategy.evaluate",
    "strategy.register",
    "backtest.run",
    "portfolio.analyze",
    "chart.parse",
    "chart.analyze",
    "dataset.csv",
    "dataset.xlsx",
    "documents.verify",
    "research.chart",
    "documents.research",
    "research.strategies",
    "research.strategy",
    "forward.observe",
    "forward.evaluate",
    "forward.stats",
    "forward.export",
})

_ANALYSIS_TOOLS = ("strategy.evaluate", "backtest.run")


class ZhimskiQuantAgent:
    """In-process deterministic executor for strategy/backtesting tasks."""

    def __init__(self, tools: ToolRegistry) -> None:
        self._tools = tools
        self.definition = AgentDefinition(
            agent_id="zhimski-quant",
            name="Zhimski Quant",
            description=(
                "Deterministic trading-intelligence agent: technical analysis, "
                "strategy evaluation and backtesting through registered "
                "trading tools. Returns structured evidence, never canned prose."
            ),
            capabilities=[AgentCapability.STRATEGY, AgentCapability.BACKTESTING],
            version="1.0.0",
            metadata={
                "deterministic": True,
                "dispatch_shape": '{"tool": "<trading tool name>", "input": {...}}',
                "dispatch_tools": sorted(ZHIMSKI_TOOLS),
            },
        )

    def execute(self, task_input: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        with bind_session(ctx.db):
            return self._execute(task_input, ctx)

    def _execute(self, task_input: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        tool = task_input.get("tool")
        payload = task_input.get("input")
        if not isinstance(tool, str) or not isinstance(payload, dict):
            raise InvalidInputError(
                "task input must be {'tool': <name>, 'input': {...}}; got: "
                f"tool={tool!r}, input={type(payload).__name__}"
            )
        if tool not in ZHIMSKI_TOOLS:
            raise InvalidInputError(
                f"tool {tool!r} is not a zhimski trading tool",
                details={"available": sorted(ZHIMSKI_TOOLS)},
            )
        result = self._tools.invoke(tool, payload, ctx)
        if tool in _ANALYSIS_TOOLS:
            ctx.bus.publish_new(
                EventName.ANALYSIS_COMPLETED,
                producer="agent:zhimski-quant",
                correlation_id=ctx.trace_id,
                causation_id=ctx.mission_id,
                actor_user_id=ctx.user_id,
                payload={"tool": tool, "deterministic": True},
            )
        return result
