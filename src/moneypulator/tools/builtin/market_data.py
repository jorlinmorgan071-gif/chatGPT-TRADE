"""Market data tools.

The platform NEVER fabricates market data. Without a configured provider
these tools are registered (so the contract is visible and testable) but
report ``unconfigured`` and refuse to execute. When a provider is configured
but no driver is installed, the status is ``unavailable`` - still no fake
data. Eurelia's integration work replaces the driver seam in this module.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ...config import Settings
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus


class MarketQuoteInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)


class MarketCandlesInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)
    timeframe: str = Field(default="1h", max_length=8)
    limit: int = Field(default=100, ge=1, le=1000)


class _MarketDataBase(Tool[BaseModel]):
    """Shared availability logic for market data tools."""

    external = True
    timeout_seconds = 10.0
    required_permissions = frozenset({Permission.MARKET_READ})

    def __init__(self, settings: Settings) -> None:
        self._bound_settings = settings

    def status(self) -> ToolStatus:
        settings = self._bound_settings
        if not settings.market_data_provider or not settings.market_data_api_key:
            return ToolStatus.UNCONFIGURED
        # A provider is configured, but no production driver exists yet in the
        # platform foundation. Honest state: unavailable, never fake success.
        return ToolStatus.UNAVAILABLE

    def invoke(self, payload: BaseModel, ctx: ToolContext) -> dict[str, Any]:
        # Registry refuses non-operational tools before reaching here; this
        # guard exists for direct (non-registry) misuse of the tool object.
        raise AssertionError(  # pragma: no cover - defensive only
            "market data tools must be invoked through the tool registry, "
            "which enforces their availability status"
        )


class MarketQuoteTool(_MarketDataBase):
    name = "market.quote"
    description = "Latest quote for an instrument. Requires a configured market-data provider."
    input_model = MarketQuoteInput


class MarketCandlesTool(_MarketDataBase):
    name = "market.candles"
    description = "Historical OHLCV candles. Requires a configured market-data provider."
    input_model = MarketCandlesInput
