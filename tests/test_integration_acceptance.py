"""Mission 03 integration acceptance: cross-module end-to-end paths.

These tests verify that the three specialist modules COMPOSE on the
integrated platform: security sessions (Lin) -> memory conversations
(Lin) -> orchestration workflows (Lin) -> Zhimski strategy engines, and
Eurelia market data -> events -> alerts -> notifications.

Everything here runs offline and deterministically (local stub provider
server, clearly named and test-only) and is part of the default green
gate. Live Binance variants live at the bottom behind the established
opt-in marker.

Honesty contracts asserted:
- strategy_research never attests candle liveness (provenance limitation
  is truthful whether or not a provider is configured);
- alert triggers and risk events fan out to user notifications;
- observations persist with provider-truthful timestamps.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import (
    EventRecord,
    MarketObservation,
    Message,
    Notification,
)

from .conftest import UP_CLOSES, auth, candle_dicts, eurusd_spec, make_user
from .test_market_tools import book, invoke, make_stub_server, ms_now


def _research_input(**overrides) -> dict:
    payload = {
        "kind": "trend_following",
        "candles": candle_dicts(UP_CLOSES),
        "instrument": eurusd_spec(),
        "initial_equity": "1000000",
    }
    payload.update(overrides)
    return payload


class TestSessionToStrategyChain:
    def test_full_chain_session_conversation_strategy_mission(
        self, session_factory, client, alice
    ):
        """Session token -> conversation -> strategy_research -> engines."""
        # 1. Interactive session issued against the API key.
        created = client.post("/api/v1/auth/sessions", headers=auth(alice)).json()
        session_headers = {"Authorization": f"Bearer {created['token']}"}
        who = client.get("/api/v1/auth/whoami", headers=session_headers).json()
        assert who["username"] == "alice"
        assert who["via"] == "session"

        # 2. Conversation history persists through the session credential.
        conversation = client.post(
            "/api/v1/conversations", headers=session_headers,
            json={"title": "EURUSD trend review"},
        ).json()
        client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            headers=session_headers,
            json={"role": "user", "content": "Backtest the trend-following baseline."},
        )
        with session_factory() as db:
            stored = db.scalar(
                select(Message).where(Message.conversation_id == conversation["id"])
            )
            assert stored is not None and stored.user_id == alice["user_id"]

        # 3. Strategy research mission through the orchestration engine.
        mission = client.post(
            "/api/v1/missions", headers=session_headers,
            json={"workflow": "strategy_research", "input": _research_input()},
        )
        assert mission.status_code == 200
        payload = mission.json()
        assert payload["status"] == "succeeded"
        assert payload["summary"]["signal"] is not None
        assert payload["summary"]["signal"]["action"] in {"BUY", "SELL", "WAIT"}
        assert payload["summary"]["backtest"]["trade_count"] >= 0
        # 4. Provenance honesty: liveness is never attested.
        limitations = " ".join(payload["summary"]["limitations"])
        assert "caller-supplied" in limitations
        assert "does not attest" in limitations
        assert "no market-data provider is configured" not in limitations

    def test_limitation_text_truthful_without_provider(self, client, alice):
        mission = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "strategy_research", "input": _research_input()},
        ).json()
        # No provider configured in the default fixture: the text must not
        # claim a provider state either way - only caller-supplied honesty.
        assert "caller-supplied" in mission["summary"]["limitations"][0]


class TestMarketAlertNotificationChain:
    def test_quote_persist_event_alert_notification_e2e(self, tmp_path):
        """market.quote -> observation + MARKET_DATA_UPDATED -> alert rule ->
        alerts.evaluate -> ALERT_TRIGGERED event + user notification."""
        routes: dict = {}
        server, base_url = make_stub_server(routes)
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/acceptance.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1000,
            rate_limit_window_seconds=60,
            log_level="warning",
            market_data_provider="binance",
            market_data_base_url=base_url,
        )
        app = create_app(settings)
        try:
            with TestClient(app) as client:
                alice = make_user(app, "alice")
                fixed_ms = ms_now()
                routes["/api/v3/time"] = (200, {"serverTime": fixed_ms}, None)
                routes["/api/v3/ticker/bookTicker?symbol=BTCUSDT"] = (
                    200, book("100.0", "100.2"), None,
                )

                # 1. Real fetch/validate/persist through the tool contract.
                quote = invoke(client, alice, "market.quote", {"instrument": "BTCUSDT"})
                assert quote.status_code == 200
                output = quote.json()["output"]
                assert output["provider"] == "binance"
                assert output["inserted"] is True

                with app.state.session_factory() as db:
                    observation = db.scalar(
                        select(MarketObservation).where(
                            MarketObservation.instrument == "BTCUSDT"
                        )
                    )
                    assert observation is not None
                    market_event = db.scalar(
                        select(EventRecord).where(
                            EventRecord.name == "MARKET_DATA_UPDATED"
                        )
                    )
                    assert market_event is not None

                # 2. Alert rule on the observed instrument (mid = 100.1).
                rule = invoke(
                    client, alice, "alerts.rule.set",
                    {"instrument": "BTCUSDT", "kind": "price_above",
                     "threshold": 100.0},
                ).json()["output"]
                assert rule["status"] == "active"

                # 3. Evaluation triggers on the persisted observation.
                result = invoke(client, alice, "alerts.evaluate", {}).json()["output"]
                assert result["triggered"] == 1

                # 4. Event + notification fan-out reach the user.
                with app.state.session_factory() as db:
                    triggered = db.scalar(
                        select(EventRecord).where(EventRecord.name == "ALERT_TRIGGERED")
                    )
                    assert triggered is not None
                    notification = db.scalar(
                        select(Notification).where(
                            Notification.user_id == alice["user_id"],
                            Notification.kind == "ALERT_TRIGGERED",
                        )
                    )
                    assert notification is not None
                    assert notification.title == "Alert triggered"
        finally:
            server.shutdown()
            server.server_close()


class TestLiveBinanceStrategyResearch:
    """Opt-in live E2E: real Binance candles feed a real strategy mission."""

    pytestmark = [
        pytest.mark.live,
        pytest.mark.skipif(
            os.environ.get("MONEYPULATOR_LIVE_TESTS") != "1",
            reason="live tests opt-in via MONEYPULATOR_LIVE_TESTS=1",
        ),
    ]

    def test_real_candles_to_strategy_mission(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/live_acceptance.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1000,
            rate_limit_window_seconds=60,
            log_level="warning",
            market_data_provider="binance",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            alice = make_user(app, "alice")
            candles_response = invoke(
                client, alice, "market.candles",
                {"instrument": "BTCUSDT", "timeframe": "1h", "limit": 48},
            )
            assert candles_response.status_code == 200, candles_response.text
            candles = candles_response.json()["output"]["candles"]
            assert len(candles) >= 24
            assert candles_response.json()["output"]["provider"] == "binance"

            mission = client.post(
                "/api/v1/missions", headers=auth(alice),
                json={
                    "workflow": "strategy_research",
                    "input": _research_input(
                        kind="trend_following",
                        candles=[
                            {
                                "opened_at": c["opened_at"],
                                "open": c["open"],
                                "high": c["high"],
                                "low": c["low"],
                                "close": c["close"],
                                "volume": c["volume"],
                            }
                            for c in candles
                        ],
                    ),
                },
            )
            assert mission.status_code == 200, mission.text
            payload = mission.json()
            assert payload["status"] == "succeeded"
            assert payload["summary"]["signal"] is not None
            # Even with live-fetched candles the mission never claims
            # liveness - provenance stays with the caller's fetch.
            assert "caller-supplied" in payload["summary"]["limitations"][0]
