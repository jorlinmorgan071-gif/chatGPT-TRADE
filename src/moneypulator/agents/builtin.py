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
