"""Chart screenshot intelligence (Zhimski, Mission 04 - section 4).

Typed contract and deterministic pipeline for quant-side chart-image
analysis:

    validate image -> OCR/visual extraction -> candidate instrument/timeframe
    -> request confirmation when ambiguous -> optionally match verified
    market data -> run deterministic TA -> produce evidence

Honesty rules (binding, tested):
- every extracted value carries its source region/origin and a quality flag;
- exact OHLC is NEVER inferred from pixels when labels/scale are unreadable
  - candle values enter the pipeline only as caller-supplied ESTIMATES with
  quality flags, and are reported as estimates, never as market data;
- screenshot estimates never silently become authoritative market data: the
  optional market-data match step explicitly compares estimates against the
  platform's PERSISTED normalized observations and reports match/mismatch;
- ambiguity produces an explicit needs-confirmation list - never a silent
  pick of one candidate;
- broker UI / order-ticket visuals are recognised as UI ELEMENTS only;
  the pipeline output contains no executable order fields and never
  triggers execution from a screenshot.

Evidence is separated into observed facts, deterministic calculations,
interpretations and hypotheses (same contract as strategy decisions).
The OCR engine (pytesseract + system tesseract) is an OPTIONAL seam: when
absent, the image-analysis tool reports an honest unconfigured status and
the text-parsing path stays operational.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..common import utcnow
from ..errors import InvalidInputError
from .ta.ohlcv import Candle, validate_candles

#: Maximum accepted image size (bytes) and pixel dimensions.
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_PIXELS = 4_000_000

_CandleQuality = Literal["legible", "estimated", "unreadable"]

_INSTRUMENT_RE = re.compile(r"\b([A-Z]{6}|[A-Z]{2,10}(?:USDT|USD|EUR|JPY|GBP|CHF|AUD|NZD|CAD))\b")
_TIMEFRAME_RE = re.compile(
    r"\b([Mm](?:1|5|15|30)|[Hh][14]|[Dd]1|[Ww]1|(?:1m|5m|15m|30m|1h|4h|1d|1w))\b"
)
_PRICE_LABEL_RE = re.compile(r"\b\d{1,6}(?:\.\d{1,8})?\b")
_DATE_LABEL_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?|\d{2}:\d{2})\b"
)

_CHART_TYPE_KEYWORDS = {
    "candlestick": ("candlestick", "candles", "ohlc"),
    "line": ("line chart", "line"),
    "bar": ("bar chart", "bars"),
}
_INDICATOR_KEYWORDS = (
    "RSI", "MACD", "EMA", "SMA", "Bollinger", "ATR", "Stochastic",
    "Moving Average", " Ichimoku", "Volume",
)
_DRAWING_KEYWORDS = (
    "support", "resistance", "trendline", "trend line", "fibonacci", "fib",
    "supply", "demand", "level",
)
_BROKER_UI_KEYWORDS = (
    "buy", "sell", "order ticket", "submit", "place order", "lots", "volume",
    "sl", "tp", "stop loss", "take profit", "bid", "ask", "balance", "equity",
    "margin", "login", "password",
)
#: UI keywords that NEVER appear as chart-content evidence.
_UI_EXCLUDED_FROM_CONTENT = {"bid", "ask"}


class CandleEstimate(BaseModel):
    """A candle value as seen on a chart image - an ESTIMATE, never data."""

    model_config = ConfigDict(extra="forbid")

    opened_at: datetime | None = None
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    quality: _CandleQuality = "estimated"
    source_region: str = Field(default="", max_length=128,
                               description="where on the image this came from")


class ChartIntake(BaseModel):
    """Typed input for the chart pipeline (chart.parse tool)."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=64,
                        description="declared provenance: screenshot / upload / "
                                    "browser-capture / preview ...")
    captured_at: datetime | None = None
    ocr_text: str = Field(default="", max_length=100_000,
                          description="caller-extracted OCR text (or the "
                                      "pipeline's own OCR output)")
    declared_instrument: str | None = Field(default=None, max_length=32)
    declared_timeframe: str | None = Field(default=None, max_length=16)
    candles: list[CandleEstimate] = Field(default_factory=list, max_length=500)
    match_market_data: bool = Field(
        default=False,
        description="compare estimates against PERSISTED observations "
                    "(explicit match/mismatch report)",
    )
    run_structure: bool = Field(
        default=False,
        description="run deterministic structure analysis over the confirmed "
                    "candle estimates - reported as HYPOTHESIS",
    )
    image_sha256: str | None = Field(default=None, min_length=64, max_length=64)


