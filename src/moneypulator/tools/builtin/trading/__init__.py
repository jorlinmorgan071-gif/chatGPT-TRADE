"""Zhimski trading-intelligence tools: registration entry point."""

from __future__ import annotations

from ....config import Settings
from ...registry import ToolRegistry
from .math_tools import (
    KellyTool,
    MonteCarloTool,
    PipsTool,
    RiskSizingTool,
    StatsTool,
    TradeMathTool,
)
from .strategy_tools import (
    BacktestRunTool,
    StrategyEvaluateTool,
    StrategyListTool,
    StrategyRegisterTool,
)
from .ta_tools import (
    AtrTool,
    BollingerTool,
    EmaTool,
    FibonacciTool,
    MacdTool,
    OhlcvTool,
    RsiTool,
    SmaTool,
    StructureTool,
)


def register_trading_tools(registry: ToolRegistry, settings: Settings) -> None:
    """Register the Zhimski toolset (deterministic, honest statuses)."""
    for tool in (
        PipsTool(),
        TradeMathTool(),
        StatsTool(),
        MonteCarloTool(),
        KellyTool(),
        RiskSizingTool(),
        OhlcvTool(),
        SmaTool(),
        EmaTool(),
        RsiTool(),
        MacdTool(),
        BollingerTool(),
        AtrTool(),
        StructureTool(),
        FibonacciTool(),
        StrategyListTool(),
        StrategyEvaluateTool(),
        StrategyRegisterTool(),
        BacktestRunTool(),
    ):
        registry.register(tool)
