"""Shared primitives: identifiers, clock, hashing and secret redaction.

These helpers are intentionally dependency-free so every layer can use them
without creating import cycles.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime
from typing import Any

_ID_PREFIX_RE = re.compile(r"^[a-z][a-z0-9]{1,7}$")

# Keys whose VALUES must never be logged or echoed back by the platform.
SENSITIVE_KEY_RE = re.compile(
    r"(?i)(secret|password|passwd|token|api[_-]?key|authorization|credential|private[_-]?key)"
)


def new_id(prefix: str) -> str:
    """Return a new opaque identifier like ``usr_<24 hex chars>``."""
    if not _ID_PREFIX_RE.match(prefix):
        raise ValueError(f"invalid id prefix: {prefix!r}")
    return f"{prefix}_{secrets.token_hex(12)}"


def new_trace_id() -> str:
    """Correlation identifier spanning a whole mission/tool execution chain."""
    return f"trc_{secrets.token_hex(10)}"


def new_request_id() -> str:
    return f"req_{secrets.token_hex(8)}"


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite-friendly, always UTC)."""
    return datetime.now(UTC).replace(tzinfo=None)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def mask_url_credentials(url: str) -> str:
    """Mask ``user:password`` in a database URL for safe logging."""
    return re.sub(r"(://[^:/@]+:)[^@]+(@)", r"\1***\2", url)


def redact(value: Any) -> Any:
    """Recursively replace values of sensitive-looking keys with ``[redacted]``."""
    if isinstance(value, dict):
        return {
            k: ("[redacted]" if SENSITIVE_KEY_RE.search(str(k)) else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value