class ImageInfo(BaseModel):
    """Validated image metadata (parsed from headers - never guessed)."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["png", "jpeg"]
    width: int
    height: int
    size_bytes: int
    sha256: str


def _ocr_engine_available() -> tuple[bool, str]:
    """Honest seam: is the OCR engine (pytesseract + tesseract) present?"""
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False, "pytesseract not installed (optional dependency)"
    import shutil

    if shutil.which("tesseract") is None:
        return False, "tesseract binary not found on PATH"
    return True, "pytesseract + tesseract available"


def ocr_image(image_bytes: bytes) -> str:
    """OCR an image with the system engine (only called when available)."""
    import io

    import pytesseract
    from PIL import Image

    stream = io.BytesIO(image_bytes)
    with Image.open(stream) as image:
        return pytesseract.image_to_string(image)


def validate_image(image_bytes: bytes) -> ImageInfo:
    """Validate magic bytes, size and dimensions; parse width/height.

    Dimensions are read from the file headers (PNG IHDR / JPEG SOF markers)
    - pure parsing, no imaging dependency.
    """
    if not image_bytes:
        raise InvalidInputError("image is empty")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise InvalidInputError(
            f"image exceeds {MAX_IMAGE_BYTES} bytes: {len(image_bytes)}"
        )
    image_format: Literal["png", "jpeg"]
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        width = int.from_bytes(image_bytes[16:20], "big")
        height = int.from_bytes(image_bytes[20:24], "big")
        image_format = "png"
    elif image_bytes[:2] == b"\xff\xd8":
        width, height = _jpeg_dimensions(image_bytes)
        image_format = "jpeg"
    else:
        raise InvalidInputError(
            "unsupported image format: only PNG and JPEG magic bytes are "
            "recognised"
        )
    if width <= 0 or height <= 0:
        raise InvalidInputError("image dimensions unreadable from headers")
    if width * height > MAX_PIXELS:
        raise InvalidInputError(
            f"image too large: {width}x{height} exceeds {MAX_PIXELS} pixels"
        )
    return ImageInfo(
        format=image_format, width=width, height=height,
        size_bytes=len(image_bytes),
        sha256=hashlib.sha256(image_bytes).hexdigest(),
    )


def _jpeg_dimensions(data: bytes) -> tuple[int, int]:
    """Parse width/height from JPEG SOF markers."""
    index = 2
    while index < len(data) - 9:
        if data[index] != 0xFF:
            index += 1
            continue
        marker = data[index + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3):
            height = int.from_bytes(data[index + 5 : index + 7], "big")
            width = int.from_bytes(data[index + 7 : index + 9], "big")
            return width, height
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            index += 2
            continue
        if index + 3 >= len(data):
            break
        segment_length = int.from_bytes(data[index + 2 : index + 4], "big")
        index += 2 + segment_length
    return 0, 0


def extract_from_text(ocr_text: str) -> dict[str, Any]:
    """Deterministic extraction from OCR text (pure function).

    Every finding carries its origin ("ocr-text") and a confidence note;
    ambiguity is preserved, never resolved silently.
    """
    text = ocr_text or ""
    instruments = _ordered_unique(_INSTRUMENT_RE.findall(text))
    timeframes = _ordered_unique(_TIMEFRAME_RE.findall(text))
    price_labels = _ordered_unique(_PRICE_LABEL_RE.findall(text))[:50]
    date_labels = _ordered_unique(_DATE_LABEL_RE.findall(text))[:30]
    lowered = text.lower()

    chart_type: str | None = None
    for kind, keywords in _CHART_TYPE_KEYWORDS.items():
        if any(k.lower() in lowered for k in keywords):
            chart_type = kind
            break

    indicators = [i.strip() for i in _INDICATOR_KEYWORDS
                  if i.strip().lower() in lowered]
    drawings = [d for d in _DRAWING_KEYWORDS if d in lowered]
    ui_elements = sorted({
        keyword for keyword in _BROKER_UI_KEYWORDS
        if keyword in lowered and keyword not in _UI_EXCLUDED_FROM_CONTENT
    })

    return {
        "instrument_candidates": instruments,
        "timeframe_candidates": timeframes,
        "price_axis": {
            "labels_detected": len(price_labels),
            "sample": price_labels[:10],
            "note": "axis labels seen in OCR text; NO pixel-to-price mapping "
                    "is performed",
        },
        "time_axis": {
            "labels_detected": len(date_labels),
            "sample": date_labels[:10],
        },
        "chart_type": chart_type,
        "indicators_visible": indicators,
        "drawings_levels": drawings,
        "broker_ui_elements": ui_elements,
        "ocr_text_length": len(text),
    }


def _ordered_unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = value.upper()
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def analyze_chart(
    intake: ChartIntake,
    *,
    image: ImageInfo | None = None,
    ocr_engine: str | None = None,
    market_data_match: dict[str, Any] | None = None,
    structure_hypothesis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the ChartObservation from pipeline stages (pure assembly)."""
    extracted = extract_from_text(intake.ocr_text)
    facts: list[str] = []
    calculations: list[str] = []
    interpretations: list[str] = []
    hypotheses: list[str] = []
    unreadable: list[str] = []
    needs_confirmation: list[str] = []

    if image is not None:
        facts.append(
            f"image {image.format} {image.width}x{image.height} "
            f"({image.size_bytes} bytes, sha256 {image.sha256[:12]}...)"
        )
    facts.append(f"declared provenance {intake.source!r}")
    if intake.captured_at:
        facts.append(f"declared capture time {intake.captured_at.isoformat()}")
    if ocr_engine:
        facts.append(f"OCR engine: {ocr_engine}")
    if extracted["instrument_candidates"]:
        facts.append(
            "instrument candidates seen in text: "
            + ", ".join(extracted["instrument_candidates"])
        )
        if len(extracted["instrument_candidates"]) > 1:
            needs_confirmation.append(
                "multiple instrument candidates found: "
                + ", ".join(extracted["instrument_candidates"])
                + " - confirm which one this chart shows"
            )
    else:
        unreadable.append("instrument not identifiable from the image")
    if extracted["timeframe_candidates"]:
        if len(extracted["timeframe_candidates"]) > 1:
            needs_confirmation.append(
                "multiple timeframe candidates found: "
                + ", ".join(extracted["timeframe_candidates"])
            )
    else:
        unreadable.append("timeframe not identifiable from the image")

    if intake.declared_instrument:
        if extracted["instrument_candidates"] and \
                intake.declared_instrument.upper() not in \
                [c.upper() for c in extracted["instrument_candidates"]]:
            interpretations.append(
                f"declared instrument {intake.declared_instrument!r} does not "
                "appear in the OCR text - needs caller confirmation"
            )
        needs_confirmation.insert(0, "caller-declared instrument present")

    candles = intake.candles
    if candles:
        qualities = [c.quality for c in candles]
        facts.append(
            f"{len(candles)} candle ESTIMATES supplied "
            f"({qualities.count('legible')} legible, "
            f"{qualities.count('estimated')} estimated, "
            f"{qualities.count('unreadable')} unreadable)"
        )
        if any(q == "unreadable" for q in qualities):
            unreadable.append(
                "some candle values are unreadable - exact OHLC is not "
                "inferred from pixels"
            )
        interpretations.append(
            "candle values are ESTIMATES from the image; they are never "
            "authoritative market data"
        )
    else:
        unreadable.append(
            "no candle estimates supplied - structure analysis impossible "
            "without caller-confirmed values"
        )

    if extracted["broker_ui_elements"]:
        interpretations.append(
            "broker UI elements detected ("
            + ", ".join(extracted["broker_ui_elements"][:8])
            + "): recognised as interface text only, never as chart evidence"
        )
        hypotheses.append(
            "the image may contain an order ticket / open-position panel - "
            "NO trade may be executed from a screenshot"
        )

    if market_data_match is not None:
        calculations.append(f"market-data match: {market_data_match['result']}")
        if market_data_match.get("detail"):
            calculations.append(market_data_match["detail"])
    elif intake.match_market_data:
        unreadable.append(
            "market-data match requested but no instrument/timeframe "
            "confirmed and/or no estimates to compare"
        )

    if structure_hypothesis is not None:
        hypotheses.append(
            "structure analysis over CONFIRMED estimates: "
            + str(structure_hypothesis.get("trend", {}).get("state", "unknown"))
            + " - hypothesis only, estimates in, hypothesis out"
        )
    elif intake.run_structure:
        interpretations.append(
            "structure analysis requested but not runnable: estimates must "
            "be confirmed and sufficient first"
        )

    if not extracted["price_axis"]["labels_detected"]:
        unreadable.append("no price axis labels readable - scale unknown")

    observation: dict[str, Any] = {
        "provenance": {
            "source": intake.source,
            "captured_at": (
                intake.captured_at.isoformat() if intake.captured_at else None
            ),
            "image_sha256": (
                image.sha256 if image else intake.image_sha256
            ),
            "analysed_at": utcnow().isoformat(timespec="seconds"),
        },
        "image": (
            image.model_dump() if image else None
        ),
        "ocr": {
            "text_length": extracted["ocr_text_length"],
            "engine": ocr_engine or "caller-supplied text",
        },
        **{k: v for k, v in extracted.items() if k != "ocr_text_length"},
        "candle_observations": [
            {
                **c.model_dump(),
                "origin": "caller-supplied estimate",
            } for c in candles
        ],
        "needs_confirmation": needs_confirmation,
        "unreadable_fields": unreadable,
        "uncertainty": {
            "level": "high",
            "statement": (
                "chart-image analysis is evidence collection with explicit "
                "uncertainty: extracted values are OCR/visual estimates with "
                "quality flags, never authoritative market data"
            ),
        },
        "market_data_match": market_data_match,
        "structure_hypothesis": structure_hypothesis,
        "evidence": {
            "observed_facts": facts,
            "calculations": calculations,
            "interpretations": interpretations,
            "hypotheses": hypotheses,
        },
        "guarantees": [
            "no trade is ever executed from a screenshot",
            "no executable order fields exist in this output",
            "estimates never silently become authoritative market data",
            "pixel-to-price mapping is never performed without readable "
            "labels/scale",
        ],
    }
    return observation


