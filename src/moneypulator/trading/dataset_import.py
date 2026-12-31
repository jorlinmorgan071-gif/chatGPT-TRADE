"""CSV/XLSX OHLCV dataset import: typed validation with provenance.

Files are USER-SUPPLIED evidence, never live market data. Every import
carries typed provenance (format, sha256, declared instrument/timeframe/
timezone, volume unit, source kind) and the result is classified
``historical`` - ``live`` is not an assignable quality for file imports.
Unlabelled files (no declared instrument/timeframe) remain ``identified:
false`` and are explicitly marked as analysis-only.

Rejections are precise: file, 1-based data row, canonical column, raw value
and reason - never a bare "validation failed". Detected-but-not-fatal
conditions (session gaps, off-tick prices, unknown volume unit) are
reported as issues, not silently dropped.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from datetime import timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import InvalidInputError
from ..market_data.contracts import DataQuality, Timeframe
from .instruments import InstrumentSpec
from .ta.ohlcv import Candle, CandleSeries, validate_candles
from .units import D, decimal_places, is_multiple_of

ImportFormat = Literal["csv", "xlsx"]
VolumeUnit = Literal["units", "lots", "contracts", "shares", "ticks", "unknown"]
SourceKind = Literal[
    "user-upload", "operator-export", "link-attachment", "unspecified"
]

MAX_FILE_BYTES = 2_000_000
MAX_DATA_ROWS = 20_000
MAX_REPORTED_GAPS = 20

_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "timestamp": (
        "timestamp", "datetime", "date time", "date/time", "open_time",
        "opentime", "date", "time", "t", "local_time", "localtime",
        "bar_time", "gmt time", "utc time",
        # Mission 07 review: `opened_at` is added as an EXPLICIT alias.
        # Semantics are unambiguous: it names the candle-open instant,
        # exactly the canonical field of our own Candle model (same name,
        # same meaning), so no new interpretation is introduced. All
        # existing semantics are preserved: naive values are interpreted
        # in the DECLARED timezone (never guessed), explicit offsets are
        # honoured, slash dates and numeric timestamps stay rejected as
        # ambiguous, and values remain source timestamps - never
        # rewritten. (Header normalization lowercases and converts
        # underscores to spaces, so the aliases are listed in normalized
        # form.)
        "opened at", "openedat", "open time",
    ),
    "open": ("open", "o"),
    "high": ("high", "h"),
    "low": ("low", "l"),
    "close": ("close", "c", "last"),
    "volume": (
        "volume", "vol", "v", "tick volume", "tick_vol", "quantity",
        "qty", "shares", "share",
    ),
    "symbol": ("symbol", "instrument", "pair", "ticker"),
}
_REQUIRED_COLUMNS = ("timestamp", "open", "high", "low", "close")


# --------------------------------------------------------------------------- #
# Typed report contracts
# --------------------------------------------------------------------------- #

class DatasetProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_name: str
    format: ImportFormat
    file_sha256: str
    size_bytes: int = Field(ge=1)
    source_kind: SourceKind
    rows_data: int = Field(ge=1)
    rows_skipped_empty: int = Field(ge=0)
    sheets_ignored: list[str] = Field(default_factory=list)
    captured_at: str | None = None
    declared_instrument: str | None = None
    declared_timeframe: str | None = None
    declared_timezone: str
    volume_unit: VolumeUnit


class ColumnReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mapped: dict[str, str]
    ignored: list[str]
    symbol_column_present: bool
    observed_symbols: list[str]


class TimezoneReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    declared: str
    naive_rows: int = Field(ge=0)
    explicit_offset_rows: int = Field(ge=0)
    note: str


class GapReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checked: bool
    timeframe: str | None
    expected_spacing_seconds: int | None
    missing_bar_runs: list[dict[str, object]] = Field(default_factory=list)
    total_missing_bars: int = 0
    irregular_spacings: list[dict[str, object]] = Field(default_factory=list)
    total_irregular: int = 0
    note: str


class PrecisionReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observed_price_decimals: int = Field(ge=0)
    instrument_price_precision: int | None
    off_tick_prices: dict[str, object]
    off_lot_volumes: dict[str, object]


class VolumeReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit: VolumeUnit
    column_present: bool
    missing: int = Field(ge=0)
    all_zero: bool
    lot_conversion: dict[str, object] | None
    note: str


class Classification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quality: DataQuality
    is_live_market_data: bool
    identified: bool
    instrument: str | None
    timeframe: str | None
    note: str

    @model_validator(mode="after")
    def _never_live(self) -> Classification:
        if self.quality is DataQuality.LIVE:
            raise ValueError("file imports are never live market data")
        if self.is_live_market_data:
            raise ValueError("file imports are never live market data")
        return self


class DatasetImportResult(BaseModel):
    """Validated OHLCV import with full provenance and quality reports."""

    model_config = ConfigDict(extra="forbid")

    provenance: DatasetProvenance
    columns: ColumnReport
    timezone: TimezoneReport
    gaps: GapReport
    precision: PrecisionReport
    volume: VolumeReport
    classification: Classification
    candles: list[Candle]
    series_summary: dict[str, object]

    def summary(self, *, max_candles: int = 500) -> dict[str, object]:
        """JSON-boundary serialization (candles capped, cap is reported)."""
        payload: dict[str, object] = {
            "provenance": self.provenance.model_dump(mode="json"),
            "columns": self.columns.model_dump(mode="json"),
            "timezone": self.timezone.model_dump(mode="json"),
            "gaps": self.gaps.model_dump(mode="json"),
            "precision": self.precision.model_dump(mode="json"),
            "volume": self.volume.model_dump(mode="json"),
            "classification": self.classification.model_dump(mode="json"),
            "series": self.series_summary,
            "candle_count": len(self.candles),
        }
        if len(self.candles) > max_candles:
            shown = self.candles[:5] + self.candles[-5:]
            payload["candles"] = [c.model_dump(mode="json") for c in shown]
            payload["candles_truncated"] = (
                f"tool output shows first 5 and last 5 of {len(self.candles)} "
                f"candles; the in-process result carries all of them"
            )
        else:
            payload["candles"] = [
                c.model_dump(mode="json") for c in self.candles
            ]
            payload["candles_truncated"] = None
        return payload


# --------------------------------------------------------------------------- #
# Internal row-scan statistics
# --------------------------------------------------------------------------- #

@dataclass
class _OffGrid:
    count: int = 0
    examples: list[str] = field(default_factory=list)

    def record(self, message: str) -> None:
        self.count += 1
        if len(self.examples) < 3:
            self.examples.append(message)

    def report(self, note: str) -> dict[str, object]:
        return {"count": self.count, "examples": list(self.examples), "note": note}


@dataclass
class _RowStats:
    skipped: int = 0
    naive_rows: int = 0
    offset_rows: int = 0
    max_price_decimals: int = 0
    off_tick: _OffGrid = field(default_factory=_OffGrid)
    off_lot: _OffGrid = field(default_factory=_OffGrid)


# --------------------------------------------------------------------------- #
# Payload / table decoding
# --------------------------------------------------------------------------- #

def decode_dataset_payload(content_base64: str) -> bytes:
    """Decode a base64 dataset payload with precise rejection on garbage."""
    try:
        return base64.b64decode(content_base64, validate=True)
    except Exception as exc:
        raise InvalidInputError(
            "dataset payload is not valid base64",
            details={"reason": "base64 decoding failed", "error": str(exc)},
        ) from exc


def _openpyxl_available() -> tuple[bool, str]:
    try:
        import openpyxl  # noqa: F401  (optional deployment dependency)

        return True, f"openpyxl {openpyxl.__version__}"
    except ImportError:
        return False, "openpyxl is not installed in this deployment"


class _RawTable:
    def __init__(
        self,
        headers: list[str],
        rows: list[list[object]],
        *,
        sheets_ignored: list[str],
    ) -> None:
        self.headers = headers
        self.rows = rows
        self.sheets_ignored = sheets_ignored


def _parse_csv(content: bytes) -> _RawTable:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidInputError(
            "CSV file is not valid UTF-8",
            details={"reason": str(exc), "hint": "export as UTF-8"},
        ) from exc
    if not text.strip():
        raise InvalidInputError("CSV file is empty")
    sample = text[:65536]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    raw_rows: list[list[object]] = [list(row) for row in reader]
    if not raw_rows:
        raise InvalidInputError("CSV file contains no header row")
    headers = [str(h).strip() for h in raw_rows[0]]
    return _RawTable(headers, raw_rows[1:], sheets_ignored=[])


def _parse_xlsx(content: bytes) -> _RawTable:
    available, reason = _openpyxl_available()
    if not available:
        raise InvalidInputError(
            "XLSX import requires openpyxl, which is not installed "
            "in this deployment",
            details={"reason": reason},
        )
    import openpyxl

    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(content), read_only=True, data_only=True
        )
    except Exception as exc:
        raise InvalidInputError(
            "file is not a readable XLSX workbook",
            details={"reason": str(exc)},
        ) from exc
    sheets = list(workbook.sheetnames)
    sheet = workbook.worksheets[0]
    rows: list[list[object]] = []
    for row in sheet.iter_rows(values_only=True):
        if row is None:
            continue
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue
        rows.append(list(row))
    workbook.close()
    if not rows:
        raise InvalidInputError(
            "XLSX workbook has no rows in its first worksheet",
            details={"sheets": sheets},
        )
    headers = [
        str(h).strip() if h is not None else "" for h in rows[0]
    ]
    return _RawTable(headers, rows[1:], sheets_ignored=sheets[1:])


# --------------------------------------------------------------------------- #
# Column mapping
# --------------------------------------------------------------------------- #

def _normalize_header(raw: object) -> str:
    text = str(raw).strip().lower().replace("_", " ")
    return " ".join(part for part in text.split(" ") if part)


def _map_columns(headers: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    seen_headers: dict[str, str] = {}
    for index, header in enumerate(headers):
        normalized = _normalize_header(header)
        for canonical, aliases in _COLUMN_ALIASES.items():
            if normalized in aliases:
                if canonical in mapping:
                    raise InvalidInputError(
                        f"two columns both map to '{canonical}': "
                        f"{seen_headers[canonical]!r} and {header!r}",
                        details={
                            "column": canonical,
                            "duplicates": [seen_headers[canonical], header],
                        },
                    )
                mapping[canonical] = index
                seen_headers[canonical] = header
                break
    missing = [c for c in _REQUIRED_COLUMNS if c not in mapping]
    if missing:
        raise InvalidInputError(
            f"missing required column(s): {', '.join(missing)}",
            details={
                "missing": missing,
                "headers_found": headers,
                "accepted_aliases": {
                    c: list(_COLUMN_ALIASES[c]) for c in missing
                },
            },
        )
    return mapping


# --------------------------------------------------------------------------- #
# Timestamp / number cell parsing
# --------------------------------------------------------------------------- #

def _resolve_timezone(label: str) -> dt_timezone | ZoneInfo:
    if label.strip().lower() in ("utc", "gmt", "etc/utc"):
        return UTC
    try:
        return ZoneInfo(label.strip())
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidInputError(
            f"unknown timezone label {label!r}",
            details={
                "received": label,
                "hint": "IANA name (e.g. Europe/London) or UTC",
            },
        ) from exc


def _parse_timeframe(declared: str | None) -> Timeframe | None:
    if declared is None:
        return None
    candidate = declared.strip().lower()
    for member in Timeframe:
        if candidate == member.value:
            return member
    raise InvalidInputError(
        f"unknown timeframe {declared!r}",
        details={"received": declared, "valid": [m.value for m in Timeframe]},
    )


_TIMESTAMP_FORMATS = (
    "%Y.%m.%d %H:%M:%S",
    "%Y.%m.%d %H:%M",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
)


def _localize_naive(value: datetime, *, tz: dt_timezone | ZoneInfo) -> datetime:
    return value.replace(tzinfo=tz).astimezone(UTC).replace(
        tzinfo=None
    )


def _parse_timestamp_cell(
    value: object, *, tz: dt_timezone | ZoneInfo, row: int,
) -> tuple[datetime, bool]:
    """Parse one timestamp cell into naive UTC; returns (dt, had_offset)."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(UTC).replace(
                tzinfo=None
            ), True
        return _localize_naive(value, tz=tz), False
    if isinstance(value, date):
        combined = datetime.combine(value, datetime.min.time())
        return _localize_naive(combined, tz=tz), False
    if isinstance(value, bool):
        raise InvalidInputError(
            f"row {row}: boolean in timestamp column: {value!r}",
            details={"row": row, "column": "timestamp", "value": value},
        )
    if isinstance(value, (int, float)):
        raise InvalidInputError(
            f"row {row}: numeric timestamp {value!r} is ambiguous "
            "(Excel serial date or epoch seconds?); export ISO-8601 text "
            "or date-formatted cells",
            details={"row": row, "column": "timestamp", "value": repr(value)},
        )
    text = str(value).strip()
    if text.isdigit():
        raise InvalidInputError(
            f"row {row}: numeric timestamp {text!r} is ambiguous "
            "(Excel serial date or epoch seconds?); export ISO-8601 text "
            "or date-formatted cells",
            details={"row": row, "column": "timestamp", "value": text},
        )
    parsed: datetime | None = None
    if text:
        iso_candidate = (
            text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
        )
        try:
            parsed = datetime.fromisoformat(iso_candidate)
        except ValueError:
            parsed = None
        if parsed is None:
            for fmt in _TIMESTAMP_FORMATS:
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    continue
    if parsed is None:
        if "/" in text:
            raise InvalidInputError(
                f"row {row}: ambiguous timestamp {text!r} (slash dates are "
                "never guessed: month/day order is ambiguous)",
                details={"row": row, "column": "timestamp", "value": text},
            )
        raise InvalidInputError(
            f"row {row}: unparseable timestamp {text!r}",
            details={
                "row": row, "column": "timestamp", "value": text,
                "accepted": ["ISO-8601", "YYYY.MM.DD HH:MM[:SS]", "YYYY-MM-DD"],
            },
        )
    if parsed.tzinfo is not None:
        return parsed.astimezone(UTC).replace(tzinfo=None), True
    return _localize_naive(parsed, tz=tz), False


