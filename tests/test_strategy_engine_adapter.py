"""ZhimskiStrategyEngine: protocol conformance, data honesty, sizing, selection."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from moneypulator.common import utcnow
from moneypulator.db.models import DemoAccount, DemoMissionEventRow
from moneypulator.market_data.contracts import Candle as MdCandle
from moneypulator.market_data.contracts import CandleSeries as MdCandleSeries
from moneypulator.market_data.contracts import (
    DataQuality,
    Quote,
    Timeframe,
)
from moneypulator.market_data.persistence import (
    list_observations,
    observation_payload,
    persist_candles,
    persist_quote,
)
from moneypulator.trading.missions import STRATEGY_ENGINES, create_mission
from moneypulator.trading.strategy.adapter import (
    ENGINE_NAME,
    ZhimskiStrategyEngine,
    register_zhimski_strategy_engine,
)

from .conftest import UP_CLOSES, auth, eurusd_spec

TF = Timeframe.H1


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def persist_window(session_factory, closes: list[float], *, hours_back: int | None = None,
                   volume: float = 100.0) -> None:
    """Persist an ascending 1h candle window ending near now."""
    n = len(closes)
    end = utcnow() if hours_back is None else utcnow() - timedelta(hours=hours_back)
    last_open = end.replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)
    base = last_open - timedelta(hours=n - 1)
    # Midpoint opens (like the strategy fixtures): reversal candles end
    # strictly below prior extremes so swings confirm without ties.
    candles = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 6)
        candles.append(MdCandle(
            opened_at=base + timedelta(hours=i),
            open=opened,
            high=max(opened, close) + 0.05,
            low=min(opened, close) - 0.05,
            close=close,
            volume=volume,
        ))
        prev = close
    with session_factory() as db:
        persist_candles(db, MdCandleSeries(
            instrument="EURUSD", timeframe=TF, provider="adapter-test",
            quality=DataQuality.HISTORICAL, candles=candles,
        ))
        db.commit()


@pytest.fixture()
def engine(app) -> ZhimskiStrategyEngine:
    instance = register_zhimski_strategy_engine(
        STRATEGY_ENGINES, session_factory=app.state.session_factory
    )
    yield instance
    STRATEGY_ENGINES.pop(ENGINE_NAME, None)


def make_account(session_factory, user_id: str, *,
                 currency: str = "USD", balance: float = 100_000.0) -> str:
    with session_factory() as db:
        account = DemoAccount(
            user_id=user_id,
            broker="adapter-test",
            currency=currency,
            starting_balance=Decimal(str(balance)),
            current_balance=Decimal(str(balance)),
            status="active",
        )
        db.add(account)
        db.commit()
        return account.id


class TestProtocolConformance:
    def test_runtime_protocol_satisfied(self, engine):
        from moneypulator.trading.missions import StrategyEngine

        assert isinstance(engine, StrategyEngine)
        assert engine.name == ENGINE_NAME

    def test_returns_strategy_evaluation_shape(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        assert evaluation.engine == ENGINE_NAME
        assert evaluation.decision.action in ("hold", "buy", "sell", "pause_mission")
        assert evaluation.decision.quantity >= 0
        assert isinstance(evaluation.decision.inputs_digest, dict)


class TestDataHonesty:
    def test_insufficient_data_is_hold_with_reason(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES[:30])
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        assert evaluation.decision.action == "hold"
        assert "insufficient data" in evaluation.decision.rationale
        assert evaluation.decision.inputs_digest["insufficient_data"] is True

    def test_no_observations_at_all_is_hold(self, engine):
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        assert evaluation.decision.action == "hold"
        assert "insufficient data" in evaluation.decision.rationale

    def test_stale_data_is_hold(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES, hours_back=10)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        assert evaluation.decision.action == "hold"
        assert "stale data" in evaluation.decision.rationale
        assert evaluation.decision.inputs_digest["stale_data"] is True

    def test_invalid_config_is_pause_mission(self, engine):
        evaluation = engine.evaluate({"timeframe": "1h"}, [])
        assert evaluation.decision.action == "pause_mission"
        assert "invalid mission config" in evaluation.decision.rationale
        assert evaluation.decision.inputs_digest["invalid_config"] is True

    def test_non_dict_mission_config_is_pause(self, engine):
        evaluation = engine.evaluate("not-a-config", [])
        assert evaluation.decision.action == "pause_mission"

    def test_unknown_allowlist_kind_is_pause(self, engine):
        evaluation = engine.evaluate(
            {"instrument": "EURUSD", "timeframe": "1h", "allowlist": ["bogus"]}, []
        )
        assert evaluation.decision.action == "pause_mission"
        assert "allowlist" in evaluation.decision.rationale

    def test_unknown_config_keys_are_reported_not_fatal(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate(
            {"instrument": "EURUSD", "timeframe": "1h", "colour": "blue"}, []
        )
        assert evaluation.decision.action in ("hold", "buy")
        assert evaluation.decision.inputs_digest["config_unknown_keys"] == ["colour"]

    def test_provenance_and_freshness_in_digest(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        digest = evaluation.decision.inputs_digest
        assert digest["data_provenance"]["source"].startswith("platform persisted")
        assert digest["data_provenance"]["providers"] == ["adapter-test"]
        freshness = digest["freshness"]
        assert freshness["age_seconds"] < freshness["max_age_seconds"]
        assert freshness["rule"].startswith("2 closed bars")

    def test_passed_quote_observation_noted(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        with session_factory() as db:
            persist_quote(db, Quote(
                instrument="EURUSD", bid=1.084, ask=1.085,
                timestamp=utcnow(), provider="adapter-test",
            ))
            db.commit()
            quote_row = list_observations(db, instrument="EURUSD", kind="quote", limit=1)[0]
        latest = observation_payload(quote_row)
        evaluation = engine.evaluate(
            {"instrument": "EURUSD", "timeframe": "1h"}, [latest]
        )
        notes = evaluation.decision.inputs_digest["passed_observation_notes"]
        assert any("quote" in note for note in notes)


class TestStrategySelection:
    def test_uptrend_selects_trend_following_first(
            self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        # Catalog priority: trend_following signals first and selection STOPS -
        # later candidates are not evaluated (no best-picking).
        trace = evaluation.decision.inputs_digest["selection_trace"]
        assert [entry["kind"] for entry in trace] == ["trend_following"]
        assert trace[0]["result"].startswith("signal BUY")
        assert evaluation.decision.inputs_digest["selected_strategy"]["kind"] \
            == "trend_following"

    def test_regime_rejection_explained_when_no_signal(self, engine, session_factory):
        # Up structure but conflicting EMA: trend_following WAITs, so the
        # selector proceeds and mean_reversion is REJECTED by regime fit.
        flat_tail = UP_CLOSES + seg(UP_CLOSES[-1], UP_CLOSES[-1] - 0.8, 12)
        persist_window(session_factory, flat_tail)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        trace = evaluation.decision.inputs_digest["selection_trace"]
        kinds = {entry["kind"]: entry for entry in trace}
        assert "rejected: regime up" in kinds["mean_reversion"]["result"]
        assert evaluation.decision.action == "hold"

    def test_allowlist_restricts_candidates(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate(
            {"instrument": "EURUSD", "timeframe": "1h",
             "allowlist": ["mean_reversion"]}, []
        )
        trace = evaluation.decision.inputs_digest["selection_trace"]
        assert [entry["kind"] for entry in trace] == ["mean_reversion"]
        assert evaluation.decision.action == "hold"  # regime up -> rejected -> no signal

    def test_ranging_market_mean_reversion_candidate_no_signal(self, engine, session_factory):
        closes = []
        level = 10.0
        for k in range(1, 9):
            closes += seg(level, 10.2 + 0.05 * k, 5)
            closes += seg(10.2 + 0.05 * k, 10.0 - 0.05 * k, 5)
            level = 10.0 - 0.05 * k
        closes += seg(level, level + 0.3, 5)
        persist_window(session_factory, closes)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        trace = evaluation.decision.inputs_digest["selection_trace"]
        kinds = {entry["kind"]: entry for entry in trace}
        assert "no signal" in kinds["mean_reversion"]["result"]
        assert evaluation.decision.action == "hold"

    def test_selection_is_deterministic(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        first = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        second = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        # Provenance fields (evaluation timestamp, data age) are wall-clock;
        # the computation itself must be identical.
        def computable(evaluation):
            digest = dict(evaluation.decision.inputs_digest)
            digest.pop("evaluated_at")
            digest.pop("freshness")
            return {
                "action": evaluation.decision.action,
                "quantity": evaluation.decision.quantity,
                "rationale": evaluation.decision.rationale,
                "digest": digest,
            }
        assert computable(first) == computable(second)


class TestSizingAndActionableDecisions:
    def test_buy_with_full_sizing_inputs(self, engine, session_factory, alice):
        persist_window(session_factory, UP_CLOSES)
        account_id = make_account(session_factory, alice["user_id"])
        evaluation = engine.evaluate({
            "instrument": "EURUSD", "timeframe": "1h",
            "demo_account_id": account_id,
            "instrument_spec": eurusd_spec(),
            "risk_pct": "0.01",
        }, [])
        assert evaluation.decision.action == "buy"
        assert evaluation.decision.quantity > 0
        sizing = evaluation.decision.inputs_digest["sizing"]
        assert Decimal(sizing["equity"]) == Decimal("100000")
        assert Decimal(sizing["actual_risk"]) <= Decimal(sizing["requested_risk"])
        assert "trend_following BUY at" in evaluation.decision.rationale

    def test_missing_spec_holds_with_signal_preserved(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate({"instrument": "EURUSD", "timeframe": "1h"}, [])
        assert evaluation.decision.action == "hold"
        assert "signal" in evaluation.decision.rationale
        assert "instrument contract metadata" in evaluation.decision.rationale
        digest = evaluation.decision.inputs_digest
        assert digest["sizing_unavailable"] == "instrument_spec missing"

    def test_missing_account_holds(self, engine, session_factory):
        persist_window(session_factory, UP_CLOSES)
        evaluation = engine.evaluate({
            "instrument": "EURUSD", "timeframe": "1h",
            "instrument_spec": eurusd_spec(),
        }, [])
        assert evaluation.decision.action == "hold"
        assert "demo_account_id" in evaluation.decision.rationale

    def test_currency_mismatch_holds(self, engine, session_factory, alice):
        persist_window(session_factory, UP_CLOSES)
        account_id = make_account(session_factory, alice["user_id"], currency="EUR")
        evaluation = engine.evaluate({
            "instrument": "EURUSD", "timeframe": "1h",
            "demo_account_id": account_id,
            "instrument_spec": eurusd_spec(),
        }, [])
        assert evaluation.decision.action == "hold"
        assert "currency" in evaluation.decision.rationale

    def test_invalid_spec_holds(self, engine, session_factory, alice):
        persist_window(session_factory, UP_CLOSES)
        account_id = make_account(session_factory, alice["user_id"])
        bad_spec = dict(eurusd_spec())
        bad_spec["tick_size"] = "0.001"      # not a multiple of pip grid
        evaluation = engine.evaluate({
            "instrument": "EURUSD", "timeframe": "1h",
            "demo_account_id": account_id,
            "instrument_spec": bad_spec,
        }, [])
        assert evaluation.decision.action == "hold"
        assert "invalid" in evaluation.decision.rationale


class TestEndToEndMissionTick:
    def test_app_wiring_registers_engine_and_tick_records_decision(
            self, client, session_factory, alice):
        # The app fixture already wired the engine via register_trading_tools.
        assert "zhimski" in STRATEGY_ENGINES
        persist_window(session_factory, UP_CLOSES)
        account = client.post("/api/v1/tools/demo.account.create/invoke",
                              headers=auth(alice),
                              json={"input": {"starting_balance": 100000,
                                              "currency": "USD",
                                              "label": "adapter"}}).json()["output"]
        mission = client.post("/api/v1/tools/demo.mission.create/invoke",
                              headers=auth(alice),
                              json={"input": {
                                  "demo_account_id": account["id"],
                                  "name": "zhimski adapter mission",
                                  "strategy_name": "zhimski",
                                  "strategy_version": "1.1.0",
                                  "config": {
                                      "instrument": "EURUSD",
                                      "timeframe": "1h",
                                      "demo_account_id": account["id"],
                                      "instrument_spec": eurusd_spec(),
                                      "risk_pct": "0.01",
                                  },
                              }}).json()["output"]
        assert mission["strategy"]["engine_available"] is True

        tick = client.post("/api/v1/tools/demo.mission.tick/invoke",
                           headers=auth(alice),
                           json={"input": {"mission_id": mission["id"]}})
        assert tick.status_code == 200
        payload = tick.json()["output"]
        assert any("decided buy" in note for note in payload["notes"])

        with session_factory() as db:
            events = list(db.scalars(select(DemoMissionEventRow).where(
                DemoMissionEventRow.mission_id == mission["id"],
                DemoMissionEventRow.kind == "decision",
            )))
            assert events
            decision = events[-1].payload["decision"]
            assert decision["action"] == "buy"
            assert decision["quantity"] > 0
            assert decision["inputs_digest"]["engine_version"] == "1.1.0"

    def test_mission_without_engine_reports_gap_honestly(self, session_factory, alice):
        # create_mission (not the tool) with an unregistered strategy name.
        account_id = make_account(session_factory, alice["user_id"])
        with session_factory() as db:
            row = create_mission(
                db, user_id=alice["user_id"], demo_account_id=account_id,
                name="no engine", strategy_name="missing-engine",
                strategy_version="1.0.0", config={"instrument": "EURUSD",
                                                   "timeframe": "1h"},
            )
            db.commit()
            assert row.state == "paused"
            assert "not registered" in row.state_reason