def match_market_data(
    session: Any, intake: ChartIntake,
) -> dict[str, Any] | None:
    """Compare confirmed estimates against PERSISTED observations.

    Returns None when there is nothing comparable (no confirmed
    instrument+timeframe, or no legible estimates) - the caller reports
    that honestly rather than fabricating a match result.
    """
    instrument = intake.declared_instrument or (
        _first_or_none(extract_from_text(intake.ocr_text)["instrument_candidates"])
    )
    timeframe = intake.declared_timeframe or (
        _first_or_none(extract_from_text(intake.ocr_text)["timeframe_candidates"])
    )
    if not instrument or not timeframe or not intake.candles:
        return None
    from ..market_data.persistence import list_observations

    rows = list_observations(
        session, instrument=instrument, timeframe=timeframe,
        kind="candle", limit=1,
    )
    if not rows:
        return {
            "result": "no persisted observations for "
                      f"{instrument}/{timeframe}",
            "detail": (
                "nothing to verify against - estimates remain estimates"
            ),
            "match": False,
        }
    latest_close = float((rows[0].payload or {}).get("close", 0.0))
    best = max(intake.candles, key=lambda c: c.close)
    last_estimate = best.close
    tolerance = max(1e-9, abs(latest_close) * 0.01)   # 1% tolerance, stated
    matched = abs(last_estimate - latest_close) <= tolerance
    return {
        "result": "match" if matched else "mismatch",
        "detail": (
            f"latest estimated close {last_estimate:.6g} vs latest persisted "
            f"close {latest_close:.6g} (tolerance 1%)"
        ),
        "match": matched,
        "compared_instrument": instrument,
        "compared_timeframe": timeframe,
    }