def _parse_number_cell(
    value: object, *, field: str, header: str, row: int,
) -> Decimal:
    if value is None:
        raise InvalidInputError(
            f"row {row}: empty cell for column '{field}' ({header!r})",
            details={"row": row, "column": field, "value": None},
        )
    if isinstance(value, bool):
        raise InvalidInputError(
            f"row {row}: boolean in numeric column '{field}': {value!r}",
            details={"row": row, "column": field, "value": value},
        )
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise InvalidInputError(
                f"row {row}: non-finite {field} {value!r}",
                details={"row": row, "column": field, "value": value},
            )
        return D(value)
    text = str(value).strip()
    if not text:
        raise InvalidInputError(
            f"row {row}: empty value for column '{field}' ({header!r})",
            details={"row": row, "column": field, "value": ""},
        )
    lowered = text.lower()
    if lowered in {"nan", "inf", "-inf", "infinity", "-infinity", "n/a", "na", "-"}:
        raise InvalidInputError(
            f"row {row}: non-numeric {field} {text!r}",
            details={"row": row, "column": field, "value": text},
        )
    if any(ch in text for ch in " $€£%"):
        raise InvalidInputError(
            f"row {row}: {field} {text!r} contains unexpected characters "
            "(currency symbols or percent signs are never guessed)",
            details={"row": row, "column": field, "value": text},
        )
    if "," in text:
        raise InvalidInputError(
            f"row {row}: {field} {text!r} contains a comma (locale decimal "
            "or thousands separator?); export plain dot-decimal values",
            details={"row": row, "column": field, "value": text},
        )
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise InvalidInputError(
            f"row {row}: unparseable number {text!r} for column '{field}'",
            details={"row": row, "column": field, "value": text},
        ) from exc


