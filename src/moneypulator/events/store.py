"""Event persistence and user notification fan-out."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select

from ..db.models import EventRecord, Notification
from ..logging import get_logger
from .ambient import current_session
from .bus import EventBus
from .contracts import EventName

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from .contracts import Event

log = get_logger("moneypulator.events.store")


class EventStore:
    """Read/write access to the persisted event log."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def record(self, event: Event) -> None:
        """Bus subscriber: append the event to the ``events`` table.

        Joins the caller's transaction when one is bound (see
        events/ambient.py); otherwise persists in its own short transaction.
        """
        ambient = current_session()
        if ambient is not None:
            ambient.add(EventRecord(**event.to_row()))
            ambient.flush()
            return
        with self._session_factory() as session:
            session.add(EventRecord(**event.to_row()))
            session.commit()

    def read_recent(
        self,
        *,
        name: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EventRecord]:
        stmt = (
            select(EventRecord)
            .order_by(EventRecord.occurred_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if name:
            stmt = stmt.where(EventRecord.name == name)
        with self._session_factory() as session:
            return list(session.scalars(stmt))


class NotificationFanout:
    """Bus subscriber translating domain events into user notifications.

    Only user-aimed events fan out. This is the single place where
    NOTIFICATION_CREATED rows originate.
    """

    _TITLES = {
        EventName.MISSION_COMPLETED: "Mission completed",
        EventName.RISK_LIMIT_REACHED: "Risk limit reached",
        EventName.ALERT_TRIGGERED: "Alert triggered",
    }

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def __call__(self, event: Event) -> None:
        title = self._TITLES.get(event.name)
        if title is None or not event.actor_user_id:
            return
        ambient = current_session()
        if ambient is not None:
            self._insert(ambient, event)
            ambient.flush()
            return
        with self._session_factory() as session:
            self._insert(session, event)
            session.commit()

    @staticmethod
    def _insert(session: Session, event: Event) -> None:
        session.add(
            Notification(
                user_id=event.actor_user_id,
                kind=str(event.name),
                title=NotificationFanout._TITLES[event.name],
                body=str(event.payload.get("detail", "")),
                data={
                    "event_id": event.event_id,
                    "causation_id": event.causation_id,
                    **{k: v for k, v in event.payload.items() if k != "detail"},
                },
            )
        )


def attach_default_subscribers(
    bus: EventBus,
    session_factory: sessionmaker[Session],
) -> None:
    """Wire logging, persistence and notification subscribers onto the bus."""

    def log_event(event: Event) -> None:
        log.info(
            "event",
            extra={
                "event": {
                    "id": event.event_id,
                    "name": str(event.name),
                    "producer": event.producer,
                    "actor_user_id": event.actor_user_id,
                    "causation_id": event.causation_id,
                }
            },
        )

    store = EventStore(session_factory)
    fanout = NotificationFanout(session_factory)
    bus.subscribe(log_event)
    bus.subscribe(store.record)
    bus.subscribe(fanout)