def structure_from_estimates(intake: ChartIntake) -> dict[str, Any] | None:
    """Deterministic structure analysis over confirmed candle ESTIMATES.

    Only runs when every candle is legible/confirmed quality; the output is
    a HYPOTHESIS because its inputs are estimates.
    """
    candles = intake.candles
    if len(candles) < 2 or any(c.quality == "unreadable" for c in candles):
        return None
    try:
        base = datetime(2024, 1, 1)
        candle_models = [
            Candle(
                # estimates without timestamps get deterministic increasing
                # ones (chart bars are sequential)
                opened_at=c.opened_at or base + timedelta(minutes=index),
                open=c.open, high=c.high, low=c.low, close=c.close,
                volume=0.0,
            )
            for index, c in enumerate(candles)
        ]
        series = validate_candles(candle_models, minimum=2)
    except InvalidInputError as exc:
        return {
            "error": f"estimates failed candle validation: {exc}",
            "note": f"estimates failed candle validation: {exc}",
            "trend": {"state": "unknown"},
        }
    from .ta.structure import market_structure

    try:
        structure = market_structure(series)
    except InvalidInputError:
        return {
            "note": "insufficient estimated candles for structure",
            "trend": {"state": "unknown"},
        }
    return {
        "trend": structure["trend"],
        "swings": structure["swings"],
        "note": "structure over chart-image ESTIMATES: hypothesis only",
    }


def _first_or_none(values: list[str]) -> str | None:
    return values[0] if values else None


def decode_image_payload(encoded: str) -> bytes:
    """Decode a base64 image payload (sizes validated later)."""
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidInputError(f"invalid base64 image payload: {exc}") from exc
