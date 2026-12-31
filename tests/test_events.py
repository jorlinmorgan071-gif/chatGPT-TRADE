"""Event infrastructure: contracts, persistence, API access control."""

from __future__ import annotations

from moneypulator.events.bus import EventBus
from moneypulator.events.contracts import Event, EventName

from .conftest import auth


class TestEventContracts:
    def test_event_envelope_validated(self):
        event = Event(name=EventName.MISSION_STARTED, producer="test", payload={"a": 1})
        assert event.event_id.startswith("evt_")
        assert event.version == 1
        assert event.occurred_at is not None

    def test_unknown_event_name_rejected(self):
        import pytest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            Event(name="NOT_A_REAL_EVENT", producer="test")

    def test_extra_fields_rejected(self):
        import pytest
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            Event(name=EventName.MISSION_STARTED, producer="test", rogue_field="x")


class TestEventPersistence:
    def test_tool_execution_emits_start_and_complete(self, session_factory, client, alice):
        client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=auth(alice), json={"input": {"expression": "1+1"}},
        )
        with session_factory() as db:
            from sqlalchemy import select

            from moneypulator.db.models import EventRecord

            names = {
                e.name
                for e in db.scalars(select(EventRecord))
            }
        assert "TOOL_EXECUTION_STARTED" in names
        assert "TOOL_EXECUTION_COMPLETED" in names

    def test_failed_tool_execution_emits_failure_event(self, session_factory, client, alice):
        client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=auth(alice), json={"input": {"expression": "1/0"}},
        )
        with session_factory() as db:
            from sqlalchemy import select

            from moneypulator.db.models import EventRecord

            failures = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "TOOL_EXECUTION_FAILED")
                )
            )
        assert len(failures) == 1
        assert failures[0].payload["tool"] == "math.evaluate"

    def test_bus_isolates_failing_subscribers(self):
        bus = EventBus()
        calls: list[str] = []

        def bad(_event):
            raise RuntimeError("subscriber bug")

        def good(_event):
            calls.append("ok")

        bus.subscribe(bad)
        bus.subscribe(good)
        bus.publish_new(EventName.MISSION_STARTED, producer="test")
        # The healthy subscriber still ran despite the failing one.
        assert calls == ["ok"]


class TestEventsApi:
    def test_events_require_admin_permission(self, client, alice, admin):
        assert client.get("/api/v1/events", headers=auth(alice)).status_code == 403
        response = client.get("/api/v1/events", headers=auth(admin))
        assert response.status_code == 200
        assert "items" in response.json()

    def test_events_listed_with_names(self, client, admin, alice):
        client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=auth(alice), json={"input": {"expression": "1+1"}},
        )
        events = client.get("/api/v1/events?limit=200", headers=auth(admin)).json()["items"]
        names = {e["name"] for e in events}
        assert "TOOL_EXECUTION_STARTED" in names
        assert "AGENT_REGISTERED" in names  # startup registrations

    def test_filter_by_name(self, client, admin, alice):
        client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=auth(alice), json={"input": {"expression": "1+1"}},
        )
        events = client.get(
            "/api/v1/events?name=TOOL_EXECUTION_COMPLETED", headers=auth(admin)
        ).json()["items"]
        assert events, "expected at least one TOOL_EXECUTION_COMPLETED event"
        assert all(e["name"] == "TOOL_EXECUTION_COMPLETED" for e in events)

    def test_audit_trail_admin_only(self, client, alice, admin):
        assert client.get("/api/v1/audit-events", headers=auth(alice)).status_code == 403
        response = client.get("/api/v1/audit-events", headers=auth(admin))
        assert response.status_code == 200
        actions = {a["action"] for a in response.json()["items"]}
        assert "security.api_key.create" in actions


class TestNotifications:
    def test_mission_completion_creates_notification(self, client, alice):
        client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1+1"]}},
        )
        notifications = client.get("/api/v1/notifications", headers=auth(alice)).json()
        assert len(notifications["items"]) == 1
        notification = notifications["items"][0]
        assert notification["kind"] == "MISSION_COMPLETED"
        assert notification["title"] == "Mission completed"

    def test_mark_notification_read(self, client, alice):
        client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1+1"]}},
        )
        notification_id = client.get(
            "/api/v1/notifications", headers=auth(alice)
        ).json()["items"][0]["id"]

        response = client.post(
            f"/api/v1/notifications/{notification_id}/read", headers=auth(alice)
        )
        assert response.status_code == 204
        refreshed = client.get("/api/v1/notifications", headers=auth(alice)).json()
        assert refreshed["items"][0]["read_at"] is not None
