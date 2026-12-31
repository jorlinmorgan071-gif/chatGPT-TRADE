"""Built-in tools.

All built-ins implement real, verifiable behaviour. Tools whose external
dependencies are not configured report an honest non-operational status and
are never executed with fake data.
"""

from __future__ import annotations

from ...config import Settings
from ..registry import ToolRegistry
from .calculator import CalculatorTool
from .clock import ClockTool
from .market_data import MarketCandlesTool, MarketQuoteTool
from .memory_tools import MemoryNoteTool, MemoryRecallTool
from .trading import register_trading_tools


def register_builtin_tools(registry: ToolRegistry, settings: Settings) -> None:
    registry.register(CalculatorTool())
    registry.register(ClockTool())
    registry.register(MemoryRecallTool())
    registry.register(MemoryNoteTool())
    registry.register(MarketQuoteTool(settings))
    registry.register(MarketCandlesTool(settings))
    register_trading_tools(registry, settings)
