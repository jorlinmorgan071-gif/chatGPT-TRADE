"""Built-in agents.

These are deterministic service executors - NOT fake AI. Each built-in wraps a
real, tested tool behind an agent identity so the orchestration engine can
route capability-based tasks today, and future intelligent agents can replace
them without touching the engine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..tools.types import ToolContext
from .types import AgentCapability, AgentDefinition
from .zhimski import ZhimskiQuantAgent

if TYPE_CHECKING:
    from ..tools.registry import ToolRegistry


class ToolBackedAgent:
    """Executes tasks by invoking a single registered tool."""

    def __init__(self, definition: AgentDefinition, tool_name: str, tools: ToolRegistry) -> None:
        self.definition = definition
        self.tool_name = tool_name
        self._tools = tools

    def execute(self, task_input: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        return self._tools.invoke(self.tool_name, task_input, ctx)


class AnalystAgent(ToolBackedAgent):
    """Quantitative analyst: evaluates arithmetic/technical expressions."""

    def __init__(self, tools: ToolRegistry) -> None:
        super().__init__(
            definition=AgentDefinition(
                agent_id="analyst",
                name="Analyst",
                description=(
                    "Deterministic quantitative agent. Evaluates arithmetic "
                    "expressions and technical calculations via the math.evaluate tool."
                ),
                capabilities=[AgentCapability.MATH],
                version="1.0.0",
                metadata={"deterministic": True},
            ),
            tool_name="math.evaluate",
            tools=tools,
        )


class ArchivistAgent(ToolBackedAgent):
    """Memory specialist: recalls the user's stored knowledge."""

    def __init__(self, tools: ToolRegistry) -> None:
        super().__init__(
            definition=AgentDefinition(
                agent_id="archivist",
                name="Archivist",
                description=(
                    "Deterministic memory agent. Searches the calling user's "
                    "long-term memories via the memory.recall tool."
                ),
                capabilities=[AgentCapability.MEMORY],
                version="1.0.0",
                metadata={"deterministic": True},
            ),
            tool_name="memory.recall",
            tools=tools,
        )


class MarketWatcherAgent(ToolBackedAgent):
    """Market-data executor (Eurelia): fetches a live, validated quote.

    Honest like every built-in: when no provider is configured the wrapped
    market.quote tool refuses (503 tool_unconfigured) and the task fails
    with that recorded evidence — never with fabricated prices."""

    def __init__(self, tools: ToolRegistry) -> None:
        super().__init__(
            definition=AgentDefinition(
                agent_id="market-watcher",
                name="Market Watcher",
                description=(
                    "Deterministic market-data agent. Fetches the latest "
                    "validated provider quote via the market.quote tool."
                ),
                capabilities=[AgentCapability.MARKET_DATA],
                version="1.0.0",
                metadata={"deterministic": True},
            ),
            tool_name="market.quote",
            tools=tools,
        )


class MissionRunnerAgent:
    """Eurelia mission executor: advances demo missions through the worker.

    Dispatches ``{"tool": "demo.mission.tick", "input": {...}}`` to the
    tool registry — the full platform pipeline (validation, permissions,
    recording, events) applies. The whitelist is closed."""

    def __init__(self, tools: ToolRegistry) -> None:
        self._tools = tools
        self.definition = AgentDefinition(
            agent_id="mission-runner",
            name="Mission Runner",
            description=(
                "Deterministic demo-mission executor: advances persistent "
                "missions (market data -> strategy -> risk -> SIMULATED "
                "paper execution) via the demo.mission.tick tool."
            ),
            capabilities=[AgentCapability.TRADING],
            version="1.0.0",
            metadata={
                "deterministic": True,
                "dispatch_shape": '{"tool": "demo.mission.tick", "input": {...}}',
                "dispatch_tools": ["demo.mission.tick"],
            },
        )

    def execute(self, task_input: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        from ..errors import InvalidInputError
        from ..events.ambient import bind_session

        tool = task_input.get("tool")
        payload = task_input.get("input")
        if tool != "demo.mission.tick" or not isinstance(payload, dict):
            raise InvalidInputError(
                "mission-runner tasks must be "
                "{'tool': 'demo.mission.tick', 'input': {...}}"
            )
        with bind_session(ctx.db):
            return self._tools.invoke(tool, payload, ctx)


def register_builtin_agents(registry, tools: ToolRegistry) -> None:
    """Register the built-in executors. Idempotent per process."""
    analyst = AnalystAgent(tools)
    registry.register(analyst.definition, client=analyst, builtin=True)
    archivist = ArchivistAgent(tools)
    registry.register(archivist.definition, client=archivist, builtin=True)
    zhimski = ZhimskiQuantAgent(tools)
    registry.register(zhimski.definition, client=zhimski, builtin=True)
    market_watcher = MarketWatcherAgent(tools)
    registry.register(market_watcher.definition, client=market_watcher, builtin=True)
    mission_runner = MissionRunnerAgent(tools)
    registry.register(mission_runner.definition, client=mission_runner, builtin=True)
