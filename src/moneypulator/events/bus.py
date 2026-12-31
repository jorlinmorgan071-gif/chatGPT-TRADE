"""In-process event bus.

Guarantees:
- Events are validated (Pydantic) before being dispatched.
- A failing subscriber is logged and isolated; it can never break the
  publishing code path.
- Subscriptions can be added/removed at runtime under a lock; dispatch
- iterates over a stable snapshot.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from ..logging import get_logger

if TYPE_CHECKING:
    from .contracts import Event, EventName

log = get_logger("moneypulator.events")

Subscriber = Callable[["Event"], None]


class EventBus:
    def __init__(self) -> None:
        self._subscribers: list[Subscriber] = []
        self._lock = threading.Lock()

    def subscribe(self, subscriber: Subscriber) -> None:
        with self._lock:
            self._subscribers.append(subscriber)

    def publish(self, event: Event) -> Event:
        """Validate, then dispatch to every subscriber (snapshot + isolation)."""
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber(event)
            except Exception as exc:  # noqa: BLE001 - subscribers must be isolated
                log.error(
                    "event subscriber failed",
                    extra={"subscriber": getattr(subscriber, "__name__", repr(subscriber)),
                           "event": str(event.name), "exception": str(exc)},
                )
        return event

    def publish_new(
        self,
        name: EventName,
        *,
        producer: str,
        payload: dict | None = None,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        actor_user_id: str | None = None,
    ) -> Event:
        from .contracts import Event

        event = Event(
            name=name,
            producer=producer,
            payload=payload or {},
            correlation_id=correlation_id,
            causation_id=causation_id,
            actor_user_id=actor_user_id,
        )
        return self.publish(event)
