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
from .demo_trading import (
    DemoAccountCreateTool,
    DemoAccountListTool,
    DemoOrderCancelTool,
    DemoOrdersListTool,
    DemoOrderStatusTool,
    DemoOrderSubmitTool,
    DemoPositionsListTool,
    RiskEmergencyStopTool,
    RiskLimitsGetTool,
    RiskLimitsSetTool,
)
from .market_data import (
    MarketCandlesTool,
    MarketHealthTool,
    MarketObservationsTool,
    MarketQuoteTool,
)
from .market_stream import (
    MarketStreamStatusTool,
    MarketStreamSubscribeTool,
    MarketStreamUnsubscribeTool,
)
from .memory_tools import MemoryNoteTool, MemoryRecallTool
from .missions_alerts import (
    AlertRuleSetTool,
    AlertRulesListTool,
    AlertsEvaluateTool,
    DemoMissionCancelTool,
    DemoMissionCreateTool,
    DemoMissionGetTool,
    DemoMissionListTool,
    DemoMissionPauseTool,
    DemoMissionPerformanceTool,
    DemoMissionResumeTool,
    DemoMissionStartTool,
    DemoMissionTickTool,
)
from .trading import register_trading_tools


def register_builtin_tools(
    registry: ToolRegistry, settings: Settings, *, market_stream: object = None
) -> None:
    market_service = MarketDataService(settings)
    registry.register(CalculatorTool())
    registry.register(ClockTool())
    registry.register(MemoryRecallTool())
    registry.register(MemoryNoteTool())
    register_trading_tools(registry, settings)
    registry.register(MarketQuoteTool(market_service))
    registry.register(MarketCandlesTool(market_service))
    registry.register(MarketHealthTool(market_service, market_stream))
    registry.register(MarketObservationsTool(settings))
    registry.register(MarketStreamSubscribeTool(settings, market_stream))
    registry.register(MarketStreamUnsubscribeTool(settings, market_stream))
    registry.register(MarketStreamStatusTool(settings, market_stream))
    registry.register(DemoAccountCreateTool(settings))
    registry.register(DemoAccountListTool(settings))
    registry.register(DemoOrderSubmitTool(settings, market_service))
    registry.register(DemoOrderStatusTool(settings))
    registry.register(DemoOrderCancelTool(settings))
    registry.register(DemoOrdersListTool())
    registry.register(DemoPositionsListTool())
    registry.register(RiskLimitsGetTool())
    registry.register(RiskLimitsSetTool())
    registry.register(RiskEmergencyStopTool())
    registry.register(DemoMissionCreateTool(settings))
    registry.register(DemoMissionGetTool(settings))
    registry.register(DemoMissionListTool(settings))
    registry.register(DemoMissionPauseTool(settings))
    registry.register(DemoMissionResumeTool(settings))
    registry.register(DemoMissionStartTool(settings))
    registry.register(DemoMissionPerformanceTool(settings))
    registry.register(DemoMissionCancelTool(settings))
    registry.register(DemoMissionTickTool(settings, market_service))
    registry.register(AlertRuleSetTool())
    registry.register(AlertRulesListTool())
    registry.register(AlertsEvaluateTool())
