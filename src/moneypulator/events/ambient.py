"""Ambient session binding for event persistence.

Event subscribers (persistence, notification fan-out) must not open a second
write connection while the caller's transaction is still open - with SQLite
that deadlocks on the write lock. Instead, when code runs inside a DB
transaction scope (HTTP request or orchestrator task) it binds its session
here; subscribers then append to THAT transaction, giving correct atomicity:
events are persisted exactly when the action they describe commits.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

_ambient_session: contextvars.ContextVar[Session | None] = contextvars.ContextVar(
    "ambient_db_session", default=None
)


def current_session() -> Session | None:
    return _ambient_session.get()


def set_ambient_session(session: Session) -> None:
    """Bind ``session`` without a context token.

    Used where the binding and unbinding happen in different context copies
    (FastAPI resumes sync generator dependencies across context boundaries).
    """
    _ambient_session.set(session)


def clear_ambient_session() -> None:
    _ambient_session.set(None)


@contextmanager
def bind_session(session: Session) -> Iterator[Session]:
    """Bind ``session`` for event subscribers within this scope (per-thread/task)."""
    token = _ambient_session.set(session)
    try:
        yield session
    finally:
        _ambient_session.reset(token)
