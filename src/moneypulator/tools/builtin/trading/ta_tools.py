"""Technical-analysis tools over caller-supplied candles.

All computations use CLOSED candles only (an incomplete last candle is
excluded and reported). Indicators are causal: values at index i use data
up to i only. No tool fetches market data - candles arrive from the caller
(the Eurelia market-data seam once configured); nothing is fabricated.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....security.permissions import Permission
from ....trading.ta import indicators
from ....trading.ta.fibonacci import FibonacciAnchors, auto_anchors, fibonacci_levels
from ....trading.ta.ohlcv import Candle, CandleSeries, validate_candles
from ....trading.ta.structure import market_structure
from ...types import Tool, ToolContext, ToolStatus
from .common import closed_candles, evaluated_at, series_from, window_payload


def _envelope(payload: Any, series: CandleSeries) -> dict[str, Any]:
    return {
        "symbol": getattr(payload, "symbol", None),
        "timeframe": getattr(payload, "timeframe", "unspecified"),
        "window": window_payload(series),
        "evaluated_at": evaluated_at(),
        "source": "caller-supplied candles (no provider configured)",
    }


def _closes(payload: Any) -> tuple[list[float], CandleSeries]:
    series = series_from(payload.candles)
    return [c.close for c in closed_candles(series)], series


class SeriesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candles: list[Candle] = Field(min_length=2, max_length=2000)
    symbol: str | None = Field(default=None, max_length=32)
    timeframe: str = Field(default="unspecified", max_length=16)


class IndicatorInput(SeriesInput):
    period: int = Field(default=14, ge=2, le=500)


class SmaTool(Tool[IndicatorInput]):
    name = "ta.sma"
    description = (
        "Simple moving average over closes; warmup positions are null. "
        "Causal - no future-candle leakage."
    )
    input_model = IndicatorInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: IndicatorInput, ctx: ToolContext) -> dict[str, Any]:
        closes, series = _closes(payload)
        values = indicators.sma(closes, payload.period)
        return _envelope(payload, series) | {
            "values": values,
            "last": values[-1],
            "parameters": {"period": payload.period},
            "definition": "arithmetic mean of the trailing period",
        }


class EmaTool(Tool[IndicatorInput]):
    name = "ta.ema"
    description = (
        "Exponential moving average, seeded with the SMA of the first window "
        "(standard). Causal."
    )
    input_model = IndicatorInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: IndicatorInput, ctx: ToolContext) -> dict[str, Any]:
        closes, series = _closes(payload)
        values = indicators.ema(closes, payload.period)
        return _envelope(payload, series) | {
            "values": values,
            "last": values[-1],
            "parameters": {"period": payload.period},
            "definition": "SMA-seeded EMA, alpha = 2/(period+1)",
        }


class RsiTool(Tool[IndicatorInput]):
    name = "ta.rsi"
    description = "Relative Strength Index with Wilder smoothing. Causal."
    input_model = IndicatorInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: IndicatorInput, ctx: ToolContext) -> dict[str, Any]:
        closes, series = _closes(payload)
        values = indicators.rsi(closes, payload.period)
        return _envelope(payload, series) | {
            "values": values,
            "last": values[-1],
            "parameters": {"period": payload.period},
            "definition": "Wilder smoothing; flat window reports 50 by convention",
        }


class MacdInput(SeriesInput):
    fast: int = Field(default=12, ge=1, le=500)
    slow: int = Field(default=26, ge=2, le=500)
    signal_period: int = Field(default=9, ge=1, le=500)


class MacdTool(Tool[MacdInput]):
    name = "ta.macd"
    description = "MACD (EMA fast - EMA slow) with signal line and histogram."
    input_model = MacdInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: MacdInput, ctx: ToolContext) -> dict[str, Any]:
        closes, series = _closes(payload)
        result = indicators.macd(closes, fast=payload.fast, slow=payload.slow,
                                 signal_period=payload.signal_period)
        return _envelope(payload, series) | {
            "macd": result.macd,
            "signal": result.signal,
            "histogram": result.histogram,
            "last_macd": result.macd[-1],
            "last_signal": result.signal[-1],
            "parameters": {"fast": payload.fast, "slow": payload.slow,
                           "signal": payload.signal_period},
            "definition": "SMA-seeded EMAs; histogram = macd - signal",
        }


class BollingerInput(SeriesInput):
    period: int = Field(default=20, ge=2, le=500)
    std_devs: float = Field(default=2.0, gt=0, le=10)


class BollingerTool(Tool[BollingerInput]):
    name = "ta.bollinger"
    description = "Bollinger bands (population standard deviation, ddof=0)."
    input_model = BollingerInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: BollingerInput, ctx: ToolContext) -> dict[str, Any]:
        closes, series = _closes(payload)
        result = indicators.bollinger(closes, period=payload.period,
                                      std_devs=payload.std_devs)
        return _envelope(payload, series) | {
            "middle": result.middle,
            "upper": result.upper,
            "lower": result.lower,
            "last_middle": result.middle[-1],
            "last_upper": result.upper[-1],
            "last_lower": result.lower[-1],
            "parameters": {"period": payload.period, "std_devs": payload.std_devs},
            "definition": "middle = SMA, bands = middle +/- std_devs * population std",
        }


class AtrTool(Tool[IndicatorInput]):
    name = "ta.atr"
    description = (
        "Average True Range (Wilder smoothing, TR[0] = high - low). "
        "Requires OHLC candles, not just closes."
    )
    input_model = IndicatorInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: IndicatorInput, ctx: ToolContext) -> dict[str, Any]:
        series = series_from(payload.candles)
        candles = closed_candles(series)
        values = indicators.atr(candles, payload.period)
        return _envelope(payload, series) | {
            "values": values,
            "last": values[-1],
            "parameters": {"period": payload.period},
            "definition": "TR seed = SMA of first period TRs, then Wilder smoothing",
        }


class StructureInput(SeriesInput):
    higher_timeframe: list[Candle] | None = Field(default=None, max_length=2000)
    swing_strength: int = Field(default=2, ge=1, le=10)
    atr_period: int = Field(default=14, ge=2, le=100)


class StructureTool(Tool[StructureInput]):
    name = "ta.structure"
    description = (
        "Deterministic market structure. Inputs: validated candle series "
        "(>=20 closed candles; 65+ recommended), swing_strength "
        "(confirmation bars per side), optional higher_timeframe candles "
        "for multi-timeframe agreement. Units: prices/levels in quote "
        "units; indexes are bar positions. Supported assets: any "
        "(structure is asset-agnostic); timeframes: any single timeframe "
        "per call - multi-timeframe context via the higher_timeframe "
        "input. Assumptions: swings confirm only within the prefix "
        "(strictly interior confirmation, no look-ahead); an incomplete "
        "last candle is excluded from every computation. Errors: 422 "
        "below the minimum closed-candle count, invalid candles, "
        "malformed higher-timeframe series. Outputs carry parameters, "
        "limitations and invalidation conditions explicitly."
    )
    input_model = StructureInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: StructureInput, ctx: ToolContext) -> dict[str, Any]:
        series = series_from(payload.candles)
        htf = None
        if payload.higher_timeframe is not None:
            htf_series = validate_candles(payload.higher_timeframe, minimum=5)
            htf = closed_candles(htf_series)
        result = market_structure(
            series,
            swing_strength=payload.swing_strength,
            atr_period=payload.atr_period,
            higher_timeframe=htf,
        )
        envelope = {
            "symbol": payload.symbol,
            "timeframe": payload.timeframe,
            "evaluated_at": evaluated_at(),
            "source": "caller-supplied candles (no provider configured)",
        }
        return envelope | result


class FibonacciInput(SeriesInput):
    anchor_high: float | None = Field(default=None, gt=0)
    anchor_low: float | None = Field(default=None, gt=0)
    direction: str | None = Field(default=None, pattern="^(up|down)$")


class FibonacciTool(Tool[FibonacciInput]):
    name = "ta.fibonacci"
    description = (
        "Fibonacci retracement/extensions from golden-ratio constants. "
        "Auto-anchors to the latest confirmed swings unless explicit anchors "
        "are given; levels are hypothesis-generating references, not measured "
        "supply/demand facts."
    )
    input_model = FibonacciInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: FibonacciInput, ctx: ToolContext) -> dict[str, Any]:
        series = series_from(payload.candles, minimum=10)
        if payload.anchor_high is not None and payload.anchor_low is not None:
            anchors = FibonacciAnchors(
                direction=payload.direction or "up",
                low_price=payload.anchor_low,
                high_price=payload.anchor_high,
                low_index=-1,
                high_index=-1,
                auto=False,
            )
        else:
            anchors = auto_anchors(closed_candles(series))
        result = fibonacci_levels(anchors)
        return _envelope(payload, series) | result


class OhlcvTool(Tool[SeriesInput]):
    name = "ta.ohlcv"
    description = (
        "Validate an OHLCV candle series before any analysis. Inputs: "
        "candles with opened_at (ISO timestamps, strictly ascending, "
        "naive-UTC convention) and open/high/low/close (>0) + optional "
        "volume (>=0); complete=False only allowed on the LAST candle. "
        "Units: prices in the instrument's quote units; timestamps in "
        "UTC. Supported assets/timeframes: any - validation is "
        "asset-agnostic; timeframe-agnostic spacing checks are reported "
        "as issues, never assumed. Assumptions: caller-supplied data is "
        "checked, never trusted. Errors: 422 for duplicate/out-of-order "
        "timestamps, OHLC violations (high<low, body outside high/low), "
        "non-positive prices, incomplete candles outside the last "
        "position; quality issues (missing/zero volume, irregular "
        "spacing, incomplete last) are REPORTED, not fatal."
    )
    input_model = SeriesInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: SeriesInput, ctx: ToolContext) -> dict[str, Any]:
        series = series_from(payload.candles)
        return {
            "symbol": payload.symbol,
            "timeframe": payload.timeframe,
            "valid": True,
            "summary": series.summary(),
            "usable_closed_candles": series.usable_count,
            "volume_valid": series.volume_valid,
            "evaluated_at": evaluated_at(),
        }