def _cell(
    row: list[object], index: int, canonical: str, header: str, row_number: int,
) -> object:
    if index >= len(row):
        raise InvalidInputError(
            f"row {row_number}: missing value for column '{canonical}' "
            f"({header!r}); the row has {len(row)} cells",
            details={
                "row": row_number, "column": canonical, "cells": len(row),
            },
        )
    return row[index]


# --------------------------------------------------------------------------- #
# Row -> candle conversion
# --------------------------------------------------------------------------- #

def _rows_to_candles(
    table: _RawTable,
    mapping: dict[str, int],
    *,
    tz: dt_timezone | ZoneInfo,
    instrument: InstrumentSpec | None,
    declared_instrument: str | None,
) -> tuple[list[Candle], list[str], _RowStats]:
    candles: list[Candle] = []
    symbols: list[str] = []
    stats = _RowStats()
    tick = instrument.tick_size if instrument else None
    lot = instrument.lot_step if instrument else None

    for row_number, row in enumerate(table.rows, start=1):
        if all(cell is None or str(cell).strip() == "" for cell in row):
            stats.skipped += 1
            continue

        opened_at, had_offset = _parse_timestamp_cell(
            _cell(
                row, mapping["timestamp"], "timestamp",
                table.headers[mapping["timestamp"]], row_number,
            ),
            tz=tz, row=row_number,
        )
        if had_offset:
            stats.offset_rows += 1
        else:
            stats.naive_rows += 1

        values: dict[str, Decimal] = {}
        for field_name in ("open", "high", "low", "close"):
            header = table.headers[mapping[field_name]]
            parsed = _parse_number_cell(
                _cell(row, mapping[field_name], field_name, header, row_number),
                field=field_name, header=header, row=row_number,
            )
            if parsed <= 0:
                raise InvalidInputError(
                    f"row {row_number}: non-positive {field_name} {parsed} "
                    f"(column {header!r})",
                    details={
                        "row": row_number, "column": field_name,
                        "value": str(parsed),
                    },
                )
            values[field_name] = parsed
            stats.max_price_decimals = max(
                stats.max_price_decimals, decimal_places(parsed)
            )
            if tick is not None and not is_multiple_of(parsed, tick):
                stats.off_tick.record(
                    f"row {row_number}: {field_name} {parsed} not a multiple "
                    f"of tick_size {tick}"
                )

        volume: Decimal | None = None
        if "volume" in mapping:
            header = table.headers[mapping["volume"]]
            raw_volume = _cell(row, mapping["volume"], "volume", header, row_number)
            if raw_volume is None or str(raw_volume).strip() == "":
                pass  # missing volume on a row: soft issue, counted later
            else:
                volume = _parse_number_cell(
                    raw_volume, field="volume", header=header, row=row_number
                )
                if volume < 0:
                    raise InvalidInputError(
                        f"row {row_number}: negative volume {volume} "
                        f"(column {header!r})",
                        details={
                            "row": row_number, "column": "volume",
                            "value": str(volume),
                        },
                    )
                if lot is not None and not is_multiple_of(volume, lot):
                    stats.off_lot.record(
                        f"row {row_number}: volume {volume} not a multiple "
                        f"of lot_step {lot}"
                    )

        if "symbol" in mapping:
            symbol_cell = str(
                _cell(row, mapping["symbol"], "symbol",
                      table.headers[mapping["symbol"]], row_number) or ""
            ).strip().upper()
            if symbol_cell and symbol_cell not in symbols:
                symbols.append(symbol_cell)

        try:
            candles.append(Candle(
                opened_at=opened_at,
                open=float(values["open"]), high=float(values["high"]),
                low=float(values["low"]), close=float(values["close"]),
                volume=float(volume) if volume is not None else None,
                complete=True,
            ))
        except Exception as exc:
            raise InvalidInputError(
                f"row {row_number}: OHLC relations violated "
                f"(o={values['open']} h={values['high']} "
                f"l={values['low']} c={values['close']})",
                details={
                    "row": row_number, "column": "ohlcv",
                    "values": {
                        "open": str(values["open"]),
                        "high": str(values["high"]),
                        "low": str(values["low"]),
                        "close": str(values["close"]),
                    },
                    "reason": str(exc),
                },
            ) from exc

    if not candles:
        raise InvalidInputError(
            "file contains a header row but no data rows",
            details={"columns": table.headers},
        )
    if len(candles) > MAX_DATA_ROWS:
        raise InvalidInputError(
            f"file has {len(candles)} data rows, above the import cap of "
            f"{MAX_DATA_ROWS}",
            details={"rows": len(candles), "cap": MAX_DATA_ROWS},
        )

    if symbols:
        if len(symbols) > 1:
            raise InvalidInputError(
                "file mixes instruments in its symbol column: "
                f"{', '.join(symbols)}",
                details={"observed_symbols": symbols},
            )
        if declared_instrument and symbols[0] != declared_instrument.upper():
            raise InvalidInputError(
                f"symbol column says {symbols[0]} but the declared "
                f"instrument is {declared_instrument}",
                details={
                    "observed": symbols[0], "declared": declared_instrument,
                },
            )

    return candles, symbols, stats


