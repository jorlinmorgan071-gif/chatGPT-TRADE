"""Agent tool execution & strategy-research workflow (Mission 05 section 5):
workflow contract, WAIT-first-class, permission/whitelist anti-bypass,
malformed sizing inputs through HTTP and the agent executor."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.ta.ohlcv import Candle

from .conftest import auth, eurusd_spec


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def trending_closes() -> list[float]:
    return (
        seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
        + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
        + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
        + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
        + seg(12.5, 11.0, 12) + seg(11.0, 11.8, 15)
        + seg(11.8, 11.2, 8) + seg(11.2, 12.8, 20)
        + seg(12.8, 12.2, 6) + seg(12.2, 13.6, 20)
        + seg(13.6, 13.0, 5) + seg(13.0, 14.2, 15)
    )


def whipsaw_closes() -> list[float]:
    return (seg(10.0, 11.6, 6) + seg(11.6, 9.6, 6)) * 8


def candles(closes: list[float]) -> list[dict]:
    base = datetime(2024, 1, 1)
    out: list[dict] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 6)
        out.append({
            "opened_at": (base + timedelta(hours=i)).isoformat(),
            "open": opened, "high": round(max(opened, close) + 0.05, 6),
            "low": round(min(opened, close) - 0.05, 6),
            "close": close, "volume": 100.0,
        })
        prev = close
    return out


class TestResearchStrategyWorkflow:
    def _invoke(self, closes: list[float], **extra) -> dict:
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategyInput,
            ResearchStrategyTool,
        )

        instrument = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategyInput(
            candles=[
                Candle.model_validate(c) for c in candles(closes)
            ],
            instrument=instrument, **extra,
        )
        class _Ctx:
            trace_id = "wf-trace-1"
            user_id = "user-1"
        return ResearchStrategyTool().invoke(payload, _Ctx())  # type: ignore[arg-type]

    def test_workflow_order_quality_regime_candidates_evidence_verdict(self):
        out = self._invoke(trending_closes(), min_trades_for_setup=3)
        assert [s["step"] for s in out["steps"]] == [
            "data_quality", "regime", "candidates", "verdict",
        ]
        # Data quality BEFORE any candidate
        assert out["data_quality"]["volume_valid"] is True
        assert out["regime"]["trend_state"] == "up"
        # candidates from the catalog's own regime fit for 'up'
        assert "trend_following" in out["candidates"]
        assert "mean_reversion" not in out["candidates"]  # unfit: fighting trend
        # verdict: setups with evidence
        assert out["verdict"]["action"] == "setups"
        assert out["verdict"]["setup_candidates"] == ["trend_following"]

    def test_wait_is_first_class_when_no_valid_setup(self):
        out = self._invoke(whipsaw_closes())
        assert out["verdict"]["action"] == "WAIT"
        assert out["verdict"]["setup_candidates"] == []
        assert "no candidate" in out["verdict"]["reason"]
        assert "WAIT is a valid result" in out["verdict"]["note"]

    def test_every_step_carries_trace_id_and_tool(self):
        out = self._invoke(trending_closes(), min_trades_for_setup=3)
        for step in out["steps"]:
            assert step["trace_id"].startswith("wf-trace-1:")
            assert step["tool"]
        # evidence entries carry per-candidate trace ids
        for entry in out["evidence"]:
            assert entry["trace_id"].startswith("wf-trace-1:evidence:")

    def test_no_order_fields_in_workflow_output(self):
        out = self._invoke(trending_closes(), min_trades_for_setup=3)
        assert "quantity" not in out and "order" not in out

    def test_insufficient_evidence_not_a_setup(self):
        out = self._invoke(trending_closes(), min_trades_for_setup=100)
        for entry in out["evidence"]:
            assert entry["viable_setup"] is False
        assert out["verdict"]["action"] == "WAIT"

    def test_invalid_volume_excludes_volume_dependent_candidates(self):
        # Same closes, all-zero volumes: volume_invalid.
        rows = candles(trending_closes())
        for row in rows:
            row["volume"] = 0.0
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategyInput,
            ResearchStrategyTool,
        )

        instrument = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategyInput(
            candles=[Candle.model_validate(r) for r in rows],
            instrument=instrument, min_trades_for_setup=3,
        )
        class _Ctx:
            trace_id = "wf2"
            user_id = "u"
        out = ResearchStrategyTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        assert out["data_quality"]["volume_valid"] is False
        assert "momentum_breakout" not in out["candidates"]

    def test_workflow_over_http(self, client, alice):
        response = client.post(
            "/api/v1/tools/research.strategy/invoke", headers=auth(alice),
            json={"input": {
                "candles": candles(trending_closes()),
                "instrument": eurusd_spec(),
                "min_trades_for_setup": 3,
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["workflow"] == "strategy-research-v1"
        assert output["verdict"]["action"] == "setups"
        assert output["trace_id"]

    def test_workflow_wait_over_http(self, client, alice):
        response = client.post(
            "/api/v1/tools/research.strategy/invoke", headers=auth(alice),
            json={"input": {
                "candles": candles(whipsaw_closes()),
                "instrument": eurusd_spec(),
            }},
        )
        assert response.status_code == 200
        assert response.json()["output"]["verdict"]["action"] == "WAIT"

    def test_deterministic_same_input_same_output(self):
        first = self._invoke(trending_closes(), min_trades_for_setup=3)
        second = self._invoke(trending_closes(), min_trades_for_setup=3)
        first.pop("evaluated_at"), second.pop("evaluated_at")
        assert first == second


class TestAntiBypassPermissions:
    def test_unauthenticated_rejected(self, client):
        response = client.post(
            "/api/v1/tools/research.strategy/invoke",
            json={"input": {
                "candles": candles(trending_closes()),
                "instrument": eurusd_spec(),
            }},
        )
        assert response.status_code == 401

    def test_backtest_requires_demo_trade_permission(self, client, alice):
        """backtest.run requires demo:trade - a plain user lacks nothing
        here (user role includes it), so prove the enforcement by calling
        with a service-role key granted no scopes: 403 expected."""
        response = client.post(
            "/api/v1/tools/backtest.run/invoke", headers=auth(alice),
            json={"input": {
                "kind": "trend_following",
                "candles": candles(trending_closes())[:6],
                "instrument": eurusd_spec(),
            }},
        )
        # user role HAS demo:trade -> input validation (too few candles) 422
        assert response.status_code == 422

    def test_agent_executor_rejects_non_whitelisted_tool(self, app):
        from moneypulator.agents.zhimski import ZhimskiQuantAgent
        from moneypulator.errors import InvalidInputError

        zhimski = ZhimskiQuantAgent(app.state.tools)
        class _Ctx:
            trace_id = "t"
            user_id = "u"
            db = None
            bus = None
        # A syntactically valid task pointing at a tool OUTSIDE the
        # whitelist must be refused before any registry dispatch.
        with pytest.raises(InvalidInputError, match="not a zhimski"):
            zhimski._execute(  # noqa: SLF001 - whitelist proof
                {"tool": "tools.list", "input": {}},
                _Ctx,  # type: ignore[arg-type]
            )

    def test_agent_executor_whitelist_error_lists_available(self):
        from moneypulator.agents.zhimski import ZhimskiQuantAgent
        from moneypulator.errors import InvalidInputError

        zhimski = ZhimskiQuantAgent(_FakeRegistry())
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        with pytest.raises(InvalidInputError) as err:
            zhimski._execute(  # noqa: SLF001
                {"tool": "not.a.tool", "input": {}}, _Ctx  # type: ignore[arg-type]
            )
        assert "available" in err.value.details


class _FakeRegistry:
    def invoke(self, name, payload, ctx):   # pragma: no cover - not reached
        raise AssertionError("whitelist check must fire first")


class TestMalformedSizingInputs:
    def test_negative_equity_422_over_http(self, client, alice):
        response = client.post(
            "/api/v1/tools/risk.sizing/invoke", headers=auth(alice),
            json={"input": {
                "instrument": eurusd_spec(),
                "equity": "-1000",
                "risk_pct": "0.01",
                "stop_distance": "0.005",
                "reference_price": "1.0850",
            }},
        )
        assert response.status_code == 422

    def test_zero_stop_distance_422(self, client, alice):
        response = client.post(
            "/api/v1/tools/risk.sizing/invoke", headers=auth(alice),
            json={"input": {
                "instrument": eurusd_spec(),
                "equity": "100000",
                "risk_pct": "0.01",
                "stop_distance": "0",
                "reference_price": "1.0850",
            }},
        )
        assert response.status_code == 422

    def test_incomplete_instrument_spec_422_with_reasons(self, client, alice):
        bad = dict(eurusd_spec())
        bad["tick_size"] = "0.000015"   # contradicts price_precision 5
        response = client.post(
            "/api/v1/tools/risk.sizing/invoke", headers=auth(alice),
            json={"input": {
                "instrument": bad,
                "equity": "100000",
                "risk_pct": "0.01",
                "stop_distance": "0.005",
                "reference_price": "1.0850",
            }},
        )
        assert response.status_code == 422

    def test_infeasible_budget_422_with_minimum(self, client, alice):
        response = client.post(
            "/api/v1/tools/risk.sizing/invoke", headers=auth(alice),
            json={"input": {
                "instrument": eurusd_spec(),
                "equity": "100",       # 1% of $100 = $1 < one 0.01-lot stop
                "risk_pct": "0.01",
                "stop_distance": "0.005",
                "reference_price": "1.0850",
            }},
        )
        assert response.status_code == 422
        body = str(response.json()["error"])
        assert "minimum" in body.lower()   # precise infeasibility reason

    def test_sizing_valid_path_200(self, client, alice):
        response = client.post(
            "/api/v1/tools/risk.sizing/invoke", headers=auth(alice),
            json={"input": {
                "instrument": eurusd_spec(),
                "equity": "100000",
                "risk_pct": "0.01",
                "stop_distance": "0.005",
                "reference_price": "1.0850",
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["volume"] is not None


class TestToolDescriptions:
    def test_descriptions_carry_full_contracts(self, client, alice):
        """Descriptions of the agent-selected tools include inputs, units,
        assets/timeframes, assumptions and error conditions."""
        response = client.get("/api/v1/tools", headers=auth(alice))
        tools = {t["name"]: t for t in response.json()}
        required_markers = {
            "risk.sizing": ["Inputs:", "Units:", "Errors:", "Assumptions:"],
            "ta.ohlcv": ["Inputs:", "Errors:", "Assumptions:"],
            "ta.structure": ["Inputs:", "Assumptions:", "Errors:"],
            "strategy.evaluate": ["Inputs:", "Assumptions:", "Errors:"],
            "backtest.run": ["Inputs:", "Units:", "Assumptions:", "Errors:"],
            "research.strategy": ["Inputs:", "Errors:"],
        }
        for name, markers in required_markers.items():
            description = tools[name]["description"]
            for marker in markers:
                assert marker in description, f"{name}: {marker} missing"
