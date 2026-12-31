"""Dataset/document tools (Zhimski, Mission 04 - section 5).

- ``dataset.csv`` (always operational): validate a CSV OHLCV file into
  provenance-bearing candles. Files are historical evidence, never live
  market data; unlabelled files stay analysis-only.
- ``dataset.xlsx``: the same pipeline for XLSX workbooks (first sheet).
  Requires the optional openpyxl dependency - honestly UNCONFIGURED when
  it is absent (the market-data-provider seam pattern).
- ``documents.verify``: typed intake of document claims (contract terms,
  strategy rules, formulae, each with a page/sheet/row locator) and
  deterministic verification of contract terms against an authoritative
  ``InstrumentSpec``. Sizing gates on verification; documents never
  contribute values.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ....errors import InvalidInputError
from ....security.permissions import Permission
from ....trading.dataset_import import (
    VolumeUnit,
    _openpyxl_available,
    decode_dataset_payload,
    import_ohlcv_dataset,
)
from ....trading.document_evidence import DocumentEvidence, verify_contract_terms
from ....trading.instruments import InstrumentSpec
from ...types import Tool, ToolContext, ToolStatus
from .common import evaluated_at


class DatasetFileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content_base64: str = Field(min_length=8, max_length=3_000_000)
    file_name: str = Field(min_length=1, max_length=128)
    declared_instrument: str | None = Field(
        default=None, min_length=1, max_length=32
    )
    declared_timeframe: str | None = Field(
        default=None, min_length=1, max_length=16
    )
    timezone: str = Field(default="UTC", min_length=1, max_length=48)
    volume_unit: VolumeUnit = "unknown"
    source_kind: Literal[
        "user-upload", "operator-export", "link-attachment", "unspecified"
    ] = "user-upload"
    captured_at: str | None = Field(default=None, max_length=40)
    instrument: InstrumentSpec | None = None


def _parse_captured_at(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError as exc:
        raise InvalidInputError(
            f"captured_at must be ISO format: {raw!r}",
            details={"received": raw},
        ) from exc


def _run_import(
    payload: DatasetFileInput,
    file_format: Literal["csv", "xlsx"],
    tool_name: str,
) -> dict[str, Any]:
    content = decode_dataset_payload(payload.content_base64)
    result = import_ohlcv_dataset(
        content,
        file_format=file_format,
        file_name=payload.file_name,
        source_kind=payload.source_kind,
        declared_instrument=payload.declared_instrument,
        declared_timeframe=payload.declared_timeframe,
        timezone_label=payload.timezone,
        volume_unit=payload.volume_unit,
        captured_at=_parse_captured_at(payload.captured_at),
        instrument=payload.instrument,
    )
    summary = result.summary()
    summary["tool"] = tool_name
    summary["evaluated_at"] = evaluated_at()
    return summary


class DatasetCsvTool(Tool[DatasetFileInput]):
    name = "dataset.csv"
    description = (
        "Validate a CSV OHLCV file (base64) into provenance-bearing "
        "candles: column mapping, timezone conversion, duplicate/gap/"
        "ordering checks, decimal-precision and tick-grid reports, volume "
        "unit handling, full provenance (sha256, declared fields). Result "
        "is classified historical - never live market data; unlabelled "
        "files remain analysis-only. Precise rejections cite file, row, "
        "column, value and reason."
    )
    input_model = DatasetFileInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: DatasetFileInput, ctx: ToolContext) -> dict[str, Any]:
        return _run_import(payload, "csv", self.name)


class DatasetXlsxTool(Tool[DatasetFileInput]):
    name = "dataset.xlsx"
    description = (
        "Validate an XLSX OHLCV workbook (base64, first sheet) into "
        "provenance-bearing candles through the same typed pipeline as "
        "dataset.csv. Requires the optional openpyxl dependency; honest "
        "unconfigured status when it is absent. Results are historical "
        "file evidence, never live market data."
    )
    input_model = DatasetFileInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})
    status_hint = "install openpyxl to enable XLSX workbook imports"

    def status(self) -> ToolStatus:
        available, _reason = _openpyxl_available()
        return ToolStatus.OPERATIONAL if available else ToolStatus.UNCONFIGURED

    def invoke(self, payload: DatasetFileInput, ctx: ToolContext) -> dict[str, Any]:
        return _run_import(payload, "xlsx", self.name)


class DocumentsVerifyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence: DocumentEvidence
    instrument: InstrumentSpec
    account_leverage: Decimal | None = Field(default=None, gt=0)


class DocumentsVerifyTool(Tool[DocumentsVerifyInput]):
    name = "documents.verify"
    description = (
        "Typed intake of untrusted document claims (contract terms, "
        "strategy rules, formulae - each with a page/sheet/row/line "
        "locator) and deterministic verification of contract terms "
        "against the authoritative instrument specification. Sizing is "
        "permitted only when every sizing-critical term is claimed, "
        "consistent and matches authority; documents never contribute "
        "values. Strategy rules are inventoried as untested; formulae "
        "are not symbolically verified (nothing is faked)."
    )
    input_model = DocumentsVerifyInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(
        self, payload: DocumentsVerifyInput, ctx: ToolContext
    ) -> dict[str, Any]:
        verification = verify_contract_terms(
            payload.evidence,
            payload.instrument,
            account_leverage=payload.account_leverage,
        )
        output: dict[str, Any] = verification.model_dump(mode="json")
        output["document"] = {
            "document_id": payload.evidence.document_id,
            "document_kind": payload.evidence.document_kind,
            "title": payload.evidence.title,
            "claim_counts": payload.evidence.locator_counts(),
            "untrusted": True,
        }
        output["tool"] = self.name
        output["evaluated_at"] = evaluated_at()
        return output


def register_dataset_tools(registry: Any) -> None:
    for tool in (
        DatasetCsvTool(),
        DatasetXlsxTool(),
        DocumentsVerifyTool(),
    ):
        registry.register(tool)
