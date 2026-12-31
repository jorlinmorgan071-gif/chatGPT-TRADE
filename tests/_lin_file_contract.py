"""TEST-ONLY contract fixture for Lin's file.image.analyze (published
contract pinned at origin/agent/lin-platform @ 29959cd; read-only
inspection - never merged into Zhimski's branch).

Purpose: Zhimski's ``research.chart`` consumes the file-intelligence layer
by TOOL NAME through the registry. On the integrated platform build that
resolves to Lin's real tool. In THIS branch's test app his tool is not
present, so tests register this fixture, which implements the SAME
published contract:

- input ``{file_id, vision}``, permissions ``tools:invoke`` + ``files:read``
  (value pinned from Lin's Permission enum);
- output ``{format, width, height, mode, ocr_text, ocr_available,
  visual_analysis, vision_model, uncertainty_note, file_id, file_name}``;
- ownership isolation (404 for other users' ids / unknown ids);
- non-image mime -> 422;
- OCR text is REAL (pytesseract + system tesseract on the actual bytes -
  the same engine stack the file-intelligence layer uses);
- vision observations default to the provider-unavailable shape of the
  contract (``visual_analysis: null``, disclosed uncertainty note);
  per-file canned vision responses can be injected to exercise the
  disagreement paths (a clearly-named vision-model double).

This is a test double implementing a verified external contract; the
engine work (intake, storage, detection) is Lin's and is NOT reimplemented
here - the fixture store is an in-memory id->bytes map, clearly named.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pydantic import BaseModel, Field

from moneypulator.errors import InvalidInputError, NotFoundError
from moneypulator.security.permissions import Permission
from moneypulator.tools.types import Tool, ToolContext, ToolStatus
from moneypulator.trading.chart_intelligence import _ocr_engine_available

#: Value of Lin's Permission.FILES_READ ("files:read"), pinned from
#: origin/agent/lin-platform security/permissions.py @ 29959cd.
FILES_READ = "files:read"

_FILE_TOOL_PERMISSIONS = frozenset(
    {Permission.TOOLS_INVOKE.value, FILES_READ}
)


class ContractFixtureFileStore:
    """TEST-ONLY in-memory stand-in for Lin's FileIntake storage."""

    def __init__(self) -> None:
        self._files: dict[str, dict[str, Any]] = {}

    def add(self, file_id: str, *, name: str, mime: str, data: bytes,
            user_id: str) -> None:
        from moneypulator.common import utcnow

        self._files[file_id] = {
            "id": file_id,
            "name": name, "mime": mime, "data": data, "user_id": user_id,
            "size_bytes": len(data),
            "expires_at": utcnow() + timedelta(hours=1),
        }

    def open_owned(self, user_id: str, file_id: str) -> dict[str, Any]:
        record = self._files.get(file_id)
        if record is None or record["user_id"] != user_id:
            raise NotFoundError("file not found")
        return record

    def list_user_files(self, user_id: str) -> list[dict[str, Any]]:
        return [record for record in self._files.values()
                if record["user_id"] == user_id]


def _require_user(ctx: ToolContext) -> None:
    if ctx.user_id is None:
        raise InvalidInputError("file tools require an authenticated user")


class _ImageAnalyzeInput(BaseModel):
    file_id: str = Field(min_length=4, max_length=44)
    vision: bool = False   # contract @ 7a33d94: EXPLICIT CONSENT, default false


