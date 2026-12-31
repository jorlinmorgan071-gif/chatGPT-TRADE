"""Forward tools over HTTP: observe, evaluate, stats, export + honesty."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from moneypulator.db.models import ForwardDecisionRow, ForwardEvaluationRow
from moneypulator.market_data.contracts import Candle as MdCandle
from moneypulator.market_data.contracts import CandleSeries as MdCandleSeries
from moneypulator.market_data.contracts import (
    DataQuality,
    Timeframe,
)
from moneypulator.market_data.persistence import persist_candles

from .conftest import UP_CLOSES, auth, candle_dicts


def invoke(client, user, tool: str, input: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user), json={"input": input}
    )


def observe(client, alice, *, kind="trend_following", horizon=5) -> dict:
    response = invoke(client, alice, "forward.observe", {
        "kind": kind,
        "candles": candle_dicts(UP_CLOSES),
        "instrument": "EURUSD",
        "timeframe": "1h",
        "horizon_bars": horizon,
    })
    assert response.status_code == 200
    return response.json()["output"]


class TestForwardObserve:
    def test_records_immutable_decision(self, client, alice):
        output = observe(client, alice)
        record = output["record"]
        assert record["action"] == "BUY"
        assert record["strategy"] == {"kind": "trend_following", "version": "1.0.0"}
        assert record["horizon"]["bars"] == 5
        assert record["levels"]["entry"] is not None
        assert record["levels"]["stop"] is not None
        assert record["data_source"].startswith("caller-supplied")
        assert record["evaluated"] is False
        assert record["evaluation_rules"]["stop_before_target_in_same_bar"] is True
        assert output["decision"]["evidence"]["probability"] is None

    def test_insufficient_data_still_records_wait(self, client, alice):
        response = invoke(client, alice, "forward.observe", {
            "kind": "trend_following",
            "candles": candle_dicts(UP_CLOSES[:30]),
            "instrument": "EURUSD", "timeframe": "1h", "horizon_bars": 5,
        })
        assert response.status_code == 200
        record = response.json()["output"]["record"]
        assert record["action"] == "WAIT"

    def test_unknown_kind_422(self, client, alice):
        response = invoke(client, alice, "forward.observe", {
            "kind": "nonsense", "candles": candle_dicts(UP_CLOSES),
            "instrument": "EURUSD", "timeframe": "1h", "horizon_bars": 5,
        })
        assert response.status_code == 422

    def test_permission_tier(self, app, client, alice):
        security = app.state.security
        from moneypulator.events.ambient import bind_session

        with app.state.session_factory() as db:
            with bind_session(db):
                _, token = security.create_api_key(
                    db, user_id=alice["user_id"], label="narrow",
                    scopes=["tools:invoke"],
                )
            db.commit()
        response = invoke(client, {"token": token}, "forward.observe", {
            "kind": "trend_following", "candles": candle_dicts(UP_CLOSES),
            "instrument": "EURUSD", "timeframe": "1h", "horizon_bars": 5,
        })
        assert response.status_code == 403
        assert "demo:trade" in response.json()["error"]["details"]["missing"]


def persist_post_window(session_factory, decided_at, bars: int,
                        *, open_=12.4, high=13.5, low=12.4, close=13.0):
    """Persist a post-decision 1h window (above the BUY's stop)."""
    candles = [
        MdCandle(
            opened_at=decided_at + timedelta(hours=i + 1),
            open=open_, high=high, low=low, close=close, volume=100.0,
        )
        for i in range(bars)
    ]
    with session_factory() as db:
        persist_candles(db, MdCandleSeries(
            instrument="EURUSD", timeframe=Timeframe.H1,
            provider="forward-test", quality=DataQuality.HISTORICAL,
            candles=candles,
        ))
        db.commit()


class TestForwardEvaluate:

    def test_evaluate_pending_idempotent(self, session_factory, client, alice):
        output = observe(client, alice)
        with session_factory() as db:
            row = db.get(ForwardDecisionRow, output["decision_id"])
            decided_at = row.decided_at
        persist_post_window(session_factory, decided_at, bars=5)

        first = invoke(client, alice, "forward.evaluate", {}).json()["output"]
        second = invoke(client, alice, "forward.evaluate", {}).json()["output"]
        assert first["evaluated_now"] == 1
        assert second["evaluated_now"] == 0
        assert second["already_evaluated"] >= 1

        with session_factory() as db:
            rows = list(db.scalars(select(ForwardEvaluationRow).where(
                ForwardEvaluationRow.decision_id == output["decision_id"])))
        assert len(rows) == 1
        # trend_following BUYs carry a stop but no target (by design), and
        # the window never dips to the stop -> honest outcome: neither.
        assert rows[0].outcome == "neither"
        assert float(rows[0].mfe_price) > 0

    def test_single_decision_id(self, session_factory, client, alice):
        output = observe(client, alice)
        response = invoke(client, alice, "forward.evaluate", {
            "decision_id": output["decision_id"],
        })
        assert response.status_code == 200
        result = response.json()["output"]["results"][0]
        assert result["decision_id"] == output["decision_id"]
        assert result["outcome"] == "unevaluable"  # no post observations yet

    def test_unknown_decision_422(self, client, alice):
        response = invoke(client, alice, "forward.evaluate", {
            "decision_id": "fwd_nonexistent",
        })
        assert response.status_code == 422

    def test_isolation(self, client, alice, bob):
        output = observe(client, alice)
        response = invoke(client, bob, "forward.evaluate", {
            "decision_id": output["decision_id"],
        })
        assert response.status_code == 422


class TestForwardStatsAndExport:
    def _evaluate_one(self, session_factory, client, alice):
        output = observe(client, alice)
        with session_factory() as db:
            row = db.get(ForwardDecisionRow, output["decision_id"])
            decided_at = row.decided_at
        persist_post_window(session_factory, decided_at, bars=5)
        invoke(client, alice, "forward.evaluate", {})
        return output["decision_id"]

    def test_stats_shape_and_disclaimer(self, session_factory, client, alice):
        self._evaluate_one(session_factory, client, alice)
        response = invoke(client, alice, "forward.stats", {"group_by": "strategy"})
        assert response.status_code == 200
        stats = response.json()["output"]
        assert stats["groups"]
        group = stats["groups"][0]
        assert group["total_decisions"] >= 1
        assert group["by_outcome"] == {"neither": 1}
        # No resolved scenarios yet -> hit rate undefined, honestly null.
        assert group["hit_rate"] is None
        assert "Neither is a calibrated probability" in stats["disclaimer"]

    def test_export_contains_record_and_evaluation(
            self, session_factory, client, alice, bob):
        decision_id = self._evaluate_one(session_factory, client, alice)
        response = invoke(client, alice, "forward.export", {})
        assert response.status_code == 200
        export = response.json()["output"]
        entry = next(r for r in export["records"]
                     if r["decision"]["id"] == decision_id)
        assert entry["decision"]["evaluated"] is True
        assert entry["evaluation"]["outcome"] == "neither"
        assert entry["evaluation"]["observations_used"] == 5
        assert entry["evaluation"]["mfe_price"] > 0
        # Isolation: bob sees nothing.
        bob_export = invoke(client, bob, "forward.export", {}).json()["output"]
        assert bob_export["count"] == 0

    def test_execution_recording(self, session_factory, client, alice):
        observe(client, alice)
        invoke(client, alice, "forward.stats", {})
        from moneypulator.db.models import ToolExecution

        with session_factory() as db:
            rows = list(db.scalars(select(ToolExecution).where(
                ToolExecution.tool_name == "forward.observe")))
            assert rows and rows[-1].status == "succeeded"