# --------------------------------------------------------------------------- #
# Ordering / duplicate / gap analysis
# --------------------------------------------------------------------------- #

def _check_ordering(candles: list[Candle]) -> None:
    previous: tuple[datetime, int] | None = None
    seen: dict[datetime, int] = {}
    for index, candle in enumerate(candles, start=1):
        if previous is not None and candle.opened_at < previous[0]:
            raise InvalidInputError(
                f"data row {index} opens {candle.opened_at.isoformat()} before "
                f"row {previous[1]} ({previous[0].isoformat()}); sort the file "
                "ascending by timestamp before import",
                details={
                    "row": index, "previous_row": previous[1],
                    "timestamp": candle.opened_at.isoformat(),
                    "previous_timestamp": previous[0].isoformat(),
                },
            )
        if candle.opened_at in seen:
            raise InvalidInputError(
                f"duplicate timestamp {candle.opened_at.isoformat()} on data "
                f"rows {seen[candle.opened_at]} and {index}",
                details={
                    "timestamp": candle.opened_at.isoformat(),
                    "rows": [seen[candle.opened_at], index],
                },
            )
        seen[candle.opened_at] = index
        previous = (candle.opened_at, index)


def _gap_report(candles: list[Candle], timeframe: Timeframe | None) -> GapReport:
    if timeframe is None:
        return GapReport(
            checked=False, timeframe=None, expected_spacing_seconds=None,
            note="no timeframe declared: bar spacing cannot be verified; "
            "declare a timeframe to enable gap analysis",
        )
    expected = timeframe.seconds
    missing_runs: list[dict[str, object]] = []
    irregular: list[dict[str, object]] = []
    total_missing = 0
    total_irregular = 0
    for first, second in zip(candles, candles[1:], strict=False):
        delta = (second.opened_at - first.opened_at).total_seconds()
        multiple = delta / expected
        if abs(multiple - round(multiple)) > 1e-9:
            total_irregular += 1
            if len(irregular) < MAX_REPORTED_GAPS:
                irregular.append({
                    "from": first.opened_at.isoformat(),
                    "to": second.opened_at.isoformat(),
                    "seconds": delta,
                })
            continue
        bars = round(multiple)
        if bars >= 2:
            total_missing += bars - 1
            if len(missing_runs) < MAX_REPORTED_GAPS:
                missing_runs.append({
                    "from": first.opened_at.isoformat(),
                    "to": second.opened_at.isoformat(),
                    "missing_bars": bars - 1,
                })
    return GapReport(
        checked=True, timeframe=timeframe.value,
        expected_spacing_seconds=expected,
        missing_bar_runs=missing_runs, total_missing_bars=total_missing,
        irregular_spacings=irregular, total_irregular=total_irregular,
        note="session/weekend gaps are reported, not fatal; missing-bar "
        "runs assume the declared timeframe is truthful",
    )


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def import_ohlcv_dataset(
    content: bytes,
    *,
    file_format: ImportFormat,
    file_name: str,
    source_kind: SourceKind = "user-upload",
    declared_instrument: str | None = None,
    declared_timeframe: str | None = None,
    timezone_label: str = "UTC",
    volume_unit: VolumeUnit = "unknown",
    captured_at: datetime | None = None,
    instrument: InstrumentSpec | None = None,
) -> DatasetImportResult:
    """Validate a CSV/XLSX OHLCV file into provenance-bearing candles.

    Raises ``InvalidInputError`` with file/row/column/value details on any
    defect; returns a typed result whose classification is always
    ``historical`` (never live) and whose provenance records everything
    declared vs merely observed.
    """
    if not content:
        raise InvalidInputError(
            "dataset file is empty", details={"file": file_name},
        )
    if len(content) > MAX_FILE_BYTES:
        raise InvalidInputError(
            f"dataset file is {len(content)} bytes, above the "
            f"{MAX_FILE_BYTES}-byte import cap",
            details={"file": file_name, "size": len(content)},
        )

    table = _parse_csv(content) if file_format == "csv" else _parse_xlsx(content)
    mapping = _map_columns(table.headers)
    tz = _resolve_timezone(timezone_label)
    timeframe = _parse_timeframe(declared_timeframe)
    candles, symbols, stats = _rows_to_candles(
        table, mapping, tz=tz, instrument=instrument,
        declared_instrument=declared_instrument,
    )
    _check_ordering(candles)
    series: CandleSeries = validate_candles(candles)

    symbol_present = "symbol" in mapping
    consistent = (
        bool(symbols)
        and declared_instrument is not None
        and symbols[0] == declared_instrument.upper()
    )
    identified = (
        declared_instrument is not None
        and timeframe is not None
        and (not symbol_present or consistent)
    )

    volume_column_present = "volume" in mapping
    volumes = [c.volume for c in candles if c.volume is not None]
    volume_missing = sum(1 for c in candles if c.volume is None)
    all_zero = bool(volumes) and all(v == 0 for v in volumes)

    lot_conversion: dict[str, object] | None = None
    if volume_unit == "lots" and instrument is not None:
        lot_conversion = {
            "applied": True,
            "contract_size": str(instrument.contract_size),
            "example": (
                f"1.0 lot = {instrument.contract_size} base units "
                "(reporting only; volumes are NOT rescaled silently)"
            ),
        }

    notes: list[str] = []
    if volume_unit == "unknown":
        notes.append("volume unit unknown: volumes are treated as unscaled "
                     "counts, never reinterpreted")
    if volume_unit == "ticks":
        notes.append("tick volume counts activity, not traded size")
    if not volume_column_present:
        notes.append("no volume column: volume evidence unavailable")

    unlabelled = declared_instrument is None or declared_timeframe is None
    classification_note = (
        "CSV/XLSX imports are historical file evidence, never live market "
        "data; importing persists nothing"
    )
    if unlabelled:
        classification_note += (
            "; UNLABELLED file: instrument/timeframe not declared, so it is "
            "analysis-only and must never be persisted as authoritative "
            "observations"
        )

    ignored = [
        header for index, header in enumerate(table.headers)
        if index not in mapping.values() and header != ""
    ]

    return DatasetImportResult(
        provenance=DatasetProvenance(
            file_name=file_name,
            format=file_format,
            file_sha256=hashlib.sha256(content).hexdigest(),
            size_bytes=len(content),
            source_kind=source_kind,
            rows_data=len(candles),
            rows_skipped_empty=stats.skipped,
            sheets_ignored=table.sheets_ignored,
            captured_at=captured_at.isoformat() if captured_at else None,
            declared_instrument=declared_instrument,
            declared_timeframe=timeframe.value if timeframe else None,
            declared_timezone=timezone_label,
            volume_unit=volume_unit,
        ),
        columns=ColumnReport(
            mapped={
                canonical: table.headers[index]
                for canonical, index in mapping.items()
            },
            ignored=ignored,
            symbol_column_present=symbol_present,
            observed_symbols=symbols,
        ),
        timezone=TimezoneReport(
            declared=timezone_label,
            naive_rows=stats.naive_rows,
            explicit_offset_rows=stats.offset_rows,
            note="naive timestamps are interpreted in the declared timezone; "
            "explicit offsets in values are honoured; the platform stores "
            "naive UTC",
        ),
        gaps=_gap_report(candles, timeframe),
        precision=PrecisionReport(
            observed_price_decimals=stats.max_price_decimals,
            instrument_price_precision=(
                instrument.price_precision if instrument else None
            ),
            off_tick_prices=(
                stats.off_tick.report(
                    "off-tick prices are reported, never snapped"
                ) if instrument is not None else {
                    "count": 0, "examples": [],
                    "note": "no instrument supplied: tick-grid check skipped",
                }
            ),
            off_lot_volumes=(
                stats.off_lot.report(
                    "off-grid volumes are reported, never rounded"
                ) if instrument is not None else {
                    "count": 0, "examples": [],
                    "note": "no instrument supplied: lot-grid check skipped",
                }
            ),
        ),
        volume=VolumeReport(
            unit=volume_unit,
            column_present=volume_column_present,
            missing=volume_missing,
            all_zero=all_zero,
            lot_conversion=lot_conversion,
            note="; ".join(notes) if notes else "volume unit declared",
        ),
        classification=Classification(
            quality=DataQuality.HISTORICAL,
            is_live_market_data=False,
            identified=identified,
            instrument=declared_instrument,
            timeframe=timeframe.value if timeframe else None,
            note=classification_note,
        ),
        candles=candles,
        series_summary=series.summary(),
    )
