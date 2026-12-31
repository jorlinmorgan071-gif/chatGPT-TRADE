"""File intelligence and data safety (Mission 05 §3).

Decompression bombs, path traversal, cross-user isolation on every file
tool, mixed embedded/OCR provenance, vision routing consent + disclosure
and retention/purge of physical bytes. Real bytes crafted in-memory; the
only test double is the recording vision-AI stub (clearly named).
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from .conftest import auth


def upload(client, user, *, content: bytes, name: str):
    return client.post(
        "/api/v1/files", headers=auth(user),
        files={"file": (name, content)},
    )


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user),
        json={"input": payload},
    )


def _png_bytes() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (24, 24), "blue").save(buffer, "PNG")
    return buffer.getvalue()


def _real_docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("Contract Terms", level=1)
    document.add_paragraph("lot size 100000")
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Decompression bombs (Mission 05 §3)
# --------------------------------------------------------------------------- #


class TestDecompressionBombs:
    def _zip_with(self, members: list[tuple[str, bytes]]) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in members:
                zf.writestr(name, data)
        return buffer.getvalue()

    def test_high_ratio_member_rejected(self, client, alice):
        """A tiny archive whose member expands >200x is a bomb."""
        bomb = self._zip_with([
            ("word/document.xml", b"<w:document/>"),  # docx structure
            ("word/payload.bin", b"\x00" * (2 * 1024 * 1024)),  # 2 MiB zeros
        ])
        response = upload(client, alice, content=bomb, name="bomb.docx")
        assert response.status_code == 422
        assert "decompression bomb" in response.json()["error"]["message"]
        assert "ratio" in response.json()["error"]["message"]

    def test_total_uncompressed_cap_rejected(self, client, alice):
        """Members summing past the 64 MiB declared cap are rejected
        BEFORE any decompression."""
        bomb = self._zip_with([
            ("word/document.xml", b"<w:document/>"),
            ("word/a.bin", b"\x00" * (40 * 1024 * 1024)),
            ("word/b.bin", b"\x00" * (40 * 1024 * 1024)),
        ])
        response = upload(client, alice, content=bomb, name="bomb.docx")
        assert response.status_code == 422
        assert "uncompressed" in response.json()["error"]["message"]

    def test_member_count_cap_rejected(self, client, alice):
        bomb = self._zip_with(
            [("word/document.xml", b"<w:document/>")]
            + [(f"word/f{i}.xml", b"x") for i in range(600)]
        )
        response = upload(client, alice, content=bomb, name="bomb.docx")
        assert response.status_code == 422
        assert "members" in response.json()["error"]["message"]

    def test_legitimate_docx_still_accepted(self, client, alice):
        """The caps must not reject real documents (regression)."""
        response = upload(
            client, alice, content=_real_docx_bytes(), name="contract.docx"
        )
        assert response.status_code == 201
        assert response.json()["mime_type"].endswith(
            "wordprocessingml.document"
        )

    def test_plain_zip_without_ooxml_structure_still_rejected(
        self, client, alice
    ):
        bomb = self._zip_with([("misc.txt", b"hello")])
        response = upload(client, alice, content=bomb, name="data.zip")
        assert response.status_code == 422
        assert "not a supported document format" in (
            response.json()["error"]["message"]
        )


# --------------------------------------------------------------------------- #
# Path traversal
# --------------------------------------------------------------------------- #


class TestPathTraversal:
    def test_traversal_filename_never_reaches_the_filesystem(
        self, client, alice, session_factory, tmp_path
    ):
        """The declared name is metadata only; storage uses random keys
        under per-user directories - ../../ names must not escape."""
        before = sorted(
            p.name for p in Path(client.app.state.settings.files_root).iterdir()
        )
        response = upload(
            client, alice,
            content=b"hello world",
            name="../../../../etc/passwd",
        )
        assert response.status_code == 201
        root = Path(client.app.state.settings.files_root)
        after = sorted(p.name for p in root.iterdir())
        # Exactly one new per-user directory appeared; nothing outside.
        new = [d for d in after if d not in before]
        assert len(new) == 1
        user_dir = root / new[0]
        stored = list(user_dir.iterdir())
        assert len(stored) == 1
        assert stored[0].name.startswith("sto_")
        assert stored[0].name.endswith(".txt")
        # And the stored file is inside the root, not at /etc:
        assert "/etc" not in str(stored[0].resolve())

    def test_uploaded_traversal_docx_is_stored_with_random_key(
        self, client, alice, session_factory
    ):
        response = upload(
            client, alice,
            content=_real_docx_bytes(),
            name="../../../outside.docx",
        )
        assert response.status_code == 201
        listing = client.get("/api/v1/files", headers=auth(alice)).json()
        assert listing["items"][0]["name"] == "../../../outside.docx"
        # Storage key is user-scoped + random (checked via the DB row -
        # it is deliberately NOT exposed through the listing API):
        with session_factory() as db:
            from sqlalchemy import select

            from moneypulator.db.models import StoredFile
            row = db.scalar(select(StoredFile).where(
                StoredFile.declared_name == "../../../outside.docx"
            ))
            assert "/" in row.storage_key
            assert row.storage_key.split("/")[-1].startswith("sto_")
            assert ".." not in row.storage_key


# --------------------------------------------------------------------------- #
# Cross-user isolation on EVERY file tool
# --------------------------------------------------------------------------- #


class TestCrossUserIsolation:
    @pytest.fixture()
    def alice_files(self, client, alice):
        text = upload(client, alice, content=b"page one text", name="a.txt")
        docx = upload(client, alice, content=_real_docx_bytes(), name="a.docx")
        png = upload(client, alice, content=_png_bytes(), name="a.png")
        assert text.status_code == docx.status_code == png.status_code == 201
        return {
            "text": text.json()["file_id"],
            "docx": docx.json()["file_id"],
            "png": png.json()["file_id"],
        }

    def test_other_user_cannot_read_any_file_tool(
        self, client, alice, bob, alice_files
    ):
        cases = [
            ("file.document.extract", {"file_id": alice_files["text"]}),
            ("file.document.extract", {"file_id": alice_files["docx"]}),
            ("file.image.analyze", {"file_id": alice_files["png"]}),
            ("file.pdf.extract", {"file_id": alice_files["text"]}),
        ]
        for tool, payload in cases:
            response = invoke(client, bob, tool, payload)
            assert response.status_code == 404, (
                f"{tool} must not leak other users' files "
                f"(got {response.status_code})"
            )

    def test_listing_shows_only_own_files(
        self, client, alice, bob, alice_files
    ):
        bob_listing = client.get("/api/v1/files", headers=auth(bob)).json()
        bob_ids = {f["file_id"] for f in bob_listing["items"]}
        assert not (bob_ids & set(alice_files.values()))
        alice_listing = client.get("/api/v1/files", headers=auth(alice)).json()
        alice_ids = {f["file_id"] for f in alice_listing["items"]}
        assert set(alice_files.values()) <= alice_ids

    def test_other_user_cannot_purge(
        self, client, alice, bob, alice_files
    ):
        response = client.delete(
            f"/api/v1/files/{alice_files['text']}",
            headers=auth(bob),
        )
        assert response.status_code == 404
        listing = client.get("/api/v1/files", headers=auth(alice)).json()
        assert alice_files["text"] in {
            f["file_id"] for f in listing["items"]
        }


# --------------------------------------------------------------------------- #
# Embedded vs OCR provenance stays distinct
# --------------------------------------------------------------------------- #


class TestMixedPdfProvenance:
    def test_mixed_pdf_keeps_embedded_and_ocr_pages_distinct(
        self, client, alice
    ):
        """Page 1 carries embedded text; page 2 is image-only (OCR).
        Each page keeps its own provenance flag - embedded and OCR text
        are never silently mixed. The document is a REAL merge of the
        two proven builders via pypdf (valid xref by construction)."""
        from pypdf import PdfReader, PdfWriter

        from .test_files import _image_only_pdf, _minimal_pdf_with_text

        embedded = PdfReader(io.BytesIO(
            _minimal_pdf_with_text(
                "Embedded text page one with plenty of characters here"
            )
        ))
        scanned = PdfReader(io.BytesIO(_image_only_pdf("EURUSD 1.0842")))
        writer = PdfWriter()
        for page in embedded.pages:
            writer.add_page(page)
        for page in scanned.pages:
            writer.add_page(page)
        buffer = io.BytesIO()
        writer.write(buffer)

        upload_response = upload(
            client, alice, content=buffer.getvalue(), name="mixed.pdf"
        )
        assert upload_response.status_code == 201, upload_response.text
        file_id = upload_response.json()["file_id"]

        response = invoke(
            client, alice, "file.pdf.extract", {"file_id": file_id}
        )
        assert response.status_code == 200, response.text
        pages = response.json()["output"]["pages"]
        assert len(pages) == 2
        # Page 1: embedded text, never marked as OCR.
        assert pages[0]["ocr_used"] is False
        assert "Embedded text" in pages[0]["text"]
        # Page 2: image-only, recovered by OCR and EXPLICITLY marked.
        assert pages[1]["ocr_used"] is True
        assert "1.0842" in pages[1]["text"]


# --------------------------------------------------------------------------- #
# Vision routing consent and disclosure (Mission 05 §3)
# --------------------------------------------------------------------------- #


class RecordingVisionAI:
    """TEST-ONLY recording double for the image tool's AI service."""

    def __init__(self) -> None:
        self.calls = 0

    def run_turn(self, *args, **kwargs):
        from moneypulator.ai.contracts import (
            AITurnRecord,
            CompletionResult,
            UsageMetadata,
        )

        self.calls += 1
        result = CompletionResult(
            text="a blue square image",
            provider="stub-vision",
            model_id="stub-vision-model",
            usage=UsageMetadata(prompt_tokens=3, completion_tokens=3),
            latency_ms=1,
        )
        record = AITurnRecord(
            trace_id="trc_vision_stub",
            user_id=kwargs.get("user_id"),
            agent_id="image-analyzer",
            provider="stub-vision",
            model_id="stub-vision-model",
            status="succeeded",
        )
        return result, record


