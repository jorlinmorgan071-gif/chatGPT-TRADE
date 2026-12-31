"""Dataset import (Mission 04 section 5): real CSV/XLSX bytes through the
typed validation pipeline; provenance, timezone, precise rejections."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta

import pytest
from openpyxl import Workbook

from moneypulator.errors import InvalidInputError
from moneypulator.trading.dataset_import import (
    MAX_DATA_ROWS,
    MAX_FILE_BYTES,
    decode_dataset_payload,
    import_ohlcv_dataset,
)
from moneypulator.trading.instruments import InstrumentSpec

from .conftest import auth, eurusd_spec


def csv_bytes(header: str, rows: list[str], *, delimiter: str = ",",
             bom: bool = False) -> bytes:
    text = delimiter.join(header.split("|")) + "\n" + "".join(
        delimiter.join(r.split("|")) + "\n" for r in rows
    )
    prefix = "﻿" if bom else ""
    return (prefix + text).encode("utf-8")


def xlsx_bytes(header: list[str], rows: list[list[object]], *,
               extra_sheets: list[str] | None = None) -> bytes:
    import io

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(header)
    for row in rows:
        sheet.append(row)
    for name in extra_sheets or []:
        workbook.create_sheet(name)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def simple_rows(n: int, *, start: datetime = datetime(2024, 1, 2, 8)) -> list[str]:
    return [
        f"{(start + timedelta(hours=i)).strftime('%Y-%m-%d %H:%M:%S')}"
        f"|1.0840|1.0860|1.0830|1.0850|100"
        for i in range(n)
    ]


def b64(content: bytes) -> str:
    return base64.b64encode(content).decode()


class TestCsvImport:
    def test_standard_headers_full_import(self):
        content = csv_bytes(
            "timestamp|open|high|low|close|volume", simple_rows(3)
        )
        result = import_ohlcv_dataset(
            content, file_format="csv", file_name="eurusd.csv",
            declared_instrument="EURUSD", declared_timeframe="1h",
        )
        assert len(result.candles) == 3
        assert result.candles[0].opened_at == datetime(2024, 1, 2, 8)
        assert result.candles[0].close == 1.0850
        assert result.classification.identified is True
        assert result.classification.quality == "historical"
        assert result.classification.is_live_market_data is False
        assert "never live market data" in result.classification.note
        assert len(result.provenance.file_sha256) == 64
        assert result.provenance.rows_data == 3
        assert result.columns.mapped["timestamp"] == "timestamp"
        assert result.gaps.total_missing_bars == 0
        assert result.timezone.naive_rows == 3

    def test_header_aliases_and_ignored_columns(self):
        content = csv_bytes(
            "Date Time|O|H|L|C|Tick Volume|spread",
            ["2024-01-02 08:00|1.08|1.09|1.07|1.08|100|0.0001",
             "2024-01-02 09:00|1.08|1.09|1.07|1.08|100|0.0001"],
        )
        result = import_ohlcv_dataset(
            content, file_format="csv", file_name="aliases.csv",
        )
        assert set(result.columns.mapped) == {
            "timestamp", "open", "high", "low", "close", "volume",
        }
        assert result.columns.ignored == ["spread"]

    def test_bom_and_semicolon_delimiter(self):
        content = csv_bytes(
            "timestamp;open;high;low;close;volume",
            ["2024-01-02 08:00;1.08;1.09;1.07;1.08;100",
             "2024-01-02 09:00;1.08;1.09;1.07;1.08;100"],
            delimiter=";", bom=True,
        )
        result = import_ohlcv_dataset(
            content, file_format="csv", file_name="mt-export.csv",
        )
        assert len(result.candles) == 2

    def test_unlabelled_file_is_analysis_only(self):
        content = csv_bytes(
            "timestamp|symbol|open|high|low|close|volume",
            ["2024-01-02 08:00|EURUSD|1.08|1.09|1.07|1.08|100",
             "2024-01-02 09:00|EURUSD|1.08|1.09|1.07|1.08|100"],
        )
        result = import_ohlcv_dataset(
            content, file_format="csv", file_name="anon.csv",
        )
        assert result.classification.identified is False
        assert result.classification.instrument is None
        assert "UNLABELLED" in result.classification.note
        assert result.columns.observed_symbols == ["EURUSD"]  # observed, not adopted
        assert result.gaps.checked is False  # no timeframe -> no gap analysis

    def test_symbol_column_consistent_and_identified(self):
        content = csv_bytes(
            "timestamp|symbol|open|high|low|close|volume",
            ["2024-01-02 08:00|EURUSD|1.08|1.09|1.07|1.08|100",
             "2024-01-02 09:00|EURUSD|1.08|1.09|1.07|1.08|100"],
        )
        result = import_ohlcv_dataset(
            content, file_format="csv", file_name="labelled.csv",
            declared_instrument="EURUSD", declared_timeframe="1h",
        )
        assert result.classification.identified is True


class TestTimezoneHandling:
    def _rows(self, stamps: list[str]) -> bytes:
        return csv_bytes(
            "timestamp|open|high|low|close|volume",
            [f"{stamp}|1.08|1.09|1.07|1.08|100" for stamp in stamps],
        )

    def test_naive_winter_london_is_utc(self):
        result = import_ohlcv_dataset(
            self._rows(["2024-01-02 08:00:00", "2024-01-02 09:00:00"]),
            file_format="csv", file_name="tz.csv", timezone_label="Europe/London",
        )
        assert result.candles[0].opened_at == datetime(2024, 1, 2, 8)

    def test_naive_dst_london_converted(self):
        # 2024-07-01 is BST (UTC+1): 08:00 London == 07:00 UTC.
        result = import_ohlcv_dataset(
            self._rows(["2024-07-01 08:00:00", "2024-07-01 09:00:00"]),
            file_format="csv", file_name="tz.csv", timezone_label="Europe/London",
        )
        assert result.candles[0].opened_at == datetime(2024, 7, 1, 7)
        assert result.timezone.naive_rows == 2
        assert result.timezone.explicit_offset_rows == 0

    def test_explicit_offset_honoured_over_declaration(self):
        result = import_ohlcv_dataset(
            self._rows(["2024-01-02T08:00:00+02:00", "2024-01-02T09:00:00+02:00"]),
            file_format="csv", file_name="tz.csv", timezone_label="UTC",
        )
        assert result.candles[0].opened_at == datetime(2024, 1, 2, 6)
        assert result.timezone.explicit_offset_rows == 2

    def test_z_suffix_treated_as_utc(self):
        result = import_ohlcv_dataset(
            self._rows(["2024-01-02T08:00:00Z", "2024-01-02T09:00:00Z"]),
            file_format="csv", file_name="tz.csv",
        )
        assert result.candles[0].opened_at == datetime(2024, 1, 2, 8)
        assert result.timezone.explicit_offset_rows == 2

    def test_unknown_timezone_rejected(self):
        with pytest.raises(InvalidInputError, match="unknown timezone"):
            import_ohlcv_dataset(
                self._rows(["2024-01-02 08:00:00"]),
                file_format="csv", file_name="tz.csv",
                timezone_label="Mars/Olympus",
            )

    def test_numeric_timestamp_rejected_as_ambiguous(self):
        with pytest.raises(InvalidInputError, match="ambiguous"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close",
                    ["1704067200|1.08|1.09|1.07|1.08",
                     "1704070800|1.08|1.09|1.07|1.08"],
                ),
                file_format="csv", file_name="serial.csv",
            )


class TestPreciseRejections:
    def test_missing_required_column_lists_aliases(self):
        with pytest.raises(InvalidInputError) as err:
            import_ohlcv_dataset(
                csv_bytes("timestamp|open|high|low", ["2024-01-02 08:00|1|1|1"]),
                file_format="csv", file_name="missing.csv",
            )
        assert "missing required column" in str(err.value.message).lower()
        assert "close" in err.value.details["missing"]
        assert "c" in err.value.details["accepted_aliases"]["close"]

    def test_duplicate_column_rejected(self):
        with pytest.raises(InvalidInputError, match="two columns both map"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|o",
                    ["2024-01-02 08:00|1|1|1|1|1",
                     "2024-01-02 09:00|1|1|1|1|1"],
                ),
                file_format="csv", file_name="dup.csv",
            )

    def test_ambiguous_slash_date_never_guessed(self):
        with pytest.raises(InvalidInputError, match="ambiguous timestamp"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["13/01/2024 08:00|1.08|1.09|1.07|1.08|100",
                     "13/01/2024 09:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="slash.csv",
            )

    def test_locale_thousands_separator_rejected(self):
        # Properly quoted CSV whose open cell contains a comma decimal
        # separator: the number itself is ambiguous and never guessed.
        content = (
            b"timestamp,open,high,low,close,volume\n"
            b'2024-01-02 08:00,"1,085",1.09,1.07,1.08,100\n'
            b'2024-01-02 09:00,"1,085",1.09,1.07,1.08,100\n'
        )
        with pytest.raises(InvalidInputError, match="comma") as err:
            import_ohlcv_dataset(
                content, file_format="csv", file_name="locale.csv",
            )
        assert err.value.details["row"] == 1
        assert err.value.details["column"] == "open"

    def test_currency_symbol_rejected(self):
        with pytest.raises(InvalidInputError, match="unexpected characters"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 08:00|$1.08|1.09|1.07|1.08|100",
                     "2024-01-02 09:00|$1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="money.csv",
            )

    def test_non_positive_price_rejected_with_row(self):
        with pytest.raises(InvalidInputError, match="non-positive") as err:
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 08:00|1.08|1.09|1.07|1.08|100",
                     "2024-01-02 09:00|0|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="zero.csv",
            )
        assert err.value.details["row"] == 2
        assert err.value.details["column"] == "open"

    def test_negative_volume_rejected(self):
        with pytest.raises(InvalidInputError, match="negative volume"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 08:00|1.08|1.09|1.07|1.08|-5",
                     "2024-01-02 09:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="neg.csv",
            )

    def test_ohlc_relations_rejected_with_values(self):
        with pytest.raises(InvalidInputError, match="OHLC relations") as err:
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 08:00|1.08|1.00|1.07|1.08|100",
                     "2024-01-02 09:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="ohlc.csv",
            )
        assert err.value.details["row"] == 1
        assert err.value.details["values"]["high"] == "1.00"

    def test_duplicate_timestamp_rejected_with_both_rows(self):
        with pytest.raises(InvalidInputError, match="duplicate timestamp") as err:
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 08:00|1.08|1.09|1.07|1.08|100",
                     "2024-01-02 08:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="dupstamp.csv",
            )
        assert err.value.details["rows"] == [1, 2]

    def test_out_of_order_rejected_with_rows(self):
        with pytest.raises(InvalidInputError, match="before row 1") as err:
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 09:00|1.08|1.09|1.07|1.08|100",
                     "2024-01-02 08:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="order.csv",
            )
        assert err.value.details["row"] == 2
        assert err.value.details["previous_row"] == 1

    def test_missing_cell_reports_column(self):
        # Row 2 lost its volume cell (5 fields, 6-column header).
        with pytest.raises(InvalidInputError, match="missing value"):
            import_ohlcv_dataset(
                b"timestamp,open,high,low,close,volume\n"
                b"2024-01-02 08:00,1.08,1.09,1.07,1.08,100\n"
                b"2024-01-02 09:00,1.08,1.09,1.07,1.08\n",
                file_format="csv", file_name="short.csv",
            )

    def test_non_numeric_volume_rejected(self):
        with pytest.raises(InvalidInputError, match="non-numeric volume"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["2024-01-02 08:00|1.08|1.09|1.07|1.08|n/a",
                     "2024-01-02 09:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="na.csv",
            )

    def test_unparseable_timestamp_rejected_with_value(self):
        with pytest.raises(InvalidInputError, match="unparseable timestamp") as err:
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|open|high|low|close|volume",
                    ["last tuesday|1.08|1.09|1.07|1.08|100",
                     "2024-01-02 09:00|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="badstamp.csv",
            )
        assert err.value.details["value"] == "last tuesday"

    def test_symbol_column_mismatch_rejected(self):
        with pytest.raises(InvalidInputError, match="symbol column says"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|symbol|open|high|low|close|volume",
                    ["2024-01-02 08:00|GBPUSD|1.08|1.09|1.07|1.08|100",
                     "2024-01-02 09:00|GBPUSD|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="mismatch.csv",
                declared_instrument="EURUSD",
            )

    def test_mixed_symbols_rejected(self):
        with pytest.raises(InvalidInputError, match="mixes instruments"):
            import_ohlcv_dataset(
                csv_bytes(
                    "timestamp|symbol|open|high|low|close|volume",
                    ["2024-01-02 08:00|EURUSD|1.08|1.09|1.07|1.08|100",
                     "2024-01-02 09:00|GBPUSD|1.08|1.09|1.07|1.08|100"],
                ),
                file_format="csv", file_name="mixed.csv",
            )

    def test_empty_file_rejected(self):
        with pytest.raises(InvalidInputError, match="empty"):
            import_ohlcv_dataset(b"", file_format="csv", file_name="e.csv")

    def test_header_only_rejected(self):
        with pytest.raises(InvalidInputError, match="no data rows"):
            import_ohlcv_dataset(
                b"timestamp,open,high,low,close\n",
                file_format="csv", file_name="h.csv",
            )

    def test_non_utf8_rejected(self):
        with pytest.raises(InvalidInputError, match="not valid UTF-8"):
            import_ohlcv_dataset(
                b"\xff\xfe\x00\x01binary", file_format="csv", file_name="bin.csv",
            )

    def test_row_cap_enforced(self):
        stamps = [
            (datetime(2024, 1, 1) + timedelta(minutes=i)).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            for i in range(MAX_DATA_ROWS + 1)
        ]
        content = csv_bytes(
            "timestamp|open|high|low|close|volume",
            [f"{stamp}|1.08|1.09|1.07|1.08|100" for stamp in stamps],
        )
        with pytest.raises(InvalidInputError, match="import cap"):
            import_ohlcv_dataset(
                content, file_format="csv", file_name="big.csv",
            )

    def test_file_size_cap_enforced(self):
        with pytest.raises(InvalidInputError, match="bytes"):
            import_ohlcv_dataset(
                b"a" * (MAX_FILE_BYTES + 1),
                file_format="csv", file_name="huge.csv",
            )

    def test_invalid_base64_rejected(self):
        with pytest.raises(InvalidInputError, match="base64"):
            decode_dataset_payload("!!!not base64!!!")


class TestGapsAndQuality:
    def _import(self, stamps: list[str], **kwargs):
        return import_ohlcv_dataset(
            csv_bytes(
                "timestamp|open|high|low|close|volume",
                [f"{stamp}|1.08|1.09|1.07|1.08|100" for stamp in stamps],
            ),
            file_format="csv", file_name="gaps.csv", **kwargs,
        )

    def test_missing_bar_run_detected(self):
        result = self._import(
            ["2024-01-02 08:00:00", "2024-01-02 09:00:00",
             "2024-01-02 12:00:00"],
            declared_timeframe="1h",
        )
        run = result.gaps.missing_bar_runs[0]
        assert run["missing_bars"] == 2
        assert "2024-01-02T09" in str(run["from"])
        assert result.gaps.total_missing_bars == 2

    def test_weekend_gap_reported_not_fatal(self):
        # Friday -> Monday on D1: 3x the daily spacing = 2 "missing" bars.
        result = self._import(
            ["2024-01-05 00:00:00", "2024-01-08 00:00:00"],
            declared_timeframe="1d",
        )
        assert result.gaps.total_missing_bars == 2
        assert "not fatal" in result.gaps.note

    def test_irregular_spacing_reported(self):
        # 90-minute delta is not a multiple of the 1h timeframe.
        result = self._import(
            ["2024-01-02 08:00:00", "2024-01-02 09:30:00"],
            declared_timeframe="1h",
        )
        assert result.gaps.total_irregular == 1
        assert result.gaps.total_missing_bars == 0

    def test_zero_volume_reported(self):
        result = self._import(
            ["2024-01-02 08:00:00", "2024-01-02 09:00:00"],
        )
        # all volumes are 100 here: healthy
        assert result.volume.all_zero is False
        zero = import_ohlcv_dataset(
            csv_bytes(
                "timestamp|open|high|low|close|volume",
                ["2024-01-02 08:00|1.08|1.09|1.07|1.08|0",
                 "2024-01-02 09:00|1.08|1.09|1.07|1.08|0"],
            ),
            file_format="csv", file_name="zero.csv",
        )
        assert zero.volume.all_zero is True
        issues = zero.series_summary["issues"]
        assert isinstance(issues, list)
        codes = [item["code"] for item in issues if isinstance(item, dict)]
        assert "volume_zero" in codes

    def test_volume_column_absent(self):
        result = import_ohlcv_dataset(
            csv_bytes(
                "timestamp|open|high|low|close",
                ["2024-01-02 08:00|1.08|1.09|1.07|1.08",
                 "2024-01-02 09:00|1.08|1.09|1.07|1.08"],
            ),
            file_format="csv", file_name="novolume.csv",
        )
        assert result.volume.column_present is False
        assert result.volume.missing == 2
        assert "no volume column" in result.volume.note
        assert result.candles[0].volume is None

    def test_unknown_volume_unit_honestly_reported(self):
        result = self._import(["2024-01-02 08:00:00", "2024-01-02 09:00:00"])
        assert "never reinterpreted" in result.volume.note

    def test_lot_conversion_example_with_spec(self):
        result = self._import(
            ["2024-01-02 08:00:00", "2024-01-02 09:00:00"],
            volume_unit="lots",
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
        )
        assert result.volume.lot_conversion is not None
        assert result.volume.lot_conversion["applied"] is True
        assert "NOT rescaled" in str(result.volume.lot_conversion["example"])


class TestPrecisionWithInstrument:
    def _import(self, rows: list[str], **kwargs):
        return import_ohlcv_dataset(
            csv_bytes(
                "timestamp|open|high|low|close|volume", rows,
            ),
            file_format="csv", file_name="prec.csv",
            instrument=InstrumentSpec.model_validate(eurusd_spec()),
            declared_instrument="EURUSD", declared_timeframe="1h",
            **kwargs,
        )

    def test_on_grid_prices_clean(self):
        result = self._import([
            "2024-01-02 08:00|1.08405|1.08600|1.08300|1.08500|0.01",
            "2024-01-02 09:00|1.08405|1.08600|1.08300|1.08500|0.01",
        ])
        assert result.precision.off_tick_prices["count"] == 0
        assert result.precision.off_lot_volumes["count"] == 0
        assert result.precision.observed_price_decimals == 5

    def test_off_tick_price_reported_never_snapped(self):
        result = self._import([
            "2024-01-02 08:00|1.084055|1.08600|1.08300|1.08500|0.01",
            "2024-01-02 09:00|1.08405|1.08600|1.08300|1.08500|0.01",
        ])
        assert result.precision.off_tick_prices["count"] == 1
        examples = result.precision.off_tick_prices["examples"]
        assert isinstance(examples, list)
        assert "row 1: open" in str(examples[0])
        assert "never snapped" in result.precision.off_tick_prices["note"]
        assert result.candles[0].open == pytest.approx(1.084055)  # untouched

    def test_observed_decimals_exceeding_spec_precision(self):
        # Trailing zero: on-tick (multiple of 0.00001) but 6 decimal places.
        result = self._import([
            "2024-01-02 08:00|1.084050|1.086000|1.083000|1.085000|0.01",
            "2024-01-02 09:00|1.08405|1.08600|1.08300|1.08500|0.01",
        ])
        assert result.precision.observed_price_decimals == 6
        assert result.precision.instrument_price_precision == 5

    def test_off_lot_volume_reported(self):
        result = self._import([
            "2024-01-02 08:00|1.08405|1.08600|1.08300|1.08500|0.005",
            "2024-01-02 09:00|1.08405|1.08600|1.08300|1.08500|0.01",
        ])
        assert result.precision.off_lot_volumes["count"] == 1
        assert "never rounded" in result.precision.off_lot_volumes["note"]

    def test_no_spec_grid_checks_reported_as_skipped(self):
        result = import_ohlcv_dataset(
            csv_bytes(
                "timestamp|open|high|low|close|volume",
                ["2024-01-02 08:00|1.084055|1.09|1.07|1.08|0.005",
                 "2024-01-02 09:00|1.08|1.09|1.07|1.08|0.01"],
            ),
            file_format="csv", file_name="nospec.csv",
        )
        assert "no instrument supplied" in result.precision.off_tick_prices["note"]


class TestXlsxImport:
    def test_real_xlsx_bytes(self):
        content = xlsx_bytes(
            ["Date Time", "Open", "High", "Low", "Close", "Volume"],
            [
                [datetime(2024, 1, 2, 8, 0), 1.0840, 1.0860, 1.0830, 1.0850, 100],
                [datetime(2024, 1, 2, 9, 0), 1.0850, 1.0870, 1.0840, 1.0860, 110],
            ],
        )
        result = import_ohlcv_dataset(
            content, file_format="xlsx", file_name="chart.xlsx",
            declared_instrument="EURUSD", declared_timeframe="1h",
        )
        assert len(result.candles) == 2
        assert result.candles[0].opened_at == datetime(2024, 1, 2, 8)
        assert result.candles[0].close == pytest.approx(1.0850)
        assert result.provenance.format == "xlsx"
        assert result.provenance.sheets_ignored == []

    def test_extra_sheets_reported(self):
        content = xlsx_bytes(
            ["timestamp", "open", "high", "low", "close", "volume"],
            [
                [datetime(2024, 1, 2, 8, 0), 1.08, 1.09, 1.07, 1.08, 100],
                [datetime(2024, 1, 2, 9, 0), 1.08, 1.09, 1.07, 1.08, 100],
            ],
            extra_sheets=["Notes", "Disclaimers"],
        )
        result = import_ohlcv_dataset(
            content, file_format="xlsx", file_name="multi.xlsx",
        )
        assert result.provenance.sheets_ignored == ["Notes", "Disclaimers"]

    def test_xlsx_without_data_rows_rejected(self):
        content = xlsx_bytes(
            ["timestamp", "open", "high", "low", "close", "volume"], [],
        )
        with pytest.raises(InvalidInputError, match="no data rows"):
            import_ohlcv_dataset(
                content, file_format="xlsx", file_name="empty.xlsx",
            )

    def test_xlsx_seam_reports_unconfigured_without_openpyxl(self, monkeypatch):
        import moneypulator.tools.builtin.trading.dataset_tools as dataset_tools
        from moneypulator.tools.types import ToolStatus

        monkeypatch.setattr(
            dataset_tools, "_openpyxl_available",
            lambda: (False, "openpyxl is not installed in this deployment"),
        )
        tool = dataset_tools.DatasetXlsxTool()
        assert tool.status() is ToolStatus.UNCONFIGURED

    def test_xlsx_import_rejected_when_engine_missing(self, monkeypatch):
        import moneypulator.trading.dataset_import as ci

        monkeypatch.setattr(
            ci, "_openpyxl_available",
            lambda: (False, "openpyxl is not installed in this deployment"),
        )
        with pytest.raises(InvalidInputError, match="requires openpyxl"):
            import_ohlcv_dataset(
                b"whatever", file_format="xlsx", file_name="x.xlsx",
            )


class TestToolOutputBoundary:
    def test_summary_truncates_large_candle_lists(self):
        stamps = [
            (datetime(2024, 1, 1) + timedelta(hours=i)).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            for i in range(501)
        ]
        content = csv_bytes(
            "timestamp|open|high|low|close|volume",
            [f"{stamp}|1.08|1.09|1.07|1.08|100" for stamp in stamps],
        )
        result = import_ohlcv_dataset(
            content, file_format="csv", file_name="big.csv",
        )
        payload = result.summary()
        assert payload["candle_count"] == 501
        shown = payload["candles"]
        assert isinstance(shown, list)
        assert len(shown) == 10  # first 5 + last 5
        assert payload["candles_truncated"] is not None
        assert len(result.candles) == 501  # in-process: complete


class TestDatasetHttpTools:
    def test_csv_tool_over_http(self, client, alice):
        content = csv_bytes(
            "timestamp|open|high|low|close|volume",
            ["2024-01-02 08:00|1.0840|1.0860|1.0830|1.0850|100",
             "2024-01-02 09:00|1.0850|1.0870|1.0840|1.0860|110"],
        )
        response = client.post(
            "/api/v1/tools/dataset.csv/invoke",
            json={"input": {
                "content_base64": b64(content),
                "file_name": "upload.csv",
                "declared_instrument": "EURUSD",
                "declared_timeframe": "1h",
            }},
            headers=auth(alice),
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["classification"]["identified"] is True
        assert output["classification"]["is_live_market_data"] is False
        assert output["provenance"]["declared_instrument"] == "EURUSD"
        assert output["candle_count"] == 2
        assert output["tool"] == "dataset.csv"

    def test_csv_tool_rejection_over_http(self, client, alice):
        content = csv_bytes(
            "timestamp|open|high|low|close|volume",
            ["2024-01-02 08:00|1.0840|1.0860|1.0830|1.0850|100",
             "2024-01-02 09:00|0|1.0870|1.0840|1.0860|110"],
        )
        response = client.post(
            "/api/v1/tools/dataset.csv/invoke",
            json={"input": {
                "content_base64": b64(content),
                "file_name": "bad.csv",
            }},
            headers=auth(alice),
        )
        assert response.status_code == 422

    def test_xlsx_tool_over_http(self, client, alice):
        content = xlsx_bytes(
            ["timestamp", "open", "high", "low", "close", "volume"],
            [
                [datetime(2024, 1, 2, 8, 0), 1.08, 1.09, 1.07, 1.08, 100],
                [datetime(2024, 1, 2, 9, 0), 1.08, 1.09, 1.07, 1.08, 100],
            ],
        )
        response = client.post(
            "/api/v1/tools/dataset.xlsx/invoke",
            json={"input": {
                "content_base64": b64(content),
                "file_name": "upload.xlsx",
            }},
            headers=auth(alice),
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["provenance"]["format"] == "xlsx"
        assert output["classification"]["quality"] == "historical"

    def test_tools_listed_with_honest_status(self, client, alice):
        response = client.get("/api/v1/tools", headers={
            "Authorization": f"Bearer {alice['token']}"
        })
        tools = {t["name"]: t for t in response.json()}
        assert tools["dataset.csv"]["status"] == "operational"
        # openpyxl exists in this environment; without it the tool honestly
        # reports unconfigured (covered by the seam test above).
        assert tools["dataset.xlsx"]["status"] in ("operational", "unconfigured")
        assert tools["documents.verify"]["status"] == "operational"

    def test_documents_verify_over_http(self, client, alice):
        evidence = {
            "document_id": "doc-1",
            "document_kind": "pdf",
            "title": "Broker contract terms",
            "contract_terms": [
                {"term": "tick_size", "value": "0.001",
                 "text": "minimum price increment is 0.001",
                 "locator": {"document_id": "doc-1", "page": 3}},
            ],
            "strategy_rules": [],
            "formulae": [],
        }
        response = client.post(
            "/api/v1/tools/documents.verify/invoke",
            json={"input": {
                "evidence": evidence,
                "instrument": eurusd_spec(),
                "account_leverage": "30",
            }},
            headers=auth(alice),
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["sizing_gate"] == "blocked"
        assert any("tick_size" in reason for reason in output["blocking_reasons"])

    def test_documents_verify_locator_required_over_http(self, client, alice):
        evidence = {
            "document_id": "doc-2",
            "contract_terms": [
                {"term": "tick_size", "value": "0.001", "text": "tick",
                 "locator": {"document_id": "doc-2"}},
            ],
        }
        response = client.post(
            "/api/v1/tools/documents.verify/invoke",
            json={"input": {
                "evidence": evidence,
                "instrument": eurusd_spec(),
            }},
            headers=auth(alice),
        )
        assert response.status_code == 422
