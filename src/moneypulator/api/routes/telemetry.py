"""Event log, notifications and audit trail endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from ...db.models import AuditEvent, Notification
from ...errors import NotFoundError
from ...security.permissions import Permission
from ..deps import DbDep, PrincipalDep, committing, require
from ..schemas import AuditEventOut, EventOut, ListEnvelope, NotificationOut

router = APIRouter(prefix="/api/v1", tags=["telemetry"])


# --------------------------------------------------------------------------- #
# Events (service/admin)
# --------------------------------------------------------------------------- #


@router.get(
    "/events",
    response_model=ListEnvelope,
    dependencies=[Depends(require(Permission.EVENTS_READ))],
    summary="Recent platform events (admin/service only).",
)
def list_events(
    request: Request,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    name: str | None = Query(default=None, max_length=64),
) -> ListEnvelope:
    store = request.app.state.event_store
    rows = store.read_recent(name=name, limit=limit, offset=offset)
    items = [
        EventOut(
            id=e.id, name=e.name, version=e.version, producer=e.producer,
            occurred_at=e.occurred_at, correlation_id=e.correlation_id,
            causation_id=e.causation_id, actor_user_id=e.actor_user_id,
            payload=e.payload,
        )
        for e in rows
    ]
    return ListEnvelope(items=items, limit=limit, offset=offset)


# --------------------------------------------------------------------------- #
# Audit trail (admin)
# --------------------------------------------------------------------------- #


@router.get(
    "/audit-events",
    response_model=ListEnvelope,
    dependencies=[Depends(require(Permission.ADMIN_AUDIT))],
)
def list_audit_events(
    db: DbDep,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> ListEnvelope:
    stmt = (
        select(AuditEvent)
        .order_by(AuditEvent.occurred_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = db.scalars(stmt).all()
    items = [
        AuditEventOut(
            id=a.id, occurred_at=a.occurred_at, actor_user_id=a.actor_user_id,
            actor_kind=a.actor_kind, action=a.action, resource=a.resource,
            result=a.result, reason=a.reason, correlation_id=a.correlation_id,
        )
        for a in rows
    ]
    return ListEnvelope(items=items, limit=limit, offset=offset)


# --------------------------------------------------------------------------- #
# Notifications (per user)
# --------------------------------------------------------------------------- #


@router.get(
    "/metrics",
    dependencies=[Depends(require(Permission.TOOLS_READ))],
    summary=(
        "Structured process metrics: AI provider latency/outcomes, model "
        "selections, tool failures and worker queue lag. Counts and "
        "timings only - never user content, file content or secrets."
    ),
)
def process_metrics() -> dict:
    from ...observability.metrics import METRICS

    return METRICS.snapshot()


@router.get(
    "/notifications",
    response_model=ListEnvelope,
    dependencies=[Depends(require(Permission.NOTIFICATIONS_READ))],
)
def list_notifications(
    db: DbDep,
    principal: PrincipalDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ListEnvelope:
    stmt = (
        select(Notification)
        .where(Notification.user_id == principal.user_id)
        .order_by(Notification.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = db.scalars(stmt).all()
    items = [
        NotificationOut(
            id=n.id, kind=n.kind, title=n.title, body=n.body, data=n.data,
            read_at=n.read_at, created_at=n.created_at,
        )
        for n in rows
    ]
    return ListEnvelope(items=items, limit=limit, offset=offset)


@router.post(
    "/notifications/{notification_id}/read",
    status_code=204,
    dependencies=[Depends(require(Permission.NOTIFICATIONS_WRITE))],
)
@committing
def mark_notification_read(
    notification_id: str, db: DbDep, principal: PrincipalDep
) -> None:
    from ...common import utcnow

    row = db.scalar(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == principal.user_id,
        )
    )
    if row is None:
        raise NotFoundError("notification not found")
    row.read_at = utcnow()
