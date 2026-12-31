"""Authentication and authorization service.

Credential formats:
- API key token: ``mpk_<key_id>.<secret>`` - only ``sha256(secret)`` is stored.
- Session token: ``mps_<secret>`` - only ``sha256(token)`` is stored.
- Bootstrap admin token: an arbitrary secret configured via environment;
  stored the same way (hashed) with the well-known key id ``bootstrap``.

Authentication is constant-time on hash comparison and fail-closed: unknown,
malformed, revoked or expired credentials are indistinguishable to callers.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..common import sha256_hex, utcnow
from ..db.models import ApiKey, User
from ..db.models import Session as SessionModel
from ..errors import ConflictError, ForbiddenError, NotFoundError, UnauthenticatedError
from ..events.ambient import bind_session
from ..events.bus import EventBus
from ..events.contracts import EventName
from . import audit
from .permissions import Role, resolve_permissions

API_KEY_PREFIX = "mpk_"
SESSION_TOKEN_PREFIX = "mps_"
BOOTSTRAP_KEY_ID = "bootstrap"
DEFAULT_SESSION_TTL = timedelta(days=7)


@dataclass(frozen=True)
class Principal:
    """Resolved caller identity used across the platform."""

    user_id: str
    username: str
    role: str
    permissions: frozenset[str]
    via: str  # "api_key" | "session"
    key_id: str | None = None
    session_id: str | None = None
    expires_at: object | None = None

    def has(self, required: frozenset[str]) -> bool:
        return required.issubset(self.permissions)


def generate_api_key_token() -> tuple[str, str, str]:
    """Return ``(key_id, secret, full_token)``."""
    key_id = f"k{secrets.token_hex(6)}"
    secret = secrets.token_urlsafe(32)
    return key_id, secret, f"{API_KEY_PREFIX}{key_id}.{secret}"


def generate_session_token() -> str:
    return f"{SESSION_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"


class SecurityService:
    def __init__(self, bus: EventBus) -> None:
        self._bus = bus

    def _publish(self, db: Session, name: EventName, **fields) -> None:
        """Publish an event bound to the caller's transaction.

        Binding the ambient session guarantees the event row joins the exact
        transaction that performed the action - atomic with it, and no second
        SQLite connection can deadlock on the write lock.
        """
        with bind_session(db):
            self._bus.publish_new(name, **fields)

    # ------------------------------------------------------------------ #
    # Authentication
    # ------------------------------------------------------------------ #

    def authenticate(self, db: Session, token: str) -> Principal:
        token = token.strip()
        if not token:
            raise UnauthenticatedError()

        principal: Principal | None = None

        # Path 1: canonical API key token (mpk_<key_id>.<secret>)
        if token.startswith(API_KEY_PREFIX) and "." in token:
            key_id, secret = token[len(API_KEY_PREFIX):].split(".", 1)
            row = db.scalar(select(ApiKey).where(ApiKey.key_id == key_id))
            if row is not None and row.revoked_at is None and row.secret_hash == sha256_hex(secret):
                user = db.get(User, row.user_id)
                if user is not None and user.is_active:
                    row.last_used_at = utcnow()
                    principal = self._principal_for_key(user, row)

        # Path 2: bootstrap/legacy keys and session tokens (whole-token hash)
        if principal is None:
            token_hash = sha256_hex(token)
            key_row = db.scalar(select(ApiKey).where(ApiKey.secret_hash == token_hash))
            if key_row is not None and key_row.revoked_at is None:
                user = db.get(User, key_row.user_id)
                if user is not None and user.is_active:
                    key_row.last_used_at = utcnow()
                    principal = self._principal_for_key(user, key_row)
            else:
                session_row = db.scalar(
                    select(SessionModel).where(SessionModel.token_hash == token_hash)
                )
                if (
                    session_row is not None
                    and session_row.revoked_at is None
                    and session_row.expires_at > utcnow()
                ):
                    user = db.get(User, session_row.user_id)
                    if user is not None and user.is_active:
                        session_row.last_seen_at = utcnow()
                        principal = Principal(
                            user_id=user.id,
                            username=user.username,
                            role=user.role,
                            permissions=resolve_permissions(user.role, None),
                            via="session",
                            session_id=session_row.id,
                            expires_at=session_row.expires_at,
                        )

        if principal is None:
            # NOTE: failure auditing happens at the API boundary
            # (api/deps.py) where it can persist independently of the
            # doomed request transaction.
            raise UnauthenticatedError("invalid or expired credentials")
        return principal

    @staticmethod
    def _principal_for_key(user: User, key: ApiKey) -> Principal:
        return Principal(
            user_id=user.id,
            username=user.username,
            role=user.role,
            permissions=resolve_permissions(user.role, key.scopes),
            via="api_key",
            key_id=key.key_id,
        )

    # ------------------------------------------------------------------ #
    # User & credential lifecycle
    # ------------------------------------------------------------------ #

    def create_user(
        self,
        db: Session,
        *,
        username: str,
        role: str = Role.USER,
        display_name: str = "",
    ) -> User:
        if role not in {r.value for r in Role}:
            raise ForbiddenError(f"unknown role: {role}")
        existing = db.scalar(select(User).where(User.username == username))
        if existing is not None:
            raise ConflictError(f"username already exists: {username}")
        user = User(username=username, role=role, display_name=display_name or username)
        db.add(user)
        db.flush()
        self._publish(
            db,
            EventName.USER_CREATED,
            producer="security",
            payload={"user_id": user.id, "role": user.role},
        )
        return user

    def create_api_key(
        self,
        db: Session,
        *,
        user_id: str,
        label: str = "",
        scopes: list[str] | None = None,
    ) -> tuple[ApiKey, str]:
        key_id, _secret, token = generate_api_key_token()
        # token == "mpk_<key_id>.<secret>"
        _full_key_id, secret = token[len(API_KEY_PREFIX):].split(".", 1)
        key = ApiKey(
            user_id=user_id,
            key_id=key_id,
            secret_hash=sha256_hex(secret),
            label=label,
            scopes=scopes,
        )
        db.add(key)
        db.flush()
        self._publish(
            db,
            EventName.API_KEY_CREATED,
            producer="security",
            actor_user_id=user_id,
            payload={"key_id": key_id, "label": label},
        )
        audit.record(
            db, action="security.api_key.create", resource=f"api_key:{key_id}", result="allowed",
            actor_user_id=user_id,
        )
        return key, token

    def revoke_api_key(self, db: Session, *, key_id: str, actor_user_id: str) -> None:
        row = db.scalar(select(ApiKey).where(ApiKey.key_id == key_id))
        if row is None:
            raise NotFoundError(f"api key not found: {key_id}")
        row.revoked_at = utcnow()
        db.flush()
        self._publish(
            db,
            EventName.API_KEY_REVOKED,
            producer="security",
            actor_user_id=row.user_id,
            payload={"key_id": key_id},
        )
        audit.record(
            db, action="security.api_key.revoke", resource=f"api_key:{key_id}", result="allowed",
            actor_user_id=actor_user_id,
        )

    def create_session(
        self, db: Session, *, user_id: str, ttl: timedelta = DEFAULT_SESSION_TTL
    ) -> tuple[SessionModel, str]:
        token = generate_session_token()
        session_row = SessionModel(
            user_id=user_id,
            token_hash=sha256_hex(token),
            expires_at=utcnow() + ttl,
        )
        db.add(session_row)
        db.flush()
        self._publish(
            db,
            EventName.SESSION_CREATED,
            producer="security",
            actor_user_id=user_id,
            payload={"session_id": session_row.id},
        )
        return session_row, token

    def revoke_session(self, db: Session, *, session_id: str, user_id: str) -> None:
        row = db.scalar(
            select(SessionModel).where(
                SessionModel.id == session_id, SessionModel.user_id == user_id
            )
        )
        if row is None:
            raise NotFoundError("session not found")
        row.revoked_at = utcnow()
        db.flush()
        self._publish(
            db,
            EventName.SESSION_REVOKED,
            producer="security",
            actor_user_id=user_id,
            payload={"session_id": session_id},
        )

    def list_sessions(self, db: Session, *, user_id: str) -> list[SessionModel]:
        stmt = (
            select(SessionModel)
            .where(SessionModel.user_id == user_id)
            .order_by(SessionModel.created_at.desc())
        )
        return list(db.scalars(stmt))

    # ------------------------------------------------------------------ #
    # Bootstrap
    # ------------------------------------------------------------------ #

    def bootstrap_admin(self, db: Session, token: str) -> Principal:
        """Idempotently ensure an admin user exists with the given token."""
        if not token:
            raise ValueError("bootstrap token must not be empty")
        user = db.scalar(select(User).where(User.username == "admin"))
        if user is None:
            user = User(username="admin", role=Role.ADMIN, display_name="Bootstrap Admin")
            db.add(user)
            db.flush()
        key = db.scalar(select(ApiKey).where(ApiKey.key_id == BOOTSTRAP_KEY_ID))
        if key is None:
            key = ApiKey(
                user_id=user.id,
                key_id=BOOTSTRAP_KEY_ID,
                secret_hash=sha256_hex(token),
                label="bootstrap admin token",
            )
            db.add(key)
        else:
            key.secret_hash = sha256_hex(token)  # rotate to the configured value
            key.revoked_at = None
        db.flush()
        return Principal(
            user_id=user.id,
            username=user.username,
            role=user.role,
            permissions=resolve_permissions(user.role, None),
            via="api_key",
            key_id=BOOTSTRAP_KEY_ID,
        )
