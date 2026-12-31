"""Built-in tools.

All built-ins implement real, verifiable behaviour. Tools whose external
dependencies are not configured report an honest non-operational status and
are never executed with fake data.
"""

from __future__ import annotations

from ...config import Settings
from ...market_data.service import MarketDataService
from ..registry import ToolRegistry
from .calculator import CalculatorTool
from .clock import ClockTool
from .market_data import (
    MarketCandlesTool,
    MarketHealthTool,
    MarketObservationsTool,
    MarketQuoteTool,
)
from .memory_tools import MemoryNoteTool, MemoryRecallTool


def register_builtin_tools(registry: ToolRegistry, settings: Settings) -> None:
    market_service = MarketDataService(settings)
    registry.register(CalculatorTool())
    registry.register(ClockTool())
    registry.register(MemoryRecallTool())
    registry.register(MemoryNoteTool())
    registry.register(MarketQuoteTool(market_service))
    registry.register(MarketCandlesTool(market_service))
    registry.register(MarketHealthTool(market_service))
    registry.register(MarketObservationsTool(settings))
