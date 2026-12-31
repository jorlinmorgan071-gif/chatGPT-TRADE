"""Zhimski-quant agent: registration, dispatch whitelist, events, missions."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from moneypulator.agents.zhimski import ZhimskiQuantAgent
from moneypulator.db.models import EventRecord
from moneypulator.errors import InvalidInputError
from moneypulator.tools.types import ToolContext

from .conftest import UP_CLOSES, auth, candle_dicts, eurusd_spec


class TestAgentRegistration:
    def test_listed_operational_with_capabilities(self, client, alice):
        response = client.get("/api/v1/agents", headers=auth(alice))
        agents = {a["agent_id"]: a for a in response.json()}
        assert "zhimski-quant" in agents
        agent = agents["zhimski-quant"]
        assert agent["status"] == "operational"
        assert set(agent["capabilities"]) == {"strategy", "backtesting"}
        assert agent["is_builtin"] is True

    def test_agent_detail(self, client, alice):
        response = client.get("/api/v1/agents/zhimski-quant", headers=auth(alice))
        assert response.status_code == 200
        detail = response.json()
        assert detail["agent_id"] == "zhimski-quant"
        assert set(detail["capabilities"]) == {"strategy", "backtesting"}
        assert detail["status"] == "operational"


class TestDispatchWhitelist:
    def _ctx(self, app, alice):
        session = app.state.session_factory()
        return ToolContext(
            user_id=alice["user_id"],
            permissions=frozenset({"tools:invoke", "demo:trade", "memory:read"}),
            trace_id="trc_test_dispatch",
            db=session,
            bus=app.state.bus,
            settings=app.state.settings,
        )

    def test_non_tool_input_rejected(self, app, alice):
        agent = ZhimskiQuantAgent(app.state.tools)
        ctx = self._ctx(app, alice)
        try:
            with pytest.raises(InvalidInputError):
                agent.execute({"tool": None, "input": {}}, ctx)
            with pytest.raises(InvalidInputError):
                agent.execute({"tool": "memory.recall", "input": {"query": "x"}}, ctx)
        finally:
            ctx.db.close()

    def test_dispatch_executes_real_tool(self, app, alice):
        agent = ZhimskiQuantAgent(app.state.tools)
        ctx = self._ctx(app, alice)
        try:
            result = agent.execute({
                "tool": "strategy.evaluate",
                "input": {"kind": "trend_following",
                          "candles": candle_dicts(UP_CLOSES)},
            }, ctx)
            assert result["decision"]["action"] == "BUY"
        finally:
            ctx.db.close()

    def test_dispatch_emits_analysis_completed(self, app, alice, session_factory):
        agent = ZhimskiQuantAgent(app.state.tools)
        ctx = self._ctx(app, alice)
        try:
            agent.execute({
                "tool": "strategy.evaluate",
                "input": {"kind": "trend_following",
                          "candles": candle_dicts(UP_CLOSES)},
            }, ctx)
            ctx.db.commit()
        finally:
            ctx.db.close()
        with session_factory() as db:
            rows = list(db.scalars(select(EventRecord).where(
                EventRecord.name == "ANALYSIS_COMPLETED")))
            assert rows
            assert any(r.producer == "agent:zhimski-quant" for r in rows)
            assert rows[-1].correlation_id == "trc_test_dispatch"


class TestAgentViaMission:
    def test_mission_routes_tasks_to_zhimski(self, session_factory, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={
                "workflow": "strategy_research",
                "input": {
                    "kind": "trend_following",
                    "candles": candle_dicts(UP_CLOSES),
                    "instrument": eurusd_spec(),
                    "initial_equity": "1000000",
                },
            },
        )
        assert response.status_code == 200
        mission = response.json()
        assert mission["status"] == "succeeded"
        for task in mission["tasks"]:
            assert task["assigned_agent"] == "zhimski-quant"
        agents = {a["agent_id"]: a for a in client.get(
            "/api/v1/agents", headers=auth(alice)).json()}
        assert agents["zhimski-quant"]["execution_count"] >= 2
        assert agents["zhimski-quant"]["failure_count"] == 0
