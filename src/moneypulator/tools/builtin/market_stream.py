"""Market stream tools: subscription management for the WebSocket layer.

The genuine streaming surface (Binance WS only). Subscribing starts the
stream manager lazily; every subscription, message, gap, backfill and
drop is observable via ``market.stream.status``. Polling surfaces never
claim streaming.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ...config import Settings
from ...market_data.contracts import Timeframe
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus

_MARKET_PERMISSIONS = frozenset({Permission.MARKET_READ})


class StreamSubscribeInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)
    #: None = bookTicker quote ticks; a timeframe = kline candle updates.
    timeframe: Timeframe | None = None


class StreamUnsubscribeInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)
    timeframe: Timeframe | None = None


class StreamStatusInput(BaseModel):
    pass


class MarketStreamSubscribeTool(Tool[StreamSubscribeInput]):
    name = "market.stream.subscribe"
    description = (
        "Subscribe to genuine WebSocket market updates from the configured "
        "provider (Binance public streams): bookTicker quote ticks "
        "(timeframe omitted) or kline candle updates (timeframe given). "
        "Observations persist with websocket provenance; the status tool "
        "shows gaps, backfills and backpressure. Requires provider "
        "streaming support (binance only)."
    )
    input_model = StreamSubscribeInput
    required_permissions = _MARKET_PERMISSIONS
    external = True
    timeout_seconds = 10.0

    def __init__(self, settings: Settings, manager: Any) -> None:
        self._settings = settings
        self._manager = manager

    def status(self) -> ToolStatus:
        # Subscribing is available only when the configured provider both
        # is operational AND genuinely supports streaming (binance).
        provider = self._settings.market_data_provider.strip().lower()
        if not provider:
            return ToolStatus.UNCONFIGURED
        if provider != "binance":
            return ToolStatus.UNAVAILABLE
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: StreamSubscribeInput, ctx: ToolContext) -> dict[str, Any]:
        view = self._manager.subscribe(payload.instrument.strip().upper(), payload.timeframe)
        view["streaming"] = True
        view["transport"] = "websocket"
        return view


class MarketStreamUnsubscribeTool(Tool[StreamUnsubscribeInput]):
    name = "market.stream.unsubscribe"
    description = (
        "Release one held reference to a stream subscription (every "
        "subscribe call holds one). The stream only tears down - and the "
        "manager only idles to a stop - when its last holder leaves."
    )
    input_model = StreamUnsubscribeInput
    required_permissions = _MARKET_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self, settings: Settings, manager: Any) -> None:
        self._settings = settings
        self._manager = manager

    def status(self) -> ToolStatus:
        provider = self._settings.market_data_provider.strip().lower()
        if not provider:
            return ToolStatus.UNCONFIGURED
        if provider != "binance":
            return ToolStatus.UNAVAILABLE
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: StreamUnsubscribeInput, ctx: ToolContext) -> dict[str, Any]:
        view = self._manager.unsubscribe(payload.instrument.strip().upper(), payload.timeframe)
        view["transport"] = "websocket"
        return view


class MarketStreamStatusTool(Tool[StreamStatusInput]):
    name = "market.stream.status"
    description = (
        "Honest stream-manager status: connected/transport, subscriptions, "
        "messages, sequence gaps, REST backfills, backpressure drops and "
        "the last error. A queued/running subscription is NOT proof of "
        "receiving data - last_message_at is."
    )
    input_model = StreamStatusInput
    required_permissions = _MARKET_PERMISSIONS
    external = False
    timeout_seconds = None

    def __init__(self, settings: Settings, manager: Any) -> None:
        self._settings = settings
        self._manager = manager

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL  # reporting the truth always works

    def invoke(self, payload: StreamStatusInput, ctx: ToolContext) -> dict[str, Any]:
        result = self._manager.status()
        provider = self._settings.market_data_provider.strip().lower()
        result["provider_supports_streaming"] = provider == "binance"
        if provider == "binance":
            result["note"] = (
                "genuine WebSocket streaming (binance public streams); REST "
                "surfaces are polling and are never called streaming"
            )
        elif provider == "oanda":
            result["note"] = (
                "oanda documents a streaming pricing endpoint, but this "
                "adapter ships REST polling only (Mission 05) and no "
                "practice credentials exist to verify a stream - honest "
                "unavailable, never a fake stream"
            )
        else:
            result["note"] = (
                "the configured provider does not support streaming; "
                f"provider {provider or 'unconfigured'!r} is REST polling only"
            )
        return result
