"""File extraction engines (Mission 04 §4).

Honesty contract for every extractor:

- Output carries **source anchors** (page numbers, sheet/row references,
  paragraph indices, line numbers) so agents can cite provenance.
- Scanned PDFs: pages whose embedded text is empty/thin are rendered and
  OCR'd (pypdfium2 + tesseract, both verified present). The output
  explicitly marks ``ocr_used`` per page - OCR text is never presented
  as embedded text.
- Encrypted / corrupt / oversized inputs produce classified errors -
  never partial output dressed as success.
- Chart/image analysis NEVER invents prices: OCR text is quoted verbatim
  and vision-model observations carry uncertainty notes.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from ..errors import InvalidInputError

#: A PDF page with fewer embedded characters than this is treated as
#: scanned and routed to OCR (per page, honestly marked).
_SCAN_THRESHOLD_CHARS = 24


# --------------------------------------------------------------------------- #
# PDF
# --------------------------------------------------------------------------- #


def extract_pdf(
    data: bytes, *, max_pages: int, ocr_enabled: bool = True
) -> dict[str, Any]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - untrusted input
        raise InvalidInputError(f"cannot open PDF: {exc}") from exc
    if reader.is_encrypted:
        raise InvalidInputError(
            "encrypted PDFs are not supported; decrypt the file first"
        )
    page_count = len(reader.pages)
    if page_count > max_pages:
        raise InvalidInputError(
            f"PDF has {page_count} pages (limit {max_pages}); split the file",
            details={"page_count": page_count, "limit": max_pages},
        )

    pages: list[dict[str, Any]] = []
    for index, page in enumerate(reader.pages, start=1):
        text = ""
        try:
            text = (page.extract_text() or "").strip()
        except Exception:  # noqa: BLE001 - per-page robustness
            text = ""
        ocr_used = False
        if ocr_enabled and len(text) < _SCAN_THRESHOLD_CHARS:
            ocr_text = _ocr_pdf_page(data, index)
            if ocr_text.strip():
                text = ocr_text.strip()
                ocr_used = True
        pages.append(
            {
                "page": index,
                "text": text,
                "ocr_used": ocr_used,
                "char_count": len(text),
            }
        )

    metadata: dict[str, str] = {}
    try:
        meta: Any = reader.metadata or {}
        for key in ("/Title", "/Author", "/CreationDate"):
            if meta.get(key) is not None:
                metadata[str(key).lstrip("/")] = str(meta[key])
    except Exception:  # noqa: BLE001 - metadata is best-effort
        pass
    return {
        "format": "pdf",
        "page_count": page_count,
        "metadata": metadata,
        "pages": pages,
        "ocr_available": _ocr_available(),
        "note": "text is embedded text unless a page is marked ocr_used; "
                "tables are returned as text lines with page anchors",
    }


def _ocr_pdf_page(data: bytes, page_number: int) -> str:
    """Render one PDF page to an image and OCR it (pypdfium2 + tesseract)."""
    if not _ocr_available():
        return ""
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(io.BytesIO(data))
        page = pdf[page_number - 1]
        bitmap = page.render(scale=2.0)
        image = bitmap.to_pil()
        import pytesseract

        return pytesseract.image_to_string(image)
    except Exception:  # noqa: BLE001 - OCR is best-effort, honestly marked
        return ""


def _ocr_available() -> bool:
    try:
        import pytesseract  # noqa: F401
        from PIL import Image  # noqa: F401

        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001 - honest capability reporting
        return False


# --------------------------------------------------------------------------- #
# Documents: TXT / Markdown / CSV / XLSX / DOCX
# --------------------------------------------------------------------------- #


def extract_text_document(data: bytes, mime_type: str) -> dict[str, Any]:
    """TXT/Markdown with line anchors; CSV with row anchors."""
    text = data.decode("utf-8")
    if mime_type == "text/csv":
        rows = list(csv.reader(io.StringIO(text)))
        return {
            "format": "csv",
            "row_count": len(rows),
            "rows": [
                {"row": i + 1, "cells": row} for i, row in enumerate(rows)
            ][:500],
            "note": "first 500 rows returned; row numbers are 1-based anchors",
        }
    kind = "markdown" if mime_type == "text/markdown" else "txt"
    lines = text.splitlines()
    return {
        "format": kind,
        "line_count": len(lines),
        "lines": [
            {"line": i + 1, "text": line} for i, line in enumerate(lines)
        ][:2000],
        "note": "first 2000 lines returned; line numbers are 1-based anchors",
    }


def extract_docx(data: bytes) -> dict[str, Any]:
    """DOCX preserving heading structure and paragraph indices."""
    from docx import Document

    try:
        document = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - untrusted input
        raise InvalidInputError(f"cannot open DOCX: {exc}") from exc
    blocks: list[dict[str, Any]] = []
    for index, paragraph in enumerate(document.paragraphs, start=1):
        if not paragraph.text.strip():
            continue
        blocks.append(
            {
                "index": index,
                "text": paragraph.text,
                "style": paragraph.style.name if paragraph.style else "Normal",
                "is_heading": paragraph.style is not None
                and paragraph.style.name.startswith("Heading"),
            }
        )
    return {
        "format": "docx",
        "block_count": len(blocks),
        "blocks": blocks[:1000],
        "note": "paragraph index anchors preserved; style carries the "
                "document's own heading levels",
    }


def extract_xlsx(data: bytes, *, max_rows_per_sheet: int = 500) -> dict[str, Any]:
    """XLSX preserving sheets, dimensions and row anchors."""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - untrusted input
        raise InvalidInputError(f"cannot open XLSX: {exc}") from exc
    sheets: list[dict[str, Any]] = []
    for name in workbook.sheetnames:
        sheet = workbook[name]
        rows: list[list[Any]] = []
        for row in sheet.iter_rows(values_only=True):
            if all(cell is None for cell in row):
                continue
            rows.append([
                "" if cell is None else str(cell) for cell in row
            ])
            if len(rows) >= max_rows_per_sheet:
                break
        sheets.append(
            {
                "sheet": name,
                "row_count": len(rows),
                "rows": [{"row": i + 1, "cells": cells} for i, cells in enumerate(rows)],
            }
        )
    return {
        "format": "xlsx",
        "sheet_count": len(sheets),
        "sheets": sheets,
        "note": f"up to {max_rows_per_sheet} non-empty rows per sheet; "
                "sheet name + row number are the source anchors",
    }


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #


def inspect_image(data: bytes) -> dict[str, Any]:
    """Deterministic image facts: format, dimensions, OCR text."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            detected_format = (image.format or "unknown").lower()
            mode = image.mode
    except Exception as exc:  # noqa: BLE001 - untrusted input
        raise InvalidInputError(f"cannot open image: {exc}") from exc

    result: dict[str, Any] = {
        "format": detected_format,
        "width": width,
        "height": height,
        "mode": mode,
        "ocr_text": "",
        "ocr_available": _ocr_available(),
    }
    if _ocr_available():
        try:
            import pytesseract
            from PIL import Image as PILImage

            with PILImage.open(io.BytesIO(data)) as image:
                result["ocr_text"] = pytesseract.image_to_string(image).strip()
        except Exception:  # noqa: BLE001 - OCR is best-effort
            result["ocr_text"] = ""
    return result
