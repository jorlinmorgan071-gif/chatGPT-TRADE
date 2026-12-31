"""Alerts and mission lifecycle basics: honest gating, state machine, scoping.

The full mission-advance pipeline (real strategy engine -> risk guardian ->
SIMULATED paper execution) lives in test_mission_advance.py. Here: alert
evaluation against persisted observations, and the mission state machine
plus user isolation without any market provider configured.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from moneypulator.common import utcnow
from moneypulator.db.models import (
    AlertRuleRow,
    DemoMissionEventRow,
    EventRecord,
    Notification,
)
from moneypulator.market_data.contracts import Quote
from moneypulator.market_data.persistence import persist_quote

from .conftest import auth, make_user

ALERTS_INVOKE = "alerts.evaluate"

VALID_CONFIG = {
    "instrument": "BTCUSDT",
    "timeframe": "1h",
    "candles_limit": 120,
    "risk_pct": 0.01,
    "instrument_spec": {
        "symbol": "BTCUSDT", "asset_class": "crypto", "base": "BTC", "quote": "USDT",
        "contract_size": "1", "tick_size": "0.01", "pip_size": "0.01",
        "lot_step": "0.001", "min_volume": "0.001", "max_volume": "1000",
        "price_precision": 2, "volume_precision": 8, "account_currency": "USD",
        "quote_to_account_rate": "1",
    },
}


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": payload}
    )


def seed_quote(client, instrument="BTCUSDT", mid=105.0, when=None) -> None:
    app = client.app
    with app.state.session_factory() as db:
        persist_quote(
            db,
            Quote(
                instrument=instrument,
                bid=mid - 0.5,
                ask=mid + 0.5,
                timestamp=when or utcnow(),
                provider="test-seed",
            ),
        )
        db.commit()


class TestAlerts:
    def test_price_above_triggers_with_event_and_notification(self, client):
        alice = make_user(client.app, "alice")
        seed_quote(client, mid=105.0)
        rule = invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "price_above", "threshold": 100.0},
        ).json()["output"]
        assert rule["status"] == "active"

        result = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert result["evaluated"] == 1
        assert result["triggered"] == 1
        assert result["results"][0]["outcome"] == "triggered"
        assert result["results"][0]["value"] == pytest.approx(105.0)

        with client.app.state.session_factory() as db:
            events = list(
                db.scalars(
                    select(EventRecord).where(EventRecord.name == "ALERT_TRIGGERED")
                )
            )
            assert len(events) == 1
            assert events[0].actor_user_id == alice["user_id"]
            assert events[0].payload["instrument"] == "BTCUSDT"
            notifications = list(
                db.scalars(
                    select(Notification).where(Notification.user_id == alice["user_id"])
                )
            )
            assert len(notifications) == 1
            assert notifications[0].title == "Alert triggered"

    def test_cooldown_deduplicates(self, client):
        alice = make_user(client.app, "alice")
        seed_quote(client, mid=105.0)
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "price_above",
             "threshold": 100.0, "cooldown_seconds": 3600},
        )
        first = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert first["triggered"] == 1
        second = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert second["triggered"] == 0
        assert second["results"][0]["outcome"] == "cooldown"
        with client.app.state.session_factory() as db:
            assert (
                len(
                    list(
                        db.scalars(
                            select(EventRecord).where(
                                EventRecord.name == "ALERT_TRIGGERED"
                            )
                        )
                    )
                )
                == 1
            )

    def test_price_below(self, client):
        alice = make_user(client.app, "alice")
        seed_quote(client, mid=95.0)
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "price_below", "threshold": 100.0},
        )
        result = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert result["triggered"] == 1

    def test_percent_change_with_history(self, client):
        alice = make_user(client.app, "alice")
        now = utcnow()
        seed_quote(client, mid=100.0, when=now - timedelta(hours=2))
        seed_quote(client, mid=106.0, when=now)
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "percent_change",
             "threshold": 5.0, "window_minutes": 120},
        )
        result = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert result["triggered"] == 1
        assert result["results"][0]["value"] == pytest.approx(6.0, abs=0.01)

    def test_insufficient_history_is_honest(self, client):
        alice = make_user(client.app, "alice")
        seed_quote(client, mid=106.0)  # fresh only
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "percent_change",
             "threshold": 5.0, "window_minutes": 120},
        )
        result = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert result["triggered"] == 0
        assert result["results"][0]["outcome"] == "insufficient_history"

    def test_no_data_is_honest(self, client):
        alice = make_user(client.app, "alice")
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "ETHUSDT", "kind": "price_above", "threshold": 10.0},
        )
        result = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert result["results"][0]["outcome"] == "no_data"

    def test_below_threshold_no_trigger(self, client):
        alice = make_user(client.app, "alice")
        seed_quote(client, mid=99.0)
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "price_above", "threshold": 100.0},
        )
        result = invoke(client, alice, ALERTS_INVOKE, {}).json()["output"]
        assert result["triggered"] == 0
        assert result["results"][0]["outcome"] == "below_threshold"

    def test_rules_are_user_scoped(self, client):
        alice = make_user(client.app, "alice")
        bob = make_user(client.app, "bob")
        seed_quote(client, mid=105.0)
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "price_above", "threshold": 100.0},
        )
        bob_result = invoke(client, bob, ALERTS_INVOKE, {}).json()["output"]
        assert bob_result["evaluated"] == 0
        listed = invoke(client, bob, "alerts.rules.list", {}).json()["output"]
        assert listed["count"] == 0

    def test_invalid_kind_rejected(self, client):
        alice = make_user(client.app, "alice")
        response = invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "magic", "threshold": 1.0},
        )
        assert response.status_code == 422


class TestMissions:
    def _create_mission(self, client, user, strategy="trend_following", account=None):
        account = account or invoke(
            client, user, "demo.account.create", {"starting_balance": 10_000.0}
        ).json()["output"]
        return invoke(
            client, user, "demo.mission.create",
            {
                "demo_account_id": account["id"],
                "name": "btc watch",
                "strategy_name": strategy,
                "strategy_version": "",
                "config": VALID_CONFIG,
            },
        ).json()["output"]

    def test_created_paused_with_honest_labels(self, client):
        alice = make_user(client.app, "alice")
        mission = self._create_mission(client, alice)
        assert mission["state"] == "paused"
        assert mission["strategy"]["engine_available"] is True
        assert mission["strategy"]["catalog_version"] == "1.0.0"
        assert "no demo broker adapter configured" in mission["execution_gate"]["broker"]
        assert "no in-process background scheduler" in mission["execution_gate"]["scheduler"]

    def test_unknown_strategy_kind_rejected_at_creation(self, client):
        alice = make_user(client.app, "alice")
        account = invoke(
            client, alice, "demo.account.create", {"starting_balance": 10_000.0}
        ).json()["output"]
        response = invoke(
            client, alice, "demo.mission.create",
            {
                "demo_account_id": account["id"],
                "name": "x", "strategy_name": "not_a_real_kind",
                "config": VALID_CONFIG,
            },
        )
        assert response.status_code == 422

    def test_invalid_config_rejected_at_creation(self, client):
        alice = make_user(client.app, "alice")
        account = invoke(
            client, alice, "demo.account.create", {"starting_balance": 10_000.0}
        ).json()["output"]
        response = invoke(
            client, alice, "demo.mission.create",
            {
                "demo_account_id": account["id"],
                "name": "x", "strategy_name": "trend_following",
                "config": {"instrument": "BTCUSDT"},  # incomplete config
            },
        )
        assert response.status_code == 422

    def test_state_machine_transitions(self, client):
        alice = make_user(client.app, "alice")
        mission = self._create_mission(client, alice)
        resumed = invoke(
            client, alice, "demo.mission.resume", {"mission_id": mission["id"]}
        ).json()["output"]
        assert resumed["state"] == "running"
        assert resumed["started_at"] is not None
        paused = invoke(
            client, alice, "demo.mission.pause", {"mission_id": mission["id"]}
        ).json()["output"]
        assert paused["state"] == "paused"
        cancelled = invoke(
            client, alice, "demo.mission.cancel", {"mission_id": mission["id"]}
        ).json()["output"]
        assert cancelled["state"] == "completed"
        assert cancelled["ended_at"] is not None
        # terminal: no further transitions
        response = invoke(
            client, alice, "demo.mission.resume", {"mission_id": mission["id"]}
        )
        assert response.status_code == 422

    def test_double_transition_rejected(self, client):
        alice = make_user(client.app, "alice")
        mission = self._create_mission(client, alice)
        invoke(client, alice, "demo.mission.pause", {"mission_id": mission["id"]})
        response = invoke(
            client, alice, "demo.mission.pause", {"mission_id": mission["id"]}
        )
        assert response.status_code == 422

    def test_mission_isolation(self, client):
        alice = make_user(client.app, "alice")
        bob = make_user(client.app, "bob")
        mission = self._create_mission(client, alice)
        response = invoke(client, bob, "demo.mission.get", {"mission_id": mission["id"]})
        assert response.status_code == 404

    def test_unknown_account_rejected(self, client):
        alice = make_user(client.app, "alice")
        response = invoke(
            client, alice, "demo.mission.create",
            {
                "demo_account_id": "dac_nonexistent000000000001",
                "name": "x", "strategy_name": "trend_following",
                "config": VALID_CONFIG,
            },
        )
        assert response.status_code == 404

    def test_list_missions_user_scoped(self, client):
        alice = make_user(client.app, "alice")
        self._create_mission(client, alice)
        bob = make_user(client.app, "bob")
        listed = invoke(client, bob, "demo.mission.list", {}).json()["output"]
        assert listed["count"] == 0
        listed = invoke(client, alice, "demo.mission.list", {}).json()["output"]
        assert listed["count"] == 1


class TestMissionRows:
    def test_alert_rule_rows_and_mission_rows_isolated_by_user(self, client):
        alice = make_user(client.app, "alice")
        bob = make_user(client.app, "bob")
        invoke(
            client, alice, "alerts.rule.set",
            {"instrument": "BTCUSDT", "kind": "price_above", "threshold": 100.0},
        )
        with client.app.state.session_factory() as db:
            alice_rules = list(
                db.scalars(select(AlertRuleRow).where(AlertRuleRow.user_id == alice["user_id"]))
            )
            bob_rules = list(
                db.scalars(select(AlertRuleRow).where(AlertRuleRow.user_id == bob["user_id"]))
            )
            assert len(alice_rules) == 1
            assert len(bob_rules) == 0
            # mission journal rows carry the owner id for isolation
            assert (
                db.scalars(
                    select(DemoMissionEventRow).where(
                        DemoMissionEventRow.user_id == bob["user_id"]
                    )
                ).first()
                is None
            )
