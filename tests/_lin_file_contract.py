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

from typing import Any

from pydantic import BaseModel, Field

from moneypulator.errors import InvalidInputError, NotFoundError
from moneypulator.security.permissions import Permission
from moneypulator.tools.types import Tool, ToolContext, ToolStatus
from moneypulator.trading.chart_intelligence import _ocr_engine_available

#: Value of Lin's Permission.FILES_READ ("files:read"), pinned from
#: origin/agent/lin-platform security/permissions.py @ 29959cd.
FILES_READ = "files:read"


class ContractFixtureFileStore:
    """TEST-ONLY in-memory stand-in for Lin's FileIntake storage."""

    def __init__(self) -> None:
        self._files: dict[str, dict[str, Any]] = {}

    def add(self, file_id: str, *, name: str, mime: str, data: bytes,
            user_id: str) -> None:
        self._files[file_id] = {
            "name": name, "mime": mime, "data": data, "user_id": user_id,
        }

    def open_owned(self, user_id: str, file_id: str) -> dict[str, Any]:
        record = self._files.get(file_id)
        if record is None or record["user_id"] != user_id:
            raise NotFoundError("file not found")
        return record


class _ImageAnalyzeInput(BaseModel):
    file_id: str = Field(min_length=4, max_length=44)
    vision: bool = True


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
        result["uncertainty_note"] = (
            "Visual analysis unavailable: "
            + ("no free vision-capable model is healthy"
               if payload.vision else "disabled for this request")
            + "; conclusions above rely on deterministic image facts and "
              "verbatim OCR only."
        )
        if payload.vision and canned is not None:
            result["visual_analysis"] = canned
            result["vision_model"] = "fixture-vision-double"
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
