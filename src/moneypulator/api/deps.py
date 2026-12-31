"""FastAPI dependencies: DB session, authentication, permission enforcement.

Concurrency contract (Mission 04 priority-zero fix):

- Every route handler is a SYNC ``def``: FastAPI executes it in the anyio
  threadpool, so synchronous database work - including SQLite lock waits -
  never runs on the asyncio event loop.
- Write routes use the :func:`committing` decorator: the request
  transaction is committed at the end of the route body, INSIDE the
  threadpool and BEFORE FastAPI serializes and transmits the response.
  The SQLite write lock is therefore released before response send.
  (Plain dependency-teardown commits run only after the response has
  been fully sent - measured and confirmed - which held the write lock
  across transmission and deadlocked concurrent writers.)
- ``get_db`` teardown remains as a safety net: commit-if-dirty on the
  success path (a no-op after an explicit committing-commit), rollback
  on any exception path.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Generator
from typing import Annotated, TypeVar

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from ..errors import ForbiddenError, UnauthenticatedError
from ..events.ambient import clear_ambient_session, set_ambient_session
from ..logging import get_logger, request_id_var
from ..security import audit
from ..security.auth import Principal
from ..security.permissions import Permission

log = get_logger("moneypulator.api.deps")

T = TypeVar("T")


def get_settings_dep(request: Request):
    return request.app.state.settings


def get_db(request: Request) -> Generator[Session, None, None]:
    """One session per request; teardown = safety net (commit/rollback)."""
    session: Session = request.app.state.session_factory()
    set_ambient_session(session)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        clear_ambient_session()
        session.close()


DbDep = Annotated[Session, Depends(get_db)]


def committing[T](func: Callable[..., T]) -> Callable[..., T]:
    """Commit the request transaction before the response is transmitted.

    Wraps a WRITE route handler: on success the session (injected as the
    ``db`` keyword argument) commits at the end of the route body, so the
    SQLite write lock is released before FastAPI builds/sends the
    response. On any exception nothing is committed here - the raiser
    owns the transaction (routes that need failure evidence committed
    do so explicitly before re-raising) and ``get_db`` rolls back.

    Must decorate a handler whose signature declares ``db: DbDep``; the
    signature is preserved for FastAPI's dependency analysis.
    """

    @functools.wraps(func)
    def wrapper(*args: object, db: Session, **kwargs: object) -> T:
        result = func(*args, db=db, **kwargs)
        db.commit()
        return result

    return wrapper


def get_principal(request: Request, db: DbDep) -> Principal:
    """Resolve the caller from the Authorization header (fail-closed)."""
    security = request.app.state.security
    settings = request.app.state.settings

    auth_header = request.headers.get("authorization", "")
    token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""

    if not token:
        if settings.auth_required:
            # Auth failures must survive the doomed request transaction.
            audit.record_independent(
                request.app.state.session_factory,
                action="auth.authenticate",
                resource="api",
                result="failure",
                actor_kind="anonymous",
                reason="missing credentials",
                correlation_id=request_id_var.get(),
            )
            raise UnauthenticatedError()
        # auth_required=False: anonymous principal with no permissions.
        # Data-scoped routes still fail closed because user_id is None.
        principal = Principal(
            user_id="", username="anonymous", role="user",
            permissions=frozenset(), via="anonymous",
        )
        request.state.principal = principal
        return principal

    try:
        principal = security.authenticate(db, token)
    except UnauthenticatedError:
        audit.record_independent(
            request.app.state.session_factory,
            action="auth.authenticate",
            resource="api",
            result="failure",
            actor_kind="anonymous",
            reason="invalid or expired credentials",
            correlation_id=request_id_var.get(),
        )
        raise
    request.state.principal = principal
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require(*permissions: Permission):
    """Dependency factory enforcing that the caller holds every permission."""

    required = frozenset(p.value for p in permissions)

    def _checker(request: Request, principal: PrincipalDep, db: DbDep) -> Principal:
        if not principal.permissions.issuperset(required):
            missing = sorted(required - principal.permissions)
            audit.record_independent(
                request.app.state.session_factory,
                action="api.authorize",
                resource=request.url.path,
                result="denied",
                actor_user_id=principal.user_id or None,
                reason="missing permissions",
                details={"missing": missing},
                correlation_id=request_id_var.get(),
            )
            raise ForbiddenError(
                "missing permissions for this endpoint", details={"missing": missing}
            )
        return principal

    return _checker
