"""FastAPI dependencies: DB session, authentication, permission enforcement."""

from __future__ import annotations

from collections.abc import Generator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from ..errors import ForbiddenError, UnauthenticatedError
from ..events.ambient import clear_ambient_session, set_ambient_session
from ..logging import request_id_var
from ..security import audit
from ..security.auth import Principal
from ..security.permissions import Permission


def get_settings_dep(request: Request):
    return request.app.state.settings


def get_db(request: Request) -> Generator[Session, None, None]:
    """One session per request; commit on success, rollback on error.

    The session is bound as the ambient session so event subscribers join
    this exact transaction (see events/ambient.py). FastAPI resumes sync
    generator dependencies across context boundaries, so we set/clear the
    variable directly instead of resetting a context token.
    """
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