class LinFileImageAnalyzeContractFixture(Tool[_ImageAnalyzeInput]):
    """TEST-ONLY implementation of the file.image.analyze contract."""

    name = "file.image.analyze"
    description = (
        "TEST FIXTURE implementing the published file.image.analyze "
        "contract (pinned at origin/agent/lin-platform @ 29959cd)."
    )
    input_model = _ImageAnalyzeInput
    required_permissions = frozenset(
        {Permission.TOOLS_INVOKE.value, FILES_READ}
    )

    def __init__(self, store: ContractFixtureFileStore,
                 vision_responses: dict[str, str] | None = None) -> None:
        self._store = store
        self._vision_responses = vision_responses or {}

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: _ImageAnalyzeInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise InvalidInputError("file tools require an authenticated user")
        record = self._store.open_owned(ctx.user_id, payload.file_id)
        if not str(record["mime"]).startswith("image/"):
            raise InvalidInputError(
                f"stored file is {record['mime']}, not an image",
                details={"file_id": payload.file_id, "mime_type": record["mime"]},
            )
        data: bytes = record["data"]
        result = self._inspect_image(data)
        result["file_id"] = payload.file_id
        result["file_name"] = record["name"]

        canned = self._vision_responses.get(payload.file_id)
        result["visual_analysis"] = None
        result["vision_model"] = None
        result["routing_disclosure"] = (
            "no external model routing occurred for this request; "
            "only local deterministic processing (facts + OCR) ran"
        )
        result["uncertainty_note"] = (
            "Visual analysis unavailable: "
            + ("no free vision-capable model is healthy"
               if payload.vision else "not requested for this analysis")
            + "; conclusions above rely on deterministic image facts and "
              "verbatim OCR only."
        )
        if payload.vision and canned is not None:
            result["visual_analysis"] = canned
            result["vision_model"] = "fixture-vision-double"
            result["routing_disclosure"] = (
                "image content was sent to the FREE vision model "
                "fixture-vision-double via provider 'fixture' for analysis "
                "(explicitly requested); OCR text above remains the local "
                "verbatim ground truth"
            )
            result["uncertainty_note"] = (
                "Model observations carry the model's own uncertainty "
                "language; OCR text above is the verbatim ground truth. "
                "Prices/symbols are only reported when clearly legible."
            )
        return result

    @staticmethod
    def _inspect_image(data: bytes) -> dict[str, Any]:
        """Deterministic image facts + REAL OCR (same engine stack)."""
        import io

        from PIL import Image

        try:
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                detected_format = (image.format or "unknown").lower()
                mode = image.mode
        except Exception as exc:  # noqa: BLE001 - untrusted input
            raise InvalidInputError(f"cannot open image: {exc}") from exc
        available, _ = _ocr_engine_available()
        ocr_text = ""
        if available:
            import pytesseract

            with Image.open(io.BytesIO(data)) as image:
                ocr_text = pytesseract.image_to_string(image).strip()
        return {
            "format": detected_format,
            "width": width,
            "height": height,
            "mode": mode,
            "ocr_text": ocr_text,
            "ocr_available": available,
        }


class _FileIdInput(BaseModel):
    file_id: str = Field(min_length=4, max_length=44)


class _FileListInput(BaseModel):
    pass


class LinFileListContractFixture(Tool[_FileListInput]):
    """TEST-ONLY implementation of the file.list contract."""

    name = "file.list"
    description = (
        "TEST FIXTURE implementing the published file.list contract "
        "(pinned at origin/agent/lin-platform @ 29959cd)."
    )
    input_model = _FileListInput
    required_permissions = frozenset(
        {Permission.TOOLS_INVOKE.value, FILES_READ}
    )

    def __init__(self, store: ContractFixtureFileStore) -> None:
        self._store = store

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: _FileListInput, ctx: ToolContext) -> dict[str, Any]:
        _require_user(ctx)
        rows = self._store.list_user_files(ctx.user_id)
        return {
            "count": len(rows),
            "files": [
                {
                    "file_id": record["id"],
                    "name": record["name"],
                    "mime_type": record["mime"],
                    "size_bytes": record["size_bytes"],
                    "expires_at": record["expires_at"].isoformat(),
                }
                for record in rows
            ],
        }


class _PdfExtractInput(_FileIdInput):
    max_pages: int = Field(default=50, ge=1, le=200)
    ocr: bool = True


class LinPdfExtractContractFixture(Tool[_PdfExtractInput]):
    """TEST-ONLY implementation of the file.pdf.extract contract.

    Uses the same real libraries the file-intelligence layer uses
    (pypdf for embedded text; pypdfium2 + pytesseract for scanned pages).
    """

    name = "file.pdf.extract"
    description = (
        "TEST FIXTURE implementing the published file.pdf.extract contract "
        "(pinned at origin/agent/lin-platform @ 29959cd)."
    )
    input_model = _PdfExtractInput
    required_permissions = _FILE_TOOL_PERMISSIONS

    def __init__(self, store: ContractFixtureFileStore) -> None:
        self._store = store

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: _PdfExtractInput, ctx: ToolContext) -> dict[str, Any]:
        _require_user(ctx)
        record = self._store.open_owned(ctx.user_id, payload.file_id)
        if record["mime"] != "application/pdf":
            raise InvalidInputError(
                f"stored file is {record['mime']}, not a PDF",
                details={"file_id": payload.file_id, "mime_type": record["mime"]},
            )
        result = _extract_pdf(record["data"], max_pages=payload.max_pages,
                              ocr_enabled=payload.ocr)
        result["file_id"] = payload.file_id
        result["file_name"] = record["name"]
        return result


class _DocumentExtractInput(_FileIdInput):
    max_rows: int = Field(default=500, ge=1, le=5000)


