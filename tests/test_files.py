"""File infrastructure: secure intake, signature detection, extraction.

Everything here is real and deterministic: real signature validation
against crafted byte payloads, a real hand-written PDF with embedded
text, a REAL image-only PDF that exercises the OCR path (pypdfium2 +
tesseract), real DOCX/XLSX/CSV workbooks built in-memory. No test
doubles anywhere in this module.
"""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
from sqlalchemy import select

from moneypulator.common import utcnow
from moneypulator.db.models import EventRecord, StoredFile
from moneypulator.errors import InvalidInputError
from moneypulator.files.extract import (
    extract_docx,
    extract_pdf,
    extract_text_document,
    inspect_image,
)
from moneypulator.files.intake import FileIntake

from .conftest import auth


def upload(client, user, *, content: bytes, name: str):
    return client.post(
        "/api/v1/files", headers=auth(user),
        files={"file": (name, content)},
    )


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": payload}
    )


# --------------------------------------------------------------------------- #
# Signature validation (extensions never trusted)
# --------------------------------------------------------------------------- #


class TestSignatureValidation:
    def test_png_bytes_named_txt_detected_as_png(self, client, alice):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (10, 10), "red").save(buffer, "PNG")
        response = upload(
            client, alice, content=buffer.getvalue(), name="notes.txt"
        )
        assert response.status_code == 201
        assert response.json()["mime_type"] == "image/png"

    def test_text_bytes_named_png_rejected(self, client, alice):
        response = upload(
            client, alice, content=b"just plain text", name="chart.png"
        )
        assert response.status_code == 422
        assert "signature does not match" in response.json()["error"]["message"]

    def test_zip_without_ooxml_structure_rejected(self, client, alice):
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("readme.txt", "not a document")
        response = upload(
            client, alice, content=buffer.getvalue(), name="report.docx"
        )
        assert response.status_code == 422

    def test_size_limit_enforced_with_event(self, client, alice, session_factory):
        settings = client.app.state.settings
        big = b"x" * (settings.files_max_bytes + 1)
        response = upload(client, alice, content=big, name="big.txt")
        assert response.status_code == 422
        with session_factory() as db:
            rejected = list(db.scalars(select(EventRecord).where(
                EventRecord.name == "FILE_INTAKE_REJECTED"
            )))
        assert len(rejected) == 1
        assert rejected[0].payload["reason"] == "too_large"

    def test_accepted_upload_emits_event_and_hash(
        self, client, alice, session_factory
    ):
        response = upload(
            client, alice, content=b"hello world", name="note.txt"
        )
        assert response.status_code == 201
        payload = response.json()
        assert payload["mime_type"] == "text/plain"
        assert len(payload["sha256"]) == 64
        with session_factory() as db:
            accepted = list(db.scalars(select(EventRecord).where(
                EventRecord.name == "FILE_INTAKE_ACCEPTED"
            )))
        assert accepted[0].payload["file_id"] == payload["file_id"]


# --------------------------------------------------------------------------- #
# Ownership + lifecycle
# --------------------------------------------------------------------------- #


