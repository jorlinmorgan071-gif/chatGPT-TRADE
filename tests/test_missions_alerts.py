"""Demo missions and alerts: honest gating, state machine, scoping, cooldowns.

Alerts evaluate only persisted observations; missions advance only on
explicit ticks and honestly report missing strategy/broker capabilities.
A test-only strategy engine + fake broker prove the seams end to end.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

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
from moneypulator.trading import broker as broker_module
from moneypulator.trading.missions import STRATEGY_ENGINES, StrategyDecision, StrategyEvaluation

from .conftest import auth, make_user
from .test_demo_trading_tools import FAKE_KEY, FakeDemoBroker

ALERTS_INVOKE = "alerts.evaluate"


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
    def _create_mission(self, client, user, strategy="quant-alpha", account=None):
        account = account or invoke(
            client, user, "demo.account.create", {"starting_balance": 10_000.0}
        ).json()["output"]
        return invoke(
            client, user, "demo.mission.create",
            {
                "demo_account_id": account["id"],
                "name": "btc watch",
                "strategy_name": strategy,
                "strategy_version": "1.0.0",
                "config": {"instrument": "BTCUSDT", "timeframe": "1h"},
            },
        ).json()["output"]

    def test_created_paused_with_honest_gaps(self, client):
        alice = make_user(client.app, "alice")
        mission = self._create_mission(client, alice)
        assert mission["state"] == "paused"
        assert "Zhimski integration pending" in mission["state_reason"]
        assert mission["strategy"]["engine_available"] is False
        assert "no demo broker adapter configured" in mission["execution_gate"]["broker"]
        assert "no background scheduler exists" in mission["execution_gate"]["scheduler"]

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

    def test_tick_records_observation_and_gaps(self, client):
        alice = make_user(client.app, "alice")
        seed_quote(client, mid=105.0)
        mission = self._create_mission(client, alice)
        tick = invoke(
            client, alice, "demo.mission.tick", {"mission_id": mission["id"]}
        ).json()["output"]
        assert tick["observation_recorded"] is True
        assert tick["market_data_status"] == "unconfigured"
        notes = " ".join(tick["notes"])
        assert "not registered" in notes
        assert "execution unavailable" in notes
        events = invoke(
            client, alice, "demo.mission.get",
            {"mission_id": mission["id"]},
        ).json()["output"]["events"]
        kinds = [event["kind"] for event in events]
        assert "checkpoint" in kinds and "observation" in kinds
        observation_event = next(e for e in events if e["kind"] == "observation")
        assert observation_event["payload"]["instrument"] == "BTCUSDT"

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
                "name": "x", "strategy_name": "s", "config": {},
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


class TestMissionSeams:
    """End-to-end seam proof with a registered test strategy engine and the
    fake broker driver: decisions recorded, broker reconciliation on resume."""

    @pytest.fixture()
    def engine_app(self, tmp_path):
        class EchoStrategy:
            name = "echo-strategy"

            def evaluate(
                self, mission: dict[str, Any], observations: list[dict[str, Any]]
            ) -> StrategyEvaluation:
                return StrategyEvaluation(
                    engine="echo-strategy",
                    decision=StrategyDecision(
                        action="hold", quantity=0.0, rationale="test engine",
                    ),
                )

        STRATEGY_ENGINES["echo-strategy"] = EchoStrategy()
        broker_module.BROKER_ADAPTERS[FakeDemoBroker.name] = FakeDemoBroker
        FakeDemoBroker.orders = {}
        FakeDemoBroker.sequence = 0
        FakeDemoBroker.fill_mode = "submitted"
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app
        from moneypulator.config import Settings

        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/seams.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1000,
            rate_limit_window_seconds=60,
            log_level="warning",
            tool_timeout_seconds=5.0,
            market_data_provider="binance",
            demo_broker="fake-demo",
            demo_broker_api_key=FAKE_KEY,
            demo_broker_api_secret="fake-secret",
        )
        app = create_app(settings)
        with app.state.session_factory() as db:
            persist_quote(
                db,
                Quote(
                    instrument="BTCUSDT", bid=99.0, ask=101.0,
                    timestamp=utcnow(), provider="binance",
                ),
            )
            db.commit()
        with TestClient(app) as client:
            yield client
        STRATEGY_ENGINES.pop("echo-strategy", None)
        broker_module.BROKER_ADAPTERS.pop(FakeDemoBroker.name, None)

    def test_engine_available_and_decision_recorded(self, engine_app):
        client = engine_app
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {"min_trade_interval_seconds": 0})
        account = invoke(
            client, alice, "demo.account.create", {"starting_balance": 10_000.0}
        ).json()["output"]
        mission = invoke(
            client, alice, "demo.mission.create",
            {
                "demo_account_id": account["id"], "name": "echo run",
                "strategy_name": "echo-strategy", "strategy_version": "1.0.0",
                "config": {"instrument": "BTCUSDT"},
            },
        ).json()["output"]
        assert mission["strategy"]["engine_available"] is True
        assert mission["state_reason"] == ""  # no gap at creation time

        tick = invoke(
            client, alice, "demo.mission.tick", {"mission_id": mission["id"]}
        ).json()["output"]
        assert any("decided hold" in note for note in tick["notes"])
        events = invoke(
            client, alice, "demo.mission.get", {"mission_id": mission["id"]}
        ).json()["output"]["events"]
        decision = next(e for e in events if e["kind"] == "decision")
        assert decision["payload"]["decision"]["action"] == "hold"

    def test_resume_reconciles_broker_state_first(self, engine_app):
        client = engine_app
        FakeDemoBroker.fill_mode = "filled"  # broker confirms fills on resume
        alice = make_user(client.app, "alice")
        invoke(client, alice, "risk.limits.set", {"min_trade_interval_seconds": 0})
        account = invoke(
            client, alice, "demo.account.create", {"starting_balance": 10_000.0}
        ).json()["output"]
        # A submitted (unconfirmed) order exists before the mission resumes.
        invoke(
            client, alice, "demo.order.submit",
            {"demo_account_id": account["id"], "instrument": "BTCUSDT",
             "side": "buy", "order_type": "market", "quantity": 1.0},
        )
        mission = invoke(
            client, alice, "demo.mission.create",
            {
                "demo_account_id": account["id"], "name": "recon run",
                "strategy_name": "echo-strategy",
                "config": {"instrument": "BTCUSDT"},
            },
        ).json()["output"]
        # First tick establishes last_tick_at ("downtime" afterwards).
        invoke(client, alice, "demo.mission.tick", {"mission_id": mission["id"]})
        resumed = invoke(
            client, alice, "demo.mission.resume", {"mission_id": mission["id"]}
        ).json()["output"]
        assert resumed["state"] == "running"
        events = invoke(
            client, alice, "demo.mission.get", {"mission_id": mission["id"]}
        ).json()["output"]["events"]
        checkpoint = next(
            e for e in events
            if e["kind"] == "checkpoint"
            and "broker state reconciled first" in e["payload"]["note"]
        )
        assert checkpoint["payload"]["reconciled_orders"]
        # The order was reconciled to the fake broker's confirmed fill.
        assert checkpoint["payload"]["reconciled_orders"][0]["state"] == "filled"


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