class LinDocumentExtractContractFixture(Tool[_DocumentExtractInput]):
    """TEST-ONLY implementation of the file.document.extract contract."""

    name = "file.document.extract"
    description = (
        "TEST FIXTURE implementing the published file.document.extract "
        "contract (pinned at origin/agent/lin-platform @ 29959cd)."
    )
    input_model = _DocumentExtractInput
    required_permissions = _FILE_TOOL_PERMISSIONS

    def __init__(self, store: ContractFixtureFileStore) -> None:
        self._store = store

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(
        self, payload: _DocumentExtractInput, ctx: ToolContext
    ) -> dict[str, Any]:
        _require_user(ctx)
        record = self._store.open_owned(ctx.user_id, payload.file_id)
        mime = record["mime"]
        if mime in {"text/plain", "text/markdown", "text/csv"}:
            result = _extract_text_document(record["data"], mime)
        elif mime.endswith("wordprocessingml.document"):
            result = _extract_docx(record["data"])
        elif mime.endswith("spreadsheetml.sheet"):
            result = _extract_xlsx(record["data"],
                                   max_rows_per_sheet=payload.max_rows)
        else:
            raise InvalidInputError(
                f"stored file type {mime} is not an extractable document; "
                "use file.pdf.extract or file.image.analyze",
                details={"mime_type": mime},
            )
        result["file_id"] = payload.file_id
        result["file_name"] = record["name"]
        return result


# --------------------------------------------------------------------------- #
# Real extraction implementations (same libraries as the file-intelligence
# layer; embedded in this TEST-ONLY fixture, never in production code).
# --------------------------------------------------------------------------- #

def _extract_pdf(data: bytes, *, max_pages: int, ocr_enabled: bool) -> dict[str, Any]:
    import io

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise InvalidInputError("encrypted PDFs are not supported")
    page_count = len(reader.pages)
    if page_count > max_pages:
        raise InvalidInputError(
            f"PDF has {page_count} pages (limit {max_pages}); split the file",
            details={"page_count": page_count, "limit": max_pages},
        )
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        ocr_used = False
        if ocr_enabled and len(text) < 24:
            ocr_text = _ocr_pdf_page(data, index)
            if ocr_text.strip():
                text = ocr_text.strip()
                ocr_used = True
        pages.append({
            "page": index, "text": text, "ocr_used": ocr_used,
            "char_count": len(text),
        })
    metadata = {}
    meta = reader.metadata or {}
    for key in ("/Title", "/Author", "/CreationDate"):
        if meta.get(key) is not None:
            metadata[str(key).lstrip("/")] = str(meta[key])
    return {
        "format": "pdf", "page_count": page_count, "metadata": metadata,
        "pages": pages, "ocr_available": _ocr_available(),
        "note": "text is embedded text unless a page is marked ocr_used",
    }


def _ocr_pdf_page(data: bytes, page_number: int) -> str:
    try:
        import io

        import pypdfium2 as pdfium
        import pytesseract

        pdf = pdfium.PdfDocument(io.BytesIO(data))
        bitmap = pdf[page_number - 1].render(scale=2.0)
        image = bitmap.to_pil()
        return pytesseract.image_to_string(image)
    except Exception:  # noqa: BLE001 - best-effort in the fixture
        return ""


def _ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401

        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001
        return False


def _extract_text_document(data: bytes, mime_type: str) -> dict[str, Any]:
    import csv
    import io

    text = data.decode("utf-8")
    if mime_type == "text/csv":
        rows = list(csv.reader(io.StringIO(text)))
        return {
            "format": "csv", "row_count": len(rows),
            "rows": [{"row": i + 1, "cells": row}
                     for i, row in enumerate(rows)][:500],
            "note": "first 500 rows; row numbers are 1-based anchors",
        }
    kind = "markdown" if mime_type == "text/markdown" else "txt"
    lines = text.splitlines()
    return {
        "format": kind, "line_count": len(lines),
        "lines": [{"line": i + 1, "text": line}
                  for i, line in enumerate(lines)][:2000],
        "note": "first 2000 lines; line numbers are 1-based anchors",
    }


def _extract_docx(data: bytes) -> dict[str, Any]:
    import io

    from docx import Document

    document = Document(io.BytesIO(data))
    blocks = []
    for index, paragraph in enumerate(document.paragraphs, start=1):
        if not paragraph.text.strip():
            continue
        blocks.append({
            "index": index, "text": paragraph.text,
            "style": paragraph.style.name if paragraph.style else "Normal",
            "is_heading": (
                paragraph.style is not None
                and paragraph.style.name.startswith("Heading")
            ),
        })
    return {"format": "docx", "block_count": len(blocks), "blocks": blocks[:1000]}


def _extract_xlsx(data: bytes, *, max_rows_per_sheet: int) -> dict[str, Any]:
    import io

    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = []
    for name in workbook.sheetnames:
        sheet = workbook[name]
        rows: list[list[Any]] = []
        for row in sheet.iter_rows(values_only=True):
            if all(cell is None for cell in row):
                continue
            rows.append(["" if cell is None else str(cell) for cell in row])
            if len(rows) >= max_rows_per_sheet:
                break
        sheets.append({
            "sheet": name, "row_count": len(rows),
            "rows": [{"row": i + 1, "cells": cells}
                     for i, cells in enumerate(rows)],
        })
    return {"format": "xlsx", "sheet_count": len(sheets), "sheets": sheets}
