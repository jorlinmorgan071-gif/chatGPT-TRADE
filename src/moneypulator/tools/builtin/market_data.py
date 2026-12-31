"""Market data tools.

These tools are the ONLY sanctioned path to external market data. They fetch
from the configured provider via the market-data service (honest statuses:
unconfigured / unavailable / degraded / operational), validate and persist
normalized observations, and emit MARKET_DATA_UPDATED events. The platform
never fabricates market data: provider failures surface as
``provider_failure`` errors and are recorded by the tool registry.

Output contracts (stable within /api/v1):

``market.quote`` ``{"instrument": "BTCUSDT"}``
→ ``{"instrument", "bid", "ask", "mid", "timestamp", "provider", "quality",
    "inserted"}`` (timestamp = provider-truthful UTC).

``market.candles`` ``{"instrument", "timeframe", "limit"}``
→ ``{"instrument", "timeframe", "provider", "candles": [...], freshness}``
with each candle ``{opened_at, open, high, low, close, volume, complete}``
— a developing candle is explicitly ``complete=false`` and never treated
as a final close.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from ...config import Settings
from ...events.contracts import EventName
from ...market_data.contracts import Timeframe
from ...market_data.persistence import (
    list_observations,
    observation_payload,
    persist_candles,
    persist_quote,
)
from ...market_data.service import MarketDataService
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus


class MarketQuoteInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)


class MarketCandlesInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)
    timeframe: Timeframe = Timeframe.H1
    limit: int = Field(default=100, ge=1, le=1000)


class MarketHealthInput(BaseModel):
    pass  # no parameters


class MarketObservationsInput(BaseModel):
    instrument: str | None = Field(default=None, max_length=32)
    timeframe: Timeframe | None = None
    kind: Literal["quote", "candle"] | None = None
    limit: int = Field(default=50, ge=1, le=500)
    offset: int = Field(default=0, ge=0, le=10000)


class MarketQuoteTool(Tool[MarketQuoteInput]):
    name = "market.quote"
    description = "Latest top-of-book quote from the configured provider."
    input_model = MarketQuoteInput
    required_permissions = frozenset({Permission.MARKET_READ})
    external = True
    timeout_seconds = 10.0

    def __init__(self, service: MarketDataService) -> None:
        self._service = service
        # Precise unconfigured/unavailable reasons (stable per config).
        self.status_hint = service.status_detail()

    def status(self) -> ToolStatus:
        return self._service.tool_status()

    def invoke(self, payload: MarketQuoteInput, ctx: ToolContext) -> dict[str, Any]:
        quote = self._service.fetch_quote(payload.instrument)
        inserted = persist_quote(ctx.db, quote)
        if inserted:
            self._service.enforce_retention(ctx.db)
        ctx.bus.publish_new(
            EventName.MARKET_DATA_UPDATED,
            producer="market-data",
            correlation_id=ctx.trace_id,
            actor_user_id=ctx.user_id,
            payload={
                "provider": quote.provider,
                "instrument": quote.instrument,
                "kind": "quote",
                "observed_at": quote.timestamp.isoformat(),
                "inserted": inserted,
            },
        )
        return {
            "instrument": quote.instrument,
            "bid": quote.bid,
            "ask": quote.ask,
            "mid": quote.mid,
            "spread": round(quote.ask - quote.bid, 10),
            "timestamp": quote.timestamp.isoformat(),
            "provider": quote.provider,
            "quality": str(quote.quality),
            "reference_rate": quote.reference_rate,
            "inserted": inserted,
        }


class MarketCandlesTool(Tool[MarketCandlesInput]):
    name = "market.candles"
    description = "Historical OHLCV candles from the configured provider."
    input_model = MarketCandlesInput
    required_permissions = frozenset({Permission.MARKET_READ})
    external = True
    timeout_seconds = 10.0

    def __init__(self, service: MarketDataService) -> None:
        self._service = service
        # Precise unconfigured/unavailable reasons (stable per config).
        self.status_hint = service.status_detail()

    def status(self) -> ToolStatus:
        return self._service.tool_status()

    def invoke(self, payload: MarketCandlesInput, ctx: ToolContext) -> dict[str, Any]:
        series = self._service.fetch_candles(
            payload.instrument, payload.timeframe, payload.limit
        )
        inserted, skipped = persist_candles(ctx.db, series)
        if inserted:
            self._service.enforce_retention(ctx.db)
        ctx.bus.publish_new(
            EventName.MARKET_DATA_UPDATED,
            producer="market-data",
            correlation_id=ctx.trace_id,
            actor_user_id=ctx.user_id,
            payload={
                "provider": series.provider,
                "instrument": series.instrument,
                "timeframe": series.timeframe.value,
                "kind": "candles",
                "count": len(series.candles),
                "latest_opened_at": series.candles[-1].opened_at.isoformat()
                if series.candles else None,
                "inserted": inserted,
            },
        )
        latest_complete = None
        if series.candles:
            latest_complete = series.candles[-1].complete
        return {
            "instrument": series.instrument,
            "timeframe": series.timeframe.value,
            "provider": series.provider,
            "candles": [
                {
                    "opened_at": candle.opened_at.isoformat(),
                    "open": candle.open,
                    "high": candle.high,
                    "low": candle.low,
                    "close": candle.close,
                    "volume": candle.volume,
                    "complete": candle.complete,
                }
                for candle in series.candles
            ],
            "freshness": {
                "count": len(series.candles),
                "inserted_count": inserted,
                "skipped_count": skipped,
                "latest_opened_at": series.candles[-1].opened_at.isoformat()
                if series.candles else None,
                "latest_complete": latest_complete,
            },
        }


class MarketHealthTool(Tool[MarketHealthInput]):
    name = "market.health"
    description = (
        "Honest market-data health: provider, last success, failures, "
        "circuit breaker, clock drift - plus the live STREAM layer "
        "metrics (connection state, last message, gaps, reconnects, "
        "backfills, queue/listener drops) when the stream manager runs."
    )
    input_model = MarketHealthInput
    required_permissions = frozenset({Permission.MARKET_READ})
    external = False
    timeout_seconds = None

    def __init__(self, service: MarketDataService, stream_manager: Any = None) -> None:
        self._service = service
        self._stream = stream_manager

    def status(self) -> ToolStatus:
        # Health reporting always works, including when nothing is configured:
        # reporting the truth is this tool's function.
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: MarketHealthInput, ctx: ToolContext) -> dict[str, Any]:
        health = self._service.health()
        health["detail"] = self._service.status_detail()
        # The provider surface is REST polling (never called a stream);
        # the stream layer - when present - reports its own honest state.
        health["polling_only"] = True
        if self._stream is not None:
            # The stream dashboard (Mission 05): connection status, last
            # tick, quote age, gaps, reconnects, backfills, queue drops,
            # listener backpressure and the last error - one honest view.
            health["stream"] = self._stream.status()
        return health


class MarketObservationsTool(Tool[MarketObservationsInput]):
    name = "market.observations"
    description = (
        "Newest-first persisted market observations for the platform "
        "(quotes and candles), with provider/instrument filters."
    )
    input_model = MarketObservationsInput
    required_permissions = frozenset({Permission.MARKET_READ})
    external = False
    timeout_seconds = None

    def __init__(self, settings: Settings) -> None:
        self._retention = settings.market_observations_retention

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL  # reads local persistence; never fabricates

    def invoke(self, payload: MarketObservationsInput, ctx: ToolContext) -> dict[str, Any]:
        rows = list_observations(
            ctx.db,
            instrument=payload.instrument,
            timeframe=payload.timeframe.value if payload.timeframe else None,
            kind=payload.kind,
            limit=payload.limit,
            offset=payload.offset,
        )
        observations = [observation_payload(row) for row in rows]
        return {
            "observations": observations,
            "count": len(observations),
            "limit": payload.limit,
            "offset": payload.offset,
            "retention_per_instrument": self._retention,
        }
