"""File tools: PDF/document/image understanding through the tool contract.

Every tool is user-scoped (files belong to the calling principal),
permission-checked, audited and recorded by the ToolRegistry pipeline.
Image visual analysis routes to a vision-capable FREE model when
available and honestly falls back to OCR-only with a disclosed
limitation otherwise - never a fabricated description.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from ...ai.contracts import TaskKind
from ...errors import InvalidInputError
from ...files.extract import (
    extract_docx,
    extract_pdf,
    extract_text_document,
    extract_xlsx,
    inspect_image,
)
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus

if TYPE_CHECKING:
    from ...config import Settings
    from ...files.intake import FileIntake


class _FileToolMixin:
    """Shared plumbing for file tools (NOT a Tool subclass: each concrete
    tool inherits Tool[ItsOwnInput] directly for LSP-clean typing)."""

    required_permissions: frozenset[str] = frozenset(
        {Permission.TOOLS_INVOKE.value, Permission.FILES_READ.value}
    )

    def __init__(self, intake: FileIntake, settings: Settings) -> None:
        self._intake = intake
        self._settings = settings

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def _load(self, ctx: ToolContext, file_id: str) -> tuple[Any, bytes]:
        if ctx.user_id is None:
            raise InvalidInputError("file tools require an authenticated user")
        return self._intake.open_owned(ctx.db, user_id=ctx.user_id, file_id=file_id)


class _FileInput(BaseModel):
    file_id: str = Field(min_length=4, max_length=44)


class PdfExtractInput(_FileInput):
    max_pages: int = Field(default=50, ge=1, le=200)
    ocr: bool = Field(default=True, description="OCR scanned pages (honestly marked)")


class PdfExtractTool(_FileToolMixin, Tool[PdfExtractInput]):
    name = "file.pdf.extract"
    description = (
        "Extract text, page metadata and per-page anchors from a stored PDF. "
        "Scanned pages are OCR'd and explicitly marked ocr_used; encrypted, "
        "corrupt and oversized files fail honestly."
    )
    input_model = PdfExtractInput

    def invoke(self, payload: PdfExtractInput, ctx: ToolContext) -> dict[str, Any]:
        row, data = self._load(ctx, payload.file_id)
        if row.mime_type != "application/pdf":
            raise InvalidInputError(
                f"stored file is {row.mime_type}, not a PDF",
                details={"file_id": payload.file_id, "mime_type": row.mime_type},
            )
        result = extract_pdf(
            data,
            max_pages=min(payload.max_pages, self._settings.files_max_pages),
            ocr_enabled=payload.ocr,
        )
        result["file_id"] = row.id
        result["file_name"] = row.declared_name
        return result


class DocumentExtractInput(_FileInput):
    max_rows: int = Field(default=500, ge=1, le=5000)


class DocumentExtractTool(_FileToolMixin, Tool[DocumentExtractInput]):
    name = "file.document.extract"
    description = (
        "Extract structured content from TXT/Markdown/CSV/XLSX/DOCX with "
        "source anchors (line numbers, sheet+row references, paragraph "
        "indices, heading levels)."
    )
    input_model = DocumentExtractInput

    def invoke(self, payload: DocumentExtractInput, ctx: ToolContext) -> dict[str, Any]:
        row, data = self._load(ctx, payload.file_id)
        result: dict[str, Any]
        if row.mime_type in {"text/plain", "text/markdown", "text/csv"}:
            result = extract_text_document(data, row.mime_type)
        elif row.mime_type.endswith("wordprocessingml.document"):
            result = extract_docx(data)
        elif row.mime_type.endswith("spreadsheetml.sheet"):
            result = extract_xlsx(data, max_rows_per_sheet=payload.max_rows)
        else:
            raise InvalidInputError(
                f"stored file type {row.mime_type} is not an extractable "
                "document; use file.pdf.extract or file.image.analyze",
                details={"mime_type": row.mime_type},
            )
        result["file_id"] = row.id
        result["file_name"] = row.declared_name
        return result


class ImageAnalyzeInput(_FileInput):
    vision: bool = Field(
        default=False,
        description=(
            "EXPLICIT CONSENT: also send this image to the free vision "
            "model for analysis. Default false - without this flag the "
            "image NEVER leaves local deterministic processing (facts + "
            "OCR), and the response says so in routing_disclosure."
        ),
    )


class ImageAnalyzeTool(_FileToolMixin, Tool[ImageAnalyzeInput]):
    name = "file.image.analyze"
    description = (
        "Analyze a stored image: deterministic facts (format, dimensions), "
        "verbatim OCR text, and optional vision-model observations with "
        "uncertainty notes. Never invents prices or symbols."
    )
    input_model = ImageAnalyzeInput

    def __init__(self, intake: FileIntake, settings: Settings, ai_service) -> None:
        super().__init__(intake, settings)
        self._ai_service = ai_service

    def invoke(self, payload: ImageAnalyzeInput, ctx: ToolContext) -> dict[str, Any]:
        row, data = self._load(ctx, payload.file_id)
        if not row.mime_type.startswith("image/"):
            raise InvalidInputError(
                f"stored file is {row.mime_type}, not an image",
                details={"file_id": payload.file_id, "mime_type": row.mime_type},
            )
        result = inspect_image(data)
        result["file_id"] = row.id
        result["file_name"] = row.declared_name

        result["visual_analysis"] = None
        result["vision_model"] = None
        result["uncertainty_note"] = (
            "Visual analysis unavailable: "
            + ("no free vision-capable model is healthy"
               if payload.vision else "not requested for this analysis")
            + "; conclusions above rely on deterministic image facts and "
              "verbatim OCR only."
        )
        # Routing disclosure (Mission 05 §3): the caller always sees
        # whether the file content left local processing, and where to.
        result["routing_disclosure"] = (
            "no external model routing occurred for this request; "
            "only local deterministic processing (facts + OCR) ran"
        )
        if payload.vision:
            try:
                analysis, turn = self._ai_service.run_turn(
                    ctx.db,
                    user_id=ctx.user_id,
                    agent_id="image-analyzer",
                    messages=[
                        {"role": "system", "content": _VISION_SYSTEM_PROMPT},
                        {"role": "user", "content": _vision_user_prompt(result)},
                    ],
                    capabilities=frozenset({"vision"}),
                    task_kind=TaskKind.VISION,
                    timeout_seconds=ctx.settings.ai_default_timeout_seconds,
                )
                result["visual_analysis"] = analysis.text
                result["vision_model"] = turn.model_id
                result["routing_disclosure"] = (
                    f"image content was sent to the FREE vision model "
                    f"{turn.model_id} via provider '{analysis.provider}' "
                    "for analysis (explicitly requested); OCR text above "
                    "remains the local verbatim ground truth"
                )
                result["uncertainty_note"] = (
                    "Model observations carry the model's own uncertainty "
                    "language; OCR text above is the verbatim ground truth. "
                    "Prices/symbols are only reported when clearly legible."
                )
            except Exception:  # noqa: BLE001 - vision is an honest extra
                result["routing_disclosure"] = (
                    "vision analysis was requested but no free "
                    "vision-capable model is currently available; no "
                    "external routing occurred"
                )
        return result


_VISION_SYSTEM_PROMPT = (
    "You analyze images for a trading-intelligence platform under strict "
    "anti-hallucination rules. Describe ONLY what is clearly visible. "
    "Quote any text, symbols, numbers or axis values VERBATIM. If a value "
    "is blurry, partially visible or ambiguous, say so explicitly instead "
    "of guessing. NEVER invent prices, timeframes, symbols or trends that "
    "you cannot clearly read. End with a line 'UNCERTAINTY:' summarizing "
    "what you could not determine."
)


def _vision_user_prompt(facts: dict[str, Any]) -> str:
    ocr = facts.get("ocr_text", "")
    return (
        "Deterministic facts: format={format}, size={width}x{height}px.\n"
        "OCR ground truth (verbatim, may be empty):\n{ocr}\n\n"
        "Describe the image following the anti-hallucination rules."
    ).format(
        format=facts.get("format"), width=facts.get("width"),
        height=facts.get("height"), ocr=ocr or "(none)",
    )


class FileListInput(BaseModel):
    pass


class FileListTool(Tool[FileListInput]):
    name = "file.list"
    description = "List the calling user's stored files with detected types."
    input_model = FileListInput
    required_permissions: frozenset[str] = frozenset(
        {Permission.TOOLS_INVOKE.value, Permission.FILES_READ.value}
    )

    def __init__(self, intake: FileIntake) -> None:
        self._intake = intake

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: FileListInput, ctx: ToolContext) -> dict[str, Any]:
        if ctx.user_id is None:
            raise InvalidInputError("file tools require an authenticated user")
        rows = self._intake.list_user_files(ctx.db, user_id=ctx.user_id)
        return {
            "count": len(rows),
            "files": [
                {
                    "file_id": row.id,
                    "name": row.declared_name,
                    "mime_type": row.mime_type,
                    "size_bytes": row.size_bytes,
                    "expires_at": row.expires_at.isoformat()
                    if row.expires_at else None,
                }
                for row in rows
            ],
        }
