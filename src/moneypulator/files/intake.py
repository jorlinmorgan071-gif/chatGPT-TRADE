"""Secure file intake (Mission 04 §4).

Rules enforced here:

- **Extensions are never trusted.** The MIME type is determined by magic
  byte signature (+ structural ZIP inspection for OOXML), and only the
  detected type decides parsing. The client's declared name is stored
  for display only.
- **User isolation:** files are stored under per-user directories with
  random storage keys; every access path checks ownership.
- **Limits:** max file size and max page count (extraction-time) are
  enforced before any parsing.
- **Lifecycle:** every stored file has an expiry; expired files are
  purged (row + bytes) lazily on the next intake and on explicit delete.
- **Auditability:** every accept/rejection emits a catalogue event with
  the reason; rejections never write bytes to disk.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from ..common import new_id, utcnow
from ..db.models import StoredFile
from ..errors import InvalidInputError, NotFoundError
from ..events.ambient import bind_session
from ..events.contracts import EventName

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from ..config import Settings
    from ..events.bus import EventBus

#: Magic-byte signatures for format detection (order matters for ZIP).
_SIGNATURES: list[tuple[bytes, str]] = [
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"%PDF-", "application/pdf"),
]

_ZIP_MAGIC = b"PK\x03\x04"
_OOXML_CONTENT_SUFFIXES = {
    "word/": ("docx", "application/vnd.openxmlformats-officedocument."
                     "wordprocessingml.document"),
    "xl/": ("xlsx", "application/vnd.openxmlformats-officedocument."
                    "spreadsheetml.sheet"),
}

#: Detected type -> (safe suffix, text-decodable)
_TEXT_TYPES = {
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
}

#: Decompression-bomb caps for OOXML/ZIP containers (Mission 05 §3).
#: A crafted tiny archive may DECLARE gigantic members; these caps are
#: checked from the ZIP central directory BEFORE any member is
#: decompressed, so a bomb is rejected at intake, not during extraction.
_OOXML_MAX_MEMBERS = 512
_OOXML_MAX_TOTAL_UNCOMPRESSED = 64 * 1024 * 1024   # 64 MiB declared total
_OOXML_MAX_MEMBER_RATIO = 200                      # size / compressed-size


class FileIntake:
    def __init__(self, settings: Settings, bus: EventBus) -> None:
        self._settings = settings
        self._bus = bus
        self._root = Path(settings.files_root)
        self._root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ #
    # Detection
    # ------------------------------------------------------------------ #

    @staticmethod
    def detect_type(data: bytes, declared_name: str) -> tuple[str, str]:
        """Return (mime_type, safe_suffix) from signature + structure.

        Raises InvalidInputError for anything unrecognized.
        """
        for magic, mime in _SIGNATURES:
            if data.startswith(magic):
                suffix = {"image/png": ".png", "image/jpeg": ".jpeg",
                          "application/pdf": ".pdf"}[mime]
                return mime, suffix

        if data.startswith(_ZIP_MAGIC):
            # OOXML containers are ZIPs; identify by member directory.
            # Bomb caps are enforced from the central directory BEFORE
            # any member is decompressed (Mission 05 §3).
            from zipfile import ZipFile

            try:
                with ZipFile(_BytesReader(data)) as archive:
                    infos = archive.infolist()
            except Exception as exc:  # noqa: BLE001 - untrusted input
                raise InvalidInputError(
                    f"ZIP-based file could not be opened: {exc}"
                ) from exc
            if len(infos) > _OOXML_MAX_MEMBERS:
                raise InvalidInputError(
                    f"decompression bomb rejected: {len(infos)} ZIP "
                    f"members exceeds the {_OOXML_MAX_MEMBERS}-member cap"
                )
            total = sum(info.file_size for info in infos)
            if total > _OOXML_MAX_TOTAL_UNCOMPRESSED:
                raise InvalidInputError(
                    f"decompression bomb rejected: declared uncompressed "
                    f"size {total} exceeds the "
                    f"{_OOXML_MAX_TOTAL_UNCOMPRESSED}-byte cap"
                )
            for info in infos:
                if (
                    info.compress_size > 0
                    and info.file_size // info.compress_size
                    > _OOXML_MAX_MEMBER_RATIO
                ):
                    raise InvalidInputError(
                        f"decompression bomb rejected: member "
                        f"'{info.filename}' declares a compression ratio "
                        f"above {_OOXML_MAX_MEMBER_RATIO}:1"
                    )
            names = [info.filename for info in infos]
            for prefix, (suffix, mime) in _OOXML_CONTENT_SUFFIXES.items():
                if any(n.startswith(prefix) for n in names):
                    return mime, f".{suffix}"
            raise InvalidInputError(
                "ZIP container without docx/xlsx structure is not a "
                "supported document format"
            )

        # RIFF....WEBP
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return "image/webp", ".webp"

        # Text formats: no binary signature - require decodable text AND
        # an extension that does not claim a binary format we support.
        # (Text bytes named chart.png are a disguise attempt: reject.)
        lowered = declared_name.lower()
        if any(
            lowered.endswith(ext)
            for ext in (".png", ".jpg", ".jpeg", ".webp", ".pdf",
                        ".docx", ".xlsx", ".zip")
        ):
            raise InvalidInputError(
                "signature does not match the declared file type: the "
                "content is text but the name claims a binary format"
            )
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise InvalidInputError(
                "unrecognized file type: no matching signature and the "
                "content is not valid UTF-8 text"
            ) from None
        if "\x00" in text:
            raise InvalidInputError(
                "unrecognized file type: binary content with no matching "
                "signature"
            )
        if lowered.endswith(".md"):
            return "text/markdown", ".md"
        if lowered.endswith(".csv"):
            return "text/csv", ".csv"
        return "text/plain", ".txt"

    # ------------------------------------------------------------------ #
    # Intake
    # ------------------------------------------------------------------ #

    def accept(
        self,
        db: Session,
        *,
        user_id: str,
        data: bytes,
        declared_name: str,
    ) -> StoredFile:
        """Validate + store a file for a user. Caller commits."""
        if not data:
            raise InvalidInputError("empty file")
        limit = self._settings.files_max_bytes
        if len(data) > limit:
            self._bus.publish_new(
                EventName.FILE_INTAKE_REJECTED,
                producer="file-intake",
                actor_user_id=user_id,
                payload={"reason": "too_large", "size_bytes": len(data),
                         "limit_bytes": limit},
            )
            raise InvalidInputError(
                f"file too large: {len(data)} bytes (limit {limit})",
                details={"limit_bytes": limit},
            )

        try:
            mime_type, suffix = self.detect_type(data, declared_name)
        except InvalidInputError:
            self._bus.publish_new(
                EventName.FILE_INTAKE_REJECTED,
                producer="file-intake",
                actor_user_id=user_id,
                payload={"reason": "unrecognized_type",
                         "declared_name": declared_name[:120]},
            )
            raise

        self._purge_expired(db, user_id=None)

        user_dir = self._root / user_id
        user_dir.mkdir(parents=True, exist_ok=True)
        storage_key = f"{new_id('sto')}{suffix}"
        target = user_dir / storage_key
        target.write_bytes(data)

        row = StoredFile(
            id=new_id("fil"),
            user_id=user_id,
            storage_key=f"{user_id}/{storage_key}",
            declared_name=(declared_name or "unnamed")[:255],
            mime_type=mime_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            status="stored",
            expires_at=utcnow() + timedelta(seconds=self._settings.files_ttl_seconds),
            created_at=utcnow(),
        )
        db.add(row)
        db.flush()
        # Bind the caller's session: the event joins THIS transaction.
        # (An unbound publish would open a second connection and deadlock
        # against the write lock this flush just took - see Mission 04.)
        with bind_session(db):
            self._bus.publish_new(
                EventName.FILE_INTAKE_ACCEPTED,
                producer="file-intake",
                actor_user_id=user_id,
                payload={
                    "file_id": row.id,
                    "mime_type": mime_type,
                    "size_bytes": row.size_bytes,
                    "sha256": row.sha256,
                },
            )
        return row

    # ------------------------------------------------------------------ #
    # Access
    # ------------------------------------------------------------------ #

    def open_owned(
        self, db: Session, *, user_id: str, file_id: str
    ) -> tuple[StoredFile, bytes]:
        """Load a stored file, enforcing ownership and expiry."""
        row = db.get(StoredFile, file_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("file not found")
        if row.status == "purged":
            raise NotFoundError("file has been purged")
        if row.expires_at <= utcnow():
            self._purge_row(row)
            db.flush()
            raise NotFoundError("file expired and was purged")
        path = self._root / row.storage_key
        if not path.exists():
            raise NotFoundError("file bytes missing from storage")
        return row, path.read_bytes()

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def _purge_row(self, row: StoredFile) -> None:
        path = self._root / row.storage_key
        path.unlink(missing_ok=True)
        row.status = "purged"
        row.purged_at = utcnow()

    def _purge_expired(self, db: Session, *, user_id: str | None) -> int:
        """Delete expired rows + bytes (all users on intake sweeps)."""
        from sqlalchemy import select

        stmt = select(StoredFile).where(
            StoredFile.status == "stored",
            StoredFile.expires_at <= utcnow(),
        )
        if user_id is not None:
            stmt = stmt.where(StoredFile.user_id == user_id)
        rows = db.scalars(stmt).all()
        for row in rows:
            self._purge_row(row)
        if rows:
            db.flush()
        return len(rows)

    def purge_user_file(self, db: Session, *, user_id: str, file_id: str) -> None:
        row = db.get(StoredFile, file_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("file not found")
        self._purge_row(row)
        db.flush()

    def list_user_files(self, db: Session, *, user_id: str) -> list[StoredFile]:
        from sqlalchemy import select

        self._purge_expired(db, user_id=user_id)
        # Purged files are gone from the user's view (their metadata
        # rows remain in the DB for audit, but presenting deleted files
        # in the listing would misrepresent retention).
        stmt = (
            select(StoredFile)
            .where(StoredFile.user_id == user_id)
            .where(StoredFile.status != "purged")
            .order_by(StoredFile.created_at.desc())
        )
        return list(db.scalars(stmt))


class _BytesReader:
    """Minimal file-like object for ZipFile over in-memory bytes."""

    def __init__(self, data: bytes) -> None:
        import io

        self._buffer = io.BytesIO(data)

    def read(self, n: int = -1) -> bytes:
        return self._buffer.read(n)

    def seek(self, offset: int, whence: int = 0) -> int:
        return self._buffer.seek(offset, whence)

    def tell(self) -> int:
        return self._buffer.tell()