class TestIsolationAndLifecycle:
    def test_other_user_cannot_extract(self, client, alice, bob):
        uploaded = upload(client, alice, content=b"alice's secret", name="s.txt")
        file_id = uploaded.json()["file_id"]

        denied = invoke(client, bob, "file.document.extract",
                        {"file_id": file_id})
        assert denied.status_code == 404

    def test_files_permission_enforced(self, client, admin, alice):
        created = client.post(
            "/api/v1/auth/api-keys", headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "no-files",
                  "scopes": ["memory:read"]},
        ).json()
        headers = {"Authorization": f"Bearer {created['token']}"}
        response = client.post(
            "/api/v1/files", headers=headers,
            files={"file": ("a.txt", b"data")},
        )
        assert response.status_code == 403

    def test_expiry_purges_bytes_and_row(self, client, alice, tmp_path):
        upload(client, alice, content=b"ephemeral", name="e.txt")
        intake: FileIntake = client.app.state.file_intake

        # Age the row past its TTL, then force a sweep via another upload.
        with client.app.state.session_factory() as db:
            row = db.scalar(select(StoredFile).where(
                StoredFile.declared_name == "e.txt"
            ))
            storage_key = row.storage_key
            row.expires_at = utcnow() - timedelta(seconds=1)
            db.commit()
        assert (intake._root / storage_key).exists()
        upload(client, alice, content=b"trigger sweep", name="t.txt")

        with client.app.state.session_factory() as db:
            row = db.scalar(select(StoredFile).where(
                StoredFile.declared_name == "e.txt"
            ))
            assert row.status == "purged"
        assert not (intake._root / storage_key).exists()

    def test_delete_purges(self, client, alice):
        file_id = upload(client, alice, content=b"bye", name="b.txt").json()["file_id"]
        response = client.delete(f"/api/v1/files/{file_id}", headers=auth(alice))
        assert response.status_code == 204
        denied = invoke(client, alice, "file.document.extract",
                        {"file_id": file_id})
        assert denied.status_code == 404

    def test_listing_shows_own_files_only(self, client, alice, bob):
        upload(client, alice, content=b"a", name="mine.txt")
        upload(client, bob, content=b"b", name="bobs.txt")
        listing = client.get("/api/v1/files", headers=auth(alice)).json()
        names = [f["name"] for f in listing["items"]]
        assert names == ["mine.txt"]


# --------------------------------------------------------------------------- #
# PDF extraction (embedded text + REAL OCR path)
# --------------------------------------------------------------------------- #


def _minimal_pdf_with_text(text: str) -> bytes:
    """Hand-written single-page PDF with a real text object."""
    stream = f"BT /F1 18 Tf 72 700 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n"
        + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_at = out.tell()
    out.write(f"xref\n0 {len(objects)+1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n".encode()
    )
    return out.getvalue()


def _image_only_pdf(text: str) -> bytes:
    """REAL scanned-style PDF: rendered text image, no embedded text."""
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (600, 200), "white")
    ImageDraw.Draw(image).text((40, 80), text, fill="black")
    buffer = io.BytesIO()
    image.save(buffer, "PDF", resolution=72)
    return buffer.getvalue()


class TestPdfExtraction:
    def test_embedded_text_extracted_with_page_anchors(self, client, alice):
        # Long enough to clear the scanned-page threshold (24 chars)
        pdf = _minimal_pdf_with_text(
            "Hello Moneypulator PDF with plenty of embedded text content"
        )
        file_id = upload(client, alice, content=pdf, name="doc.pdf").json()["file_id"]
        response = invoke(client, alice, "file.pdf.extract",
                          {"file_id": file_id})
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["page_count"] == 1
        assert output["pages"][0]["page"] == 1
        assert "plenty of embedded text content" in output["pages"][0]["text"]
        assert output["pages"][0]["ocr_used"] is False

    def test_scanned_pdf_ocr_path_is_real_and_marked(self, client, alice):
        pdf = _image_only_pdf("GOLD 2345.60")
        file_id = upload(client, alice, content=pdf, name="scan.pdf").json()["file_id"]
        response = invoke(client, alice, "file.pdf.extract",
                          {"file_id": file_id})
        assert response.status_code == 200
        page = response.json()["output"]["pages"][0]
        # OCR genuinely ran: the text only exists as pixels.
        assert page["ocr_used"] is True
        assert "GOLD" in page["text"]
        assert "2345" in page["text"]

    def test_ocr_disable_leaves_scanned_page_empty_but_honest(
        self, client, alice
    ):
        pdf = _image_only_pdf("INVISIBLE 42")
        file_id = upload(client, alice, content=pdf, name="scan.pdf").json()["file_id"]
        response = invoke(client, alice, "file.pdf.extract",
                          {"file_id": file_id, "ocr": False})
        page = response.json()["output"]["pages"][0]
        assert page["ocr_used"] is False
        assert page["char_count"] == 0  # honest: nothing without OCR

    def test_wrong_type_rejected_by_pdf_tool(self, client, alice):
        file_id = upload(client, alice, content=b"plain", name="t.txt").json()["file_id"]
        response = invoke(client, alice, "file.pdf.extract",
                          {"file_id": file_id})
        assert response.status_code == 422
        assert "not a PDF" in response.json()["error"]["message"]

    def test_direct_extractor_rejects_oversized_page_counts(self):
        with pytest.raises(InvalidInputError):
            extract_pdf(_minimal_pdf_with_text("x"), max_pages=0)


