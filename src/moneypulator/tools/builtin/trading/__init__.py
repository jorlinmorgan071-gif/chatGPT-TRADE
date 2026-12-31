"""Zhimski trading-intelligence tools: registration entry point."""

from __future__ import annotations

from ....config import Settings
from ....trading.missions import STRATEGY_ENGINES
from ....trading.strategy import adapter as strategy_adapter
from ...registry import ToolRegistry
from .chart_tools import (
    ChartAnalyzeTool,
    ChartParseTool,
)
from .dataset_tools import (
    DatasetCsvTool,
    DatasetXlsxTool,
    DocumentsVerifyTool,
)
from .forward_tools import (
    ForwardEvaluateTool,
    ForwardExportTool,
    ForwardObserveTool,
    ForwardStatsTool,
)
from .math_tools import (
    KellyTool,
    MonteCarloTool,
    PipsTool,
    RiskSizingTool,
    StatsTool,
    TradeMathTool,
)
from .portfolio_tools import PortfolioAnalyzeTool
from .research_tools import register_research_tools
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
        PortfolioAnalyzeTool(),
        ChartParseTool(),
        ChartAnalyzeTool(),
        DatasetCsvTool(),
        DatasetXlsxTool(),
        DocumentsVerifyTool(),
        ForwardObserveTool(),
        ForwardEvaluateTool(),
        ForwardStatsTool(),
        ForwardExportTool(),
    ):
        registry.register(tool)
    # Mission 05 section 1: the chart-research vertical slice consumes the
    # file-intelligence layer (file.image.analyze) through THIS registry at
    # runtime by tool name - the workflow tool holds the registry reference.
    register_research_tools(registry)
    # Production StrategyEngine for Eurelia's demo-mission seam. The hook is
    # documented in docs/trading-intelligence.md; wiring here means every
    # platform build (API server and mission worker alike) gets the engine.
    strategy_adapter.register_zhimski_strategy_engine(
        STRATEGY_ENGINES,
        session_factory=strategy_adapter.build_readonly_session_factory(
            settings.database_url
        ),
    )
