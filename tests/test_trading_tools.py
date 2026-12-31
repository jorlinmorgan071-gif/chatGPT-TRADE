"""Trading tools over HTTP: validation, permissions, persistence, honesty."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from moneypulator.db.models import PerformanceMetric, Strategy, ToolExecution

from .conftest import UP_CLOSES, auth, candle_dicts, eurusd_spec

TOOL_NAMES = [
    "math.pips", "math.trade", "math.stats", "math.montecarlo", "math.kelly",
    "risk.sizing", "ta.ohlcv", "ta.sma", "ta.ema", "ta.rsi", "ta.macd",
    "ta.bollinger", "ta.atr", "ta.structure", "ta.fibonacci",
    "strategy.list", "strategy.evaluate", "strategy.register", "backtest.run",
]


def invoke(client, user, tool: str, input: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke",
        headers=auth(user),
        json={"input": input},
    )


def up_candles(**kwargs) -> list[dict]:
    return candle_dicts(UP_CLOSES, **kwargs)


class TestDiscovery:
    def test_all_trading_tools_listed_operational(self, client, alice):
        response = client.get("/api/v1/tools", headers=auth(alice))
        assert response.status_code == 200
        tools = {t["name"]: t for t in response.json()}
        for name in TOOL_NAMES:
            assert name in tools, f"missing tool {name}"
            assert tools[name]["status"] == "operational"
            assert tools[name]["input_schema"]
        assert tools["strategy.register"]["required_permissions"] == [
            "demo:trade", "tools:invoke",
        ]

    def test_unknown_tool_404(self, client, alice):
        response = invoke(client, alice, "ta.nonexistent", {"candles": []})
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"


class TestMathTools:
    def test_pips(self, client, alice):
        response = invoke(client, alice, "math.pips", {
            "instrument": eurusd_spec(),
            "price_from": "1.0842", "price_to": "1.0852", "volume": "1",
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["pips"] == 10.0
        assert output["value_per_pip"] == 10.0

    def test_trade(self, client, alice):
        response = invoke(client, alice, "math.trade", {
            "instrument": eurusd_spec(), "direction": "long",
            "entry": "1.0842", "exit_price": "1.0852", "volume": "1",
            "stop": "1.0822", "target": "1.0902",
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["gross_pnl"] == 100.0
        assert output["risk_reward"]["ratio"] == 3.0

    def test_stats_with_equity(self, client, alice):
        response = invoke(client, alice, "math.stats", {
            "pnl": [100.0, -50.0, 100.0, -50.0, 100.0],
            "initial_equity": 1000.0,
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["win_rate"] == 0.6
        assert output["expectancy"] == 40.0
        assert output["max_drawdown"]["absolute"] == 50.0
        assert len(output["equity_curve"]) == 6

    def test_montecarlo_reproducible(self, client, alice):
        body = {"initial_equity": "10000", "pnl": ["100", "-50"] * 5, "seed": 11}
        first = invoke(client, alice, "math.montecarlo", body).json()["output"]
        second = invoke(client, alice, "math.montecarlo", body).json()["output"]
        assert first == second
        assert "assumptions" in first

    def test_kelly_labelled(self, client, alice):
        response = invoke(client, alice, "math.kelly",
                          {"win_rate": 0.55, "payoff_ratio": 2.0})
        output = response.json()["output"]
        assert output["full_kelly"] == pytest.approx(0.325)
        assert "never a default sizing instruction" in output["warning"]

    def test_risk_sizing(self, client, alice):
        response = invoke(client, alice, "risk.sizing", {
            "instrument": eurusd_spec(), "equity": "10000", "risk_pct": "0.01",
            "stop_distance": "0.0020", "reference_price": "1.0842",
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["volume"] == "0.5"
        assert output["actual_risk"] == 100.0

    def test_risk_sizing_infeasible_422(self, client, alice):
        response = invoke(client, alice, "risk.sizing", {
            "instrument": eurusd_spec(), "equity": "100", "risk_pct": "0.01",
            "stop_distance": "0.0020", "reference_price": "1.0842",
        })
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_failed"


class TestTaTools:
    def test_rsi(self, client, alice):
        response = invoke(client, alice, "ta.rsi", {
            "candles": up_candles(), "period": 14, "symbol": "EURUSD",
            "timeframe": "1h",
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["symbol"] == "EURUSD"
        assert output["timeframe"] == "1h"
        assert len(output["values"]) == len(UP_CLOSES)
        assert output["window"]["closed_candles"] == len(UP_CLOSES)
        assert output["source"].startswith("caller-supplied")

    def test_rsi_insufficient_422(self, client, alice):
        response = invoke(client, alice, "ta.rsi", {
            "candles": up_candles()[:3], "period": 14,
        })
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "validation_failed"
        assert "closes" in error["message"]

    def test_ohlcv_reports_incomplete_last(self, client, alice):
        response = invoke(client, alice, "ta.ohlcv", {
            "candles": up_candles(complete_last=False),
        })
        output = response.json()["output"]
        assert output["valid"] is True
        assert output["usable_closed_candles"] == len(UP_CLOSES) - 1
        codes = [i["code"] for i in output["summary"]["issues"]]
        assert "incomplete_last" in codes

    def test_ohlcv_rejects_bad_candles(self, client, alice):
        candles = up_candles()[:3]
        candles[1]["high"] = 0.5   # below low: OHLC violation
        response = invoke(client, alice, "ta.ohlcv", {"candles": candles})
        assert response.status_code == 422

    def test_structure(self, client, alice):
        response = invoke(client, alice, "ta.structure", {"candles": up_candles()})
        output = response.json()["output"]
        assert output["trend"]["state"] == "up"
        assert "limitations" in output and "invalidation" in output

    def test_fibonacci_auto_anchored(self, client, alice):
        response = invoke(client, alice, "ta.fibonacci", {"candles": up_candles()})
        output = response.json()["output"]
        assert output["anchors"]["auto_anchored"] is True
        assert output["retracement_levels"]["50.0%"] > 0


class TestStrategyTools:
    def test_strategy_list(self, client, alice):
        response = invoke(client, alice, "strategy.list", {})
        output = response.json()["output"]
        assert output["count"] == 6
        kinds = {s["kind"] for s in output["strategies"]}
        assert kinds == {"trend_following", "mean_reversion",
                         "momentum_breakout", "breakout_retest",
                         "volatility_squeeze", "ema_pullback"}

    def test_strategy_evaluate_buy(self, client, alice):
        response = invoke(client, alice, "strategy.evaluate", {
            "kind": "trend_following", "candles": up_candles(),
        })
        assert response.status_code == 200
        decision = response.json()["output"]["decision"]
        assert decision["action"] == "BUY"
        assert decision["evidence"]["probability"] is None
        assert "no calibrated probability" in decision["evidence"]["probability_note"]

    def test_strategy_evaluate_unknown_kind_422(self, client, alice):
        response = invoke(client, alice, "strategy.evaluate", {
            "kind": "nonsense", "candles": up_candles(),
        })
        assert response.status_code == 422
        assert "available" in str(response.json()["error"]["details"])

    def test_strategy_register_persists(self, session_factory, client, alice):
        response = invoke(client, alice, "strategy.register", {
            "name": "Trend 20/50", "kind": "trend_following",
            "parameters": {"fast": 15},
        })
        assert response.status_code == 200
        strategy_id = response.json()["output"]["strategy_id"]
        with session_factory() as db:
            row = db.get(Strategy, strategy_id)
            assert row is not None
            assert row.user_id == alice["user_id"]
            assert row.kind == "trend_following"
            assert row.status == "draft"
            assert row.parameters["fast"] == 15

    def test_backtest_run_with_persistence(self, session_factory, client, alice):
        strategy_id = invoke(client, alice, "strategy.register", {
            "name": "Trend default", "kind": "trend_following",
        }).json()["output"]["strategy_id"]

        response = invoke(client, alice, "backtest.run", {
            "kind": "trend_following",
            "candles": up_candles(),
            "instrument": eurusd_spec(),
            "initial_equity": "1000000",
            "strategy_id": strategy_id,
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["trade_count"] >= 1
        assert output["assumptions"][0].startswith("decisions at bar close")
        assert output["persisted"]["strategy_id"] == strategy_id
        assert "expectancy" in output["persisted"]["metrics_written"]

        with session_factory() as db:
            metrics = list(db.scalars(select(PerformanceMetric).where(
                PerformanceMetric.user_id == alice["user_id"])))
            names = {m.metric_name for m in metrics}
            assert "expectancy" in names and "win_rate" in names
            row = db.get(Strategy, strategy_id)
            assert row is not None
            assert "last_backtest" in (row.evidence or {})

    def test_backtest_isolation_other_users_strategy(self, client, alice, bob):
        strategy_id = invoke(client, alice, "strategy.register", {
            "name": "Alice trend", "kind": "trend_following",
        }).json()["output"]["strategy_id"]
        response = invoke(client, bob, "backtest.run", {
            "kind": "trend_following",
            "candles": up_candles(),
            "instrument": eurusd_spec(),
            "initial_equity": "1000000",
            "strategy_id": strategy_id,
        })
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"

    def test_walk_forward_and_sweep_sections(self, client, alice):
        long_closes = UP_CLOSES + UP_CLOSES[:40] + UP_CLOSES[:30]
        response = invoke(client, alice, "backtest.run", {
            "kind": "trend_following",
            "candles": candle_dicts(long_closes),
            "instrument": eurusd_spec(),
            "initial_equity": "1000000",
            "walk_forward_folds": 2,
            "param_sweep": [{"stop_atr": 1.5}],
            "split_validation": True,
        })
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["walk_forward"]["folds"] == 2
        assert len(output["sensitivity"]["runs"]) == 1
        assert output["split_validation"]["segments"]["in_sample"]


class TestPermissionsAndRecording:
    def test_register_denied_without_demo_trade(self, app, client, alice):
        security = app.state.security
        with app.state.session_factory() as db:
            with __import__(
                "moneypulator.events.ambient", fromlist=["bind_session"]
            ).bind_session(db):
                _, token = security.create_api_key(
                    db, user_id=alice["user_id"], label="narrow",
                    scopes=["tools:invoke"],
                )
            db.commit()
        response = invoke(client, {"token": token}, "strategy.register", {
            "name": "X", "kind": "trend_following",
        })
        assert response.status_code == 403
        error = response.json()["error"]
        assert error["code"] == "forbidden"
        assert "demo:trade" in error["details"]["missing"]

    def test_invocations_recorded(self, session_factory, client, alice):
        invoke(client, alice, "ta.rsi", {"candles": up_candles()})
        with session_factory() as db:
            rows = list(db.scalars(select(ToolExecution).where(
                ToolExecution.tool_name == "ta.rsi")))
            assert rows and rows[-1].status == "succeeded"
            assert rows[-1].principal_user_id == alice["user_id"]
            assert rows[-1].output["symbol"] is None

    def test_failed_invocation_still_recorded(self, session_factory, client, alice):
        invoke(client, alice, "ta.rsi", {"candles": up_candles()[:3]})
        with session_factory() as db:
            rows = list(db.scalars(select(ToolExecution).where(
                ToolExecution.tool_name == "ta.rsi")))
            assert rows[-1].status == "failed"

    def test_failed_execution_does_not_stall_on_event_lock(
            self, session_factory, client, alice):
        """Regression (platform fix): TOOL_EXECUTION_STARTED must not hold the
        SQLite write lock during tool execution - a failing tool used to
        stall ~5s in the independent audit writer and deadlocked parallel
        mission tasks. Events still persist with the caller's transaction."""
        from time import monotonic

        from moneypulator.db.models import EventRecord

        start = monotonic()
        response = invoke(client, alice, "ta.rsi", {"candles": up_candles()[:3]})
        elapsed = monotonic() - start
        assert response.status_code == 422
        assert elapsed < 2.0, f"failing invocation took {elapsed:.2f}s (lock stall)"
        with session_factory() as db:
            names = {r.name for r in db.scalars(select(EventRecord))}
        assert "TOOL_EXECUTION_FAILED" in names
        assert "TOOL_EXECUTION_STARTED" in names


class TestHonesty:
    def test_outputs_never_fabricate_provider(self, client, alice):
        response = invoke(client, alice, "strategy.evaluate", {
            "kind": "trend_following", "candles": up_candles()[:30],
        })
        decision = response.json()["output"]["decision"]
        # Insufficient data is an honest WAIT, not a fabricated signal.
        assert decision["action"] == "WAIT"
        assert any("insufficient closed candles" in m
                   for m in decision["evidence"]["missing_inputs"])

    def test_decimal_outputs_documented(self, client, alice):
        response = invoke(client, alice, "risk.sizing", {
            "instrument": eurusd_spec(), "equity": "10000", "risk_pct": "0.0115",
            "stop_distance": "0.0020", "reference_price": "1.0842",
        })
        output = response.json()["output"]
        assert Decimal(output["volume"]) == Decimal("0.57")
        assert output["notes"]
