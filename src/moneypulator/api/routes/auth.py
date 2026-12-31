"""Authentication, API key and session management, user administration."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from ...db.models import ApiKey, User
from ...errors import ForbiddenError, NotFoundError
from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, committing, require
from ..schemas import (
    ApiKeyCreated,
    ApiKeyOut,
    CreateApiKeyRequest,
    CreateUserRequest,
    SessionCreated,
    SessionOut,
    UserOut,
    WhoAmI,
)

router = APIRouter(prefix="/api/v1", tags=["auth"])


@router.get("/auth/whoami", response_model=WhoAmI)
def whoami(principal: PrincipalDep) -> WhoAmI:
    return WhoAmI(
        user_id=principal.user_id,
        username=principal.username,
        role=principal.role,
        permissions=sorted(principal.permissions),
        via=principal.via,
        expires_at=principal.expires_at,  # type: ignore[arg-type]
    )


# --------------------------------------------------------------------------- #
# Users (admin)
# --------------------------------------------------------------------------- #


@router.post(
    "/users",
    response_model=UserOut,
    status_code=201,
    dependencies=[Depends(require(Permission.ADMIN_USERS))],
)
@committing
def create_user(body: CreateUserRequest, db: DbDep, request: Request) -> UserOut:
    security = request.app.state.security
    user = security.create_user(
        db, username=body.username, role=body.role, display_name=body.display_name
    )
    return UserOut(
        id=user.id, username=user.username, role=user.role,
        display_name=user.display_name, created_at=user.created_at,
    )


@router.get(
    "/users",
    response_model=list[UserOut],
    dependencies=[Depends(require(Permission.ADMIN_USERS))],
)
def list_users(db: DbDep) -> list[UserOut]:
    rows = db.scalars(select(User).order_by(User.created_at.asc())).all()
    return [
        UserOut(
            id=u.id, username=u.username, role=u.role,
            display_name=u.display_name, created_at=u.created_at,
        )
        for u in rows
    ]


# --------------------------------------------------------------------------- #
# API keys
# --------------------------------------------------------------------------- #


@router.post(
    "/auth/api-keys",
    response_model=ApiKeyCreated,
    status_code=201,
    dependencies=[Depends(require(Permission.ADMIN_USERS))],
    summary="Create an API key for a user (admin). Secret shown once.",
)
@committing
def create_api_key(body: CreateApiKeyRequest, db: DbDep, request: Request) -> ApiKeyCreated:
    security = request.app.state.security
    user = db.get(User, body.user_id)
    if user is None:
        raise NotFoundError(f"user not found: {body.user_id}")
    key, token = security.create_api_key(
        db, user_id=user.id, label=body.label, scopes=body.scopes
    )
    return ApiKeyCreated(key_id=key.key_id, label=key.label, token=token)


@router.get("/auth/api-keys", response_model=list[ApiKeyOut])
def list_api_keys(db: DbDep, principal: PrincipalDep) -> list[ApiKeyOut]:
    stmt = select(ApiKey).where(ApiKey.user_id == principal.user_id).order_by(
        ApiKey.created_at.desc()
    )
    rows = db.scalars(stmt).all()
    return [
        ApiKeyOut(
            id=k.id, key_id=k.key_id, label=k.label, revoked_at=k.revoked_at,
            created_at=k.created_at, last_used_at=k.last_used_at,
        )
        for k in rows
    ]


@router.delete("/auth/api-keys/{key_id}", status_code=204)
@committing
def revoke_api_key(
    key_id: str, db: DbDep, principal: PrincipalDep, request: Request
) -> None:
    security = request.app.state.security
    row = db.scalar(select(ApiKey).where(ApiKey.key_id == key_id))
    if row is None:
        raise NotFoundError(f"api key not found: {key_id}")
    is_owner = row.user_id == principal.user_id
    is_admin = "admin:users" in principal.permissions
    if not (is_owner or is_admin):
        raise ForbiddenError("you may only revoke your own api keys")
    security.revoke_api_key(db, key_id=key_id, actor_user_id=principal.user_id)


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #


@router.post(
    "/auth/sessions",
    response_model=SessionCreated,
    status_code=201,
    summary="Issue a session token for interactive clients (authenticated via API key).",
)
@committing
def create_session(db: DbDep, principal: PrincipalDep, request: Request) -> SessionCreated:
    if principal.via != "api_key":
        raise ForbiddenError("sessions can only be issued against api-key credentials")
    security = request.app.state.security
    session_row, token = security.create_session(db, user_id=principal.user_id)
    return SessionCreated(
        session_id=session_row.id, token=token, expires_at=session_row.expires_at
    )


@router.get("/auth/sessions", response_model=list[SessionOut])
def list_sessions(db: DbDep, principal: PrincipalDep, request: Request) -> list[SessionOut]:
    security = request.app.state.security
    rows = security.list_sessions(db, user_id=principal.user_id)
    return [
        SessionOut(
            id=s.id, created_at=s.created_at, expires_at=s.expires_at,
            revoked_at=s.revoked_at, last_seen_at=s.last_seen_at,
        )
        for s in rows
    ]


@router.delete("/auth/sessions/{session_id}", status_code=204)
@committing
def revoke_session(
    session_id: str, db: DbDep, principal: PrincipalDep, request: Request
) -> None:
    security = request.app.state.security
    security.revoke_session(db, session_id=session_id, user_id=principal.user_id)