# --------------------------------------------------------------------------- #
# Document extraction (TXT/MD/CSV/DOCX/XLSX)
# --------------------------------------------------------------------------- #


class TestDocumentExtraction:
    def test_txt_lines_with_anchors(self):
        result = extract_text_document(b"first\nsecond", "text/plain")
        assert result["format"] == "txt"
        assert result["lines"][1] == {"line": 2, "text": "second"}

    def test_csv_rows_with_anchors(self):
        result = extract_text_document(b"a,b\n1,2", "text/csv")
        assert result["rows"][1] == {"row": 2, "cells": ["1", "2"]}

    def test_docx_headings_preserved(self, client, alice):
        from docx import Document

        document = Document()
        document.add_heading("Trade Plan", level=1)
        document.add_paragraph("Buy the breakout.")
        buffer = io.BytesIO()
        document.save(buffer)
        file_id = upload(
            client, alice, content=buffer.getvalue(), name="plan.docx"
        ).json()["file_id"]
        response = invoke(client, alice, "file.document.extract",
                          {"file_id": file_id})
        output = response.json()["output"]
        assert output["format"] == "docx"
        heading = output["blocks"][0]
        assert heading["is_heading"] is True
        assert heading["text"] == "Trade Plan"

    def test_xlsx_sheets_and_rows_preserved(self, client, alice):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Positions"
        sheet.append(["instrument", "qty"])
        sheet.append(["EURUSD", "0.1"])
        buffer = io.BytesIO()
        workbook.save(buffer)
        file_id = upload(
            client, alice, content=buffer.getvalue(), name="book.xlsx"
        ).json()["file_id"]
        response = invoke(client, alice, "file.document.extract",
                          {"file_id": file_id})
        output = response.json()["output"]
        assert output["sheet_count"] == 1
        sheet_out = output["sheets"][0]
        assert sheet_out["sheet"] == "Positions"
        assert sheet_out["rows"][1]["cells"] == ["EURUSD", "0.1"]

    def test_direct_docx_on_garbage_is_honest(self):
        with pytest.raises(InvalidInputError):
            extract_docx(b"not a docx at all")


# --------------------------------------------------------------------------- #
# Image analysis (deterministic facts + OCR + disclosed vision limits)
# --------------------------------------------------------------------------- #


class TestImageAnalysis:
    def _chart_png(self) -> bytes:
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (400, 120), "white")
        draw = ImageDraw.Draw(image)
        draw.text((20, 20), "EURUSD 1.0842", fill="black")
        draw.line((20, 90, 380, 60), fill="blue", width=3)
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()

    def test_image_facts_and_verbatim_ocr(self, client, alice):
        file_id = upload(
            client, alice, content=self._chart_png(), name="chart.jpg"
        ).json()["file_id"]
        response = invoke(client, alice, "file.image.analyze",
                          {"file_id": file_id, "vision": False})
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["format"] == "png"  # signature beat the .jpg name
        assert output["width"] == 400 and output["height"] == 120
        assert "EURUSD" in output["ocr_text"]
        assert "1.0842" in output["ocr_text"]
        # Vision disabled: limitation is disclosed, never fabricated.
        assert output["visual_analysis"] is None
        assert "OCR only" in output["uncertainty_note"]

    def test_vision_unavailable_falls_back_with_disclosure(self, client, alice):
        file_id = upload(
            client, alice, content=self._chart_png(), name="chart.png"
        ).json()["file_id"]
        # No free vision model is healthy in the default test wiring
        # (vision requests route to the CLI provider which is unavailable
        # in CI) - the tool must disclose, not fabricate.
        response = invoke(client, alice, "file.image.analyze",
                          {"file_id": file_id, "vision": True})
        output = response.json()["output"]
        assert output["ocr_text"]  # deterministic OCR ground truth present
        assert "uncertainty_note" in output

    def test_inspect_image_rejects_non_images(self):
        with pytest.raises(InvalidInputError):
            inspect_image(b"definitely not an image")
