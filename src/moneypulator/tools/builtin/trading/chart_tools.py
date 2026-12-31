"""Chart-intelligence tools (Zhimski, Mission 04 - section 4).

- ``chart.parse`` (always operational): typed contract + deterministic
  extraction from caller-supplied OCR text / structured estimates, optional
  match against PERSISTED market observations, optional structure HYPOTHESIS
  over confirmed estimates.
- ``chart.analyze`` (image in): validates the image, runs OCR through the
  optional pytesseract/tesseract seam and feeds the same pipeline. When the
  OCR engine is absent the tool is honestly UNCONFIGURED - exactly the
  market-data-provider seam pattern.

Neither tool contains or produces executable order fields; screenshots
never trigger trades.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ....errors import InvalidInputError
from ....security.permissions import Permission
from ....trading.chart_intelligence import (
    CandleEstimate,
    ChartIntake,
    ImageInfo,
    _ocr_engine_available,
    analyze_chart,
    decode_image_payload,
    match_market_data,
    ocr_image,
    structure_from_estimates,
    validate_image,
)
from ...types import Tool, ToolContext, ToolStatus
from .common import evaluated_at


class ChartParseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=64)
    captured_at: str | None = Field(default=None, max_length=40)
    ocr_text: str = Field(default="", max_length=100_000)
    declared_instrument: str | None = Field(default=None, max_length=32)
    declared_timeframe: str | None = Field(default=None, max_length=16)
    candles: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    image_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    match_market_data: bool = False
    run_structure: bool = False


class ChartParseTool(Tool[ChartParseInput]):
    name = "chart.parse"
    description = (
        "Typed chart-observation contract over caller-supplied OCR text and "
        "candle ESTIMATES: instrument/timeframe candidates, axis labels, "
        "chart type, indicators, drawings, broker-UI flags, ambiguity "
        "confirmation list, unreadable fields and explicit uncertainty. "
        "Optional deterministic match against PERSISTED market observations. "
        "Never executes trades; estimates never become authoritative data."
    )
    input_model = ChartParseInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: ChartParseInput, ctx: ToolContext) -> dict[str, Any]:
        intake = self._to_intake(payload)
        market_match = (
            match_market_data(ctx.db, intake) if payload.match_market_data else None
        )
        structure = structure_from_estimates(intake) if payload.run_structure else None
        observation = analyze_chart(
            intake, market_data_match=market_match,
            structure_hypothesis=structure,
        )
        observation["tool"] = "chart.parse"
        observation["evaluated_at"] = evaluated_at()
        return observation

    @staticmethod
    def _to_intake(payload: ChartParseInput) -> ChartIntake:
        from datetime import datetime

        captured = None
        if payload.captured_at:
            try:
                captured = datetime.fromisoformat(payload.captured_at)
            except ValueError as exc:
                raise InvalidInputError(
                    f"captured_at must be ISO format: {payload.captured_at!r}"
                ) from exc
        candles: list[CandleEstimate] = []
        for index, raw in enumerate(payload.candles):
            try:
                candles.append(CandleEstimate.model_validate(raw))
            except Exception as exc:
                raise InvalidInputError(
                    f"candle estimate {index} invalid: {exc}"
                ) from exc
        return ChartIntake(
            source=payload.source,
            captured_at=captured,
            ocr_text=payload.ocr_text,
            declared_instrument=payload.declared_instrument,
            declared_timeframe=payload.declared_timeframe,
            candles=candles,
            image_sha256=payload.image_sha256,
            match_market_data=payload.match_market_data,
            run_structure=payload.run_structure,
        )


class ChartAnalyzeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_base64: str = Field(min_length=8, max_length=6_000_000)
    source: str = Field(min_length=1, max_length=64)
    captured_at: str | None = Field(default=None, max_length=40)
    declared_instrument: str | None = Field(default=None, max_length=32)
    declared_timeframe: str | None = Field(default=None, max_length=16)
    candles: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    match_market_data: bool = False
    run_structure: bool = False


class ChartAnalyzeTool(Tool[ChartAnalyzeInput]):
    name = "chart.analyze"
    description = (
        "Analyze a chart SCREENSHOT (PNG/JPEG, base64): image validation, "
        "OCR extraction through the optional pytesseract/tesseract seam, "
        "candidate instrument/timeframe detection with an explicit "
        "needs-confirmation list when ambiguous, unreadable-field reporting, "
        "optional persisted-data match and structure HYPOTHESIS over "
        "confirmed estimates. Uncertainty is reported; screenshots never "
        "trigger trades and pixel-to-price mapping is never guessed."
    )
    input_model = ChartAnalyzeInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        available, _reason = _ocr_engine_available()
        return ToolStatus.OPERATIONAL if available else ToolStatus.UNCONFIGURED

    def invoke(self, payload: ChartAnalyzeInput, ctx: ToolContext) -> dict[str, Any]:
        image_bytes = decode_image_payload(payload.image_base64)
        image: ImageInfo = validate_image(image_bytes)   # validates + metadata
        ocr_text = ocr_image(image_bytes)
        parse_payload = ChartParseInput(
            source=payload.source,
            captured_at=payload.captured_at,
            ocr_text=ocr_text,
            declared_instrument=payload.declared_instrument,
            declared_timeframe=payload.declared_timeframe,
            candles=payload.candles,
            image_sha256=image.sha256,
            match_market_data=payload.match_market_data,
            run_structure=payload.run_structure,
        )
        intake = ChartParseTool._to_intake(parse_payload)
        market_match = (
            match_market_data(ctx.db, intake) if payload.match_market_data else None
        )
        structure = structure_from_estimates(intake) if payload.run_structure else None
        available, reason = _ocr_engine_available()
        observation = analyze_chart(
            intake, image=image, ocr_engine=reason,
            market_data_match=market_match, structure_hypothesis=structure,
        )
        observation["tool"] = "chart.analyze"
        observation["ocr"]["engine"] = "pytesseract + tesseract (system)"
        observation["evaluated_at"] = evaluated_at()
        return observation


def register_chart_tools(registry: Any) -> None:
    for tool in (ChartParseTool(), ChartAnalyzeTool()):
        registry.register(tool)
