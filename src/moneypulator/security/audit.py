"""Audit logging.

Security-relevant actions (auth failures, permission denials, tool calls,
mission runs, credential lifecycle) are recorded in the ``audit_events``
table with actor, resource, result and correlation id.

Two persistence modes:
- ``record``: joins the caller's transaction (for ALLOWED actions that
  commit with the request).
- ``record_independent``: commits in its own short transaction. Used for
  DENIED/FAILED actions - the request transaction is about to roll back,
  and security denials must survive it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..common import utcnow
from ..db.models import AuditEvent

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker


def _fields(
    *,
    action: str,
    resource: str,
    result: str,
    actor_user_id: str | None,
    actor_kind: str,
    reason: str | None,
    details: dict[str, Any] | None,
    correlation_id: str | None,
) -> dict[str, Any]:
    return {
        "occurred_at": utcnow(),
        "actor_user_id": actor_user_id,
        "actor_kind": actor_kind,
        "action": action,
        "resource": resource,
        "result": result,
        "reason": reason,
        "details": details,
        "correlation_id": correlation_id,
    }


def record(
    session: Session,
    *,
    action: str,
    resource: str,
    result: str,  # "allowed" | "denied" | "failure"
    actor_user_id: str | None = None,
    actor_kind: str = "user",
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    correlation_id: str | None = None,
) -> None:
    """Append an audit row to the CALLER's transaction (caller commits)."""
    session.add(
        AuditEvent(
            **_fields(
                action=action, resource=resource, result=result,
                actor_user_id=actor_user_id, actor_kind=actor_kind,
                reason=reason, details=details, correlation_id=correlation_id,
            )
        )
    )
    session.flush()


def record_independent(
    session_factory: sessionmaker[Session],
    *,
    action: str,
    resource: str,
    result: str,
    actor_user_id: str | None = None,
    actor_kind: str = "user",
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    correlation_id: str | None = None,
) -> None:
    """Persist an audit row even though the caller's transaction will fail."""
    try:
        with session_factory() as session:
            session.add(
                AuditEvent(
                    **_fields(
                        action=action, resource=resource, result=result,
                        actor_user_id=actor_user_id, actor_kind=actor_kind,
                        reason=reason, details=details,
                        correlation_id=correlation_id,
                    )
                )
            )
            session.commit()
    except Exception:  # noqa: BLE001 - auditing must never break the request
        pass