class TestVisionConsentAndDisclosure:
    @pytest.fixture()
    def recording_ai(self, client, monkeypatch):
        tool = client.app.state.tools.get("file.image.analyze")
        recorder = RecordingVisionAI()
        monkeypatch.setattr(tool, "_ai_service", recorder)
        return recorder

    def test_default_is_no_external_routing(self, client, alice, recording_ai):
        """Without an explicit vision=true, the image NEVER leaves local
        processing - and the response says so."""
        upload_response = upload(
            client, alice, content=_png_bytes(), name="chart.png"
        )
        file_id = upload_response.json()["file_id"]
        response = invoke(
            client, alice, "file.image.analyze", {"file_id": file_id}
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert recording_ai.calls == 0, (
            "no AI call may happen without explicit vision consent"
        )
        assert output["visual_analysis"] is None
        assert "no external model routing" in output["routing_disclosure"]

    def test_explicit_consent_routes_and_discloses(self, client, alice, recording_ai):
        upload_response = upload(
            client, alice, content=_png_bytes(), name="chart.png"
        )
        file_id = upload_response.json()["file_id"]
        response = invoke(
            client, alice, "file.image.analyze",
            {"file_id": file_id, "vision": True},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert recording_ai.calls == 1
        assert output["visual_analysis"] == "a blue square image"
        assert output["vision_model"] == "stub-vision-model"
        assert "stub-vision-model" in output["routing_disclosure"]
        assert "sent to" in output["routing_disclosure"]

    def test_vision_failure_discloses_no_routing_occurred(
        self, client, alice, monkeypatch
    ):
        class FailingVisionAI:
            def run_turn(self, *args, **kwargs):
                raise RuntimeError("no healthy free vision model")

        tool = client.app.state.tools.get("file.image.analyze")
        monkeypatch.setattr(tool, "_ai_service", FailingVisionAI())
        upload_response = upload(
            client, alice, content=_png_bytes(), name="chart.png"
        )
        file_id = upload_response.json()["file_id"]
        response = invoke(
            client, alice, "file.image.analyze",
            {"file_id": file_id, "vision": True},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["visual_analysis"] is None
        assert "no external routing occurred" in output["routing_disclosure"]
        assert "OCR" in output["uncertainty_note"]


# --------------------------------------------------------------------------- #
# Retention / purge removes the physical bytes
# --------------------------------------------------------------------------- #


class TestRetentionPurge:
    def test_purge_deletes_bytes_and_row_reference(
        self, client, alice, session_factory
    ):
        upload_response = upload(
            client, alice, content=b"temporary content", name="temp.txt"
        )
        file_id = upload_response.json()["file_id"]
        with session_factory() as db:
            from sqlalchemy import select

            from moneypulator.db.models import StoredFile
            row = db.scalar(select(StoredFile).where(StoredFile.id == file_id))
            storage_path = Path(client.app.state.settings.files_root) / (
                row.storage_key
            )
        assert storage_path.exists()

        response = client.delete(
            f"/api/v1/files/{file_id}", headers=auth(alice)
        )
        assert response.status_code == 204

        assert not storage_path.exists(), "physical bytes must be deleted"
        listing = client.get("/api/v1/files", headers=auth(alice)).json()
        assert file_id not in {f["file_id"] for f in listing["items"]}
        with session_factory() as db:
            row = db.scalar(select(StoredFile).where(StoredFile.id == file_id))
            assert row.purged_at is not None
            # Reading a purged file is impossible:
            response = invoke(
                client, alice, "file.document.extract", {"file_id": file_id}
            )
            assert response.status_code == 404
