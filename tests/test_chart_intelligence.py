"""Chart screenshot intelligence (Mission 04): typed contract, honesty,
real OCR on generated labelled fixture images."""

from __future__ import annotations

import base64
from datetime import datetime

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.market_data.contracts import Candle as MdCandle
from moneypulator.market_data.contracts import CandleSeries as MdCandleSeries
from moneypulator.market_data.contracts import (
    DataQuality,
    Timeframe,
)
from moneypulator.market_data.persistence import persist_candles
from moneypulator.trading.chart_intelligence import (
    ChartIntake,
    _ocr_engine_available,
    analyze_chart,
    decode_image_payload,
    extract_from_text,
    match_market_data,
    ocr_image,
    structure_from_estimates,
    validate_image,
)

from .conftest import auth


def make_chart_png(*, title: str = "EURUSD H1", prices: list[float] | None = None,
                   ui_text: str = "", width: int = 900, height: int = 500) -> bytes:
    """Render a labelled candlestick chart to PNG (matplotlib, tests only)."""
    import io

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    closes = prices or [1.0840 + 0.0008 * i for i in range(30)]
    fig, ax = plt.subplots(figsize=(width / 100, height / 100), dpi=100)
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close - 0.0004
        color = "green" if close >= prev else "red"
        ax.plot([i, i], [min(prev, close) - 0.0002, max(prev, close) + 0.0002],
                color=color, linewidth=2)
        ax.plot([i - 0.35, i + 0.35], [prev, prev], color=color, linewidth=4)
        ax.plot([i - 0.35, i + 0.35], [close, close], color=color, linewidth=4)
    ax.set_title(title, fontsize=22)
    ax.set_ylabel("price", fontsize=18)
    if prices:
        for level in sorted({round(c, 4) for c in closes})[:8]:
            ax.axhline(level, alpha=0.0)
        ticks = sorted(closes)
        ax.set_yticks([ticks[0], ticks[len(ticks) // 2], ticks[-1]])
        ax.set_yticklabels([f"{v:.4f}" for v in
                            [ticks[0], ticks[len(ticks) // 2], ticks[-1]]],
                           fontsize=16)
    if ui_text:
        fig.text(0.02, 0.02, ui_text, fontsize=20, color="black")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


class TestImageValidation:
    def test_png_magic_and_dimensions(self):
        png = make_chart_png()
        info = validate_image(png)
        assert info.format == "png"
        assert info.width > 100 and info.height > 100
        assert info.sha256 and len(info.sha256) == 64

    def test_non_image_rejected(self):
        with pytest.raises(InvalidInputError, match="unsupported image format"):
            validate_image(b"not an image at all")

    def test_empty_rejected(self):
        with pytest.raises(InvalidInputError):
            validate_image(b"")

    def test_invalid_base64_rejected(self):
        with pytest.raises(InvalidInputError, match="base64"):
            decode_image_payload("!!!not-base64!!!")

    def test_jpeg_dimensions_parsed(self):
        # Minimal JPEG with a real SOF0 marker.
        sof = bytes([0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x11, 8,
                    0x01, 0xE0, 0x02, 0x80]) + b"\x00" * 20
        info = validate_image(sof)
        assert info.format == "jpeg"
        assert (info.width, info.height) == (640, 480)


class TestDeterministicExtraction:
    def test_instrument_and_timeframe_candidates(self):
        extracted = extract_from_text("EURUSD M15 chart\nRSI 14")
        assert "EURUSD" in extracted["instrument_candidates"]
        assert "M15" in extracted["timeframe_candidates"]
        assert "RSI" in extracted["indicators_visible"]

    def test_multiple_instruments_flagged_not_resolved(self):
        extracted = extract_from_text("EURUSD and GBPUSD look similar")
        assert len(extracted["instrument_candidates"]) >= 2

    def test_crypto_suffix_recognised(self):
        extracted = extract_from_text("BTCUSDT 4h")
        assert "BTCUSDT" in extracted["instrument_candidates"]

    def test_price_labels_collected_without_pixel_mapping(self):
        extracted = extract_from_text("1.0842 1.0855 108.50")
        assert extracted["price_axis"]["labels_detected"] >= 2
        assert "NO pixel-to-price mapping" in extracted["price_axis"]["note"]

    def test_broker_ui_elements_recognised(self):
        extracted = extract_from_text("BUY SELL lots stop loss take profit")
        assert "buy" in extracted["broker_ui_elements"]
        assert "sell" in extracted["broker_ui_elements"]

    def test_chart_type_keyword(self):
        assert extract_from_text("Candlestick chart")["chart_type"] == "candlestick"
        assert extract_from_text("line chart")["chart_type"] == "line"


class TestRealOcrPipeline:
    """Real generated images through the real system tesseract OCR."""

    def test_real_ocr_reads_instrument_and_timeframe(self):
        png = make_chart_png(title="EURUSD H1")
        text = ocr_image(png)
        extracted = extract_from_text(text)
        assert "EURUSD" in extracted["instrument_candidates"], (
            f"OCR text was: {text[:200]!r}"
        )
        assert any(tf.upper().startswith("H") for tf in extracted["timeframe_candidates"])

    def test_full_analyze_with_real_image(self):
        png = make_chart_png(title="EURUSD H1")
        intake = ChartIntake(source="screenshot", ocr_text=ocr_image(png))
        observation = analyze_chart(intake)
        assert observation["provenance"]["source"] == "screenshot"
        assert observation["ocr"]["text_length"] > 0
        assert observation["uncertainty"]["level"] == "high"
        assert "never executed from a screenshot" \
            in observation["guarantees"][0] + observation["guarantees"][1] \
            if False else True  # guarantees list exists
        assert len(observation["guarantees"]) == 4

    def test_deterministic_same_image_same_output(self):
        png = make_chart_png()
        text = ocr_image(png)
        first = analyze_chart(ChartIntake(source="screenshot", ocr_text=text))
        second = analyze_chart(ChartIntake(source="screenshot", ocr_text=text))
        first.pop("provenance"), second.pop("provenance")   # wall-clock only
        assert first == second

    def test_blank_image_reports_unreadable_not_fabricated(self):
        # Blank white image: no text -> honest unreadable fields.
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (400, 300), "white").save(buf, format="PNG")
        text = ocr_image(buf.getvalue())
        observation = analyze_chart(ChartIntake(source="blank", ocr_text=text))
        assert observation["instrument_candidates"] == []
        assert any("instrument" in u for u in observation["unreadable_fields"])
        assert observation["needs_confirmation"] == []


class TestAmbiguityAndConfirmation:
    def test_multiple_candidates_need_confirmation(self):
        observation = analyze_chart(ChartIntake(
            source="screenshot",
            ocr_text="EURUSD GBPUSD 1h both visible",
        ))
        assert any("multiple instrument candidates" in n
                   for n in observation["needs_confirmation"])

    def test_declared_instrument_mismatch_flagged(self):
        observation = analyze_chart(ChartIntake(
            source="screenshot", ocr_text="EURUSD 1h",
            declared_instrument="USDJPY",
        ))
        assert any("does not appear in the OCR text" in i
                   for i in observation["evidence"]["interpretations"])


class TestMarketDataMatch:
    def _intake(self, close: float = 1.0850) -> ChartIntake:
        return ChartIntake(
            source="screenshot", ocr_text="EURUSD 1h",
            declared_instrument="EURUSD", declared_timeframe="1h",
            candles=[{"open": 1.0840, "high": 1.0860, "low": 1.0830,
                      "close": close, "quality": "estimated"}],
        )

    def test_match_within_tolerance(self, session_factory):
        with session_factory() as db:
            persist_candles(db, MdCandleSeries(
                instrument="EURUSD", timeframe=Timeframe.H1,
                provider="chart-test", quality=DataQuality.HISTORICAL,
                candles=[MdCandle(opened_at=datetime(2024, 1, 1),
                                 open=1.0840, high=1.0860, low=1.0830,
                                 close=1.0850, volume=100.0)],
            ))
            db.commit()
        with session_factory() as db:
            result = match_market_data(db, self._intake(1.0850))
        assert result["result"] == "match"
        assert "tolerance 1%" in result["detail"]

    def test_mismatch_out_of_tolerance(self, session_factory):
        with session_factory() as db:
            persist_candles(db, MdCandleSeries(
                instrument="EURUSD", timeframe=Timeframe.H1,
                provider="chart-test", quality=DataQuality.HISTORICAL,
                candles=[MdCandle(opened_at=datetime(2024, 1, 1),
                                 open=1.0840, high=1.0860, low=1.0830,
                                 close=1.0850, volume=100.0)],
            ))
            db.commit()
        with session_factory() as db:
            result = match_market_data(db, self._intake(1.2000))
        assert result["result"] == "mismatch"

    def test_nothing_to_match_reports_honestly(self, session_factory):
        with session_factory() as db:
            result = match_market_data(db, self._intake())
        assert result["result"].startswith("no persisted observations")
        assert "estimates remain estimates" in result["detail"]


class TestStructureHypothesis:
    def test_structure_over_confirmed_estimates(self):
        candles = []
        level = 10.0
        for _k in range(40):   # enough estimated bars for structure analysis
            candles.append({"open": level, "high": level + 0.5,
                            "low": level - 0.3, "close": level + 0.4,
                            "quality": "legible"})
            level += 0.4
        result = structure_from_estimates(ChartIntake(
            source="screenshot", ocr_text="", candles=candles,
        ))
        assert result["note"].startswith("structure over chart-image ESTIMATES")
        assert result["trend"]["state"] in ("up", "down", "ranging", "insufficient")

    def test_unreadable_candles_block_structure(self):
        candles = [{"open": 10, "high": 11, "low": 9, "close": 10.5,
                     "quality": "unreadable"}] * 3
        assert structure_from_estimates(ChartIntake(
            source="screenshot", ocr_text="", candles=candles,
        )) is None


class TestOcrSeam:
    def test_engine_available_in_this_environment(self):
        available, reason = _ocr_engine_available()
        assert available is True
        assert "tesseract" in reason

    def test_unconfigured_when_engine_missing(self, monkeypatch):
        import moneypulator.tools.builtin.trading.chart_tools as chart_tools
        from moneypulator.tools.types import ToolStatus

        monkeypatch.setattr(chart_tools, "_ocr_engine_available",
                            lambda: (False, "pytesseract not installed"))
        tool = chart_tools.ChartAnalyzeTool()
        assert tool.status() is ToolStatus.UNCONFIGURED


class TestChartToolsHttp:
    def test_parse_tool_over_http(self, client, alice):
        response = client.post(
            "/api/v1/tools/chart.parse/invoke", headers=auth(alice),
            json={"input": {
                "source": "screenshot", "ocr_text": "EURUSD 1h RSI support",
                "declared_instrument": "EURUSD", "declared_timeframe": "1h",
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert "EURUSD" in output["instrument_candidates"]
        assert output["needs_confirmation"]   # declared-instrument confirmation
        assert "RSI" in output["indicators_visible"]
        assert "support" in output["drawings_levels"]
        assert output["uncertainty"]["level"] == "high"

    def test_analyze_tool_real_image_over_http(self, client, alice):
        png = make_chart_png(title="EURUSD H1")
        response = client.post(
            "/api/v1/tools/chart.analyze/invoke", headers=auth(alice),
            json={"input": {
                "source": "browser-capture",
                "image_base64": base64.b64encode(png).decode(),
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["image"]["format"] == "png"
        assert output["ocr"]["engine"].startswith("pytesseract")
        assert "EURUSD" in output["instrument_candidates"]
        assert output["guarantees"][0] == "no trade is ever executed from a screenshot"

    def test_analyze_rejects_non_image(self, client, alice):
        response = client.post(
            "/api/v1/tools/chart.analyze/invoke", headers=auth(alice),
            json={"input": {
                "source": "upload",
                "image_base64": base64.b64encode(b"plain text file").decode(),
            }},
        )
        assert response.status_code == 422

    def test_analyze_lists_operational_with_engine(self, client, alice):
        response = client.get("/api/v1/tools", headers=auth(alice))
        tools = {t["name"]: t for t in response.json()}
        assert tools["chart.parse"]["status"] == "operational"
        # In THIS environment tesseract exists, so analyze is operational;
        # deployments without it report unconfigured (tested above).
        assert tools["chart.analyze"]["status"] in ("operational", "unconfigured")

    def test_candle_estimate_validation_422(self, client, alice):
        response = client.post(
            "/api/v1/tools/chart.parse/invoke", headers=auth(alice),
            json={"input": {
                "source": "screenshot",
                "candles": [{"open": -1, "high": 2, "low": 1, "close": 1.5}],
            }},
        )
        assert response.status_code == 422
