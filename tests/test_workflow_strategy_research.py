"""strategy_research workflow: missions, determinism checks, honest failures."""

from __future__ import annotations

from .conftest import UP_CLOSES, auth, candle_dicts, eurusd_spec


def research_input(**overrides) -> dict:
    payload = {
        "kind": "trend_following",
        "candles": candle_dicts(UP_CLOSES),
        "instrument": eurusd_spec(),
        "initial_equity": "1000000",
    }
    payload.update(overrides)
    return payload


def run_mission(client, alice, **overrides):
    return client.post(
        "/api/v1/missions", headers=auth(alice),
        json={"workflow": "strategy_research", "input": research_input(**overrides)},
    )


class TestWorkflowListing:
    def test_workflow_listed_with_description(self, client, alice):
        workflows = client.get(
            "/api/v1/missions/workflows", headers=auth(alice)).json()
        names = {w["name"] for w in workflows}
        assert {"research_question", "strategy_research"} <= names


class TestMissionExecution:
    def test_successful_mission(self, session_factory, client, alice):
        response = run_mission(client, alice)
        assert response.status_code == 200
        mission = response.json()
        assert mission["status"] == "succeeded"
        summary = mission["summary"]
        assert summary["signal"]["action"] == "BUY"
        assert summary["backtest"]["trade_count"] >= 1
        assert summary["backtest"]["initial_equity"] == "1000000"
        assert summary["deterministic_consistency"] is None
        assert summary["task_failures"] == []
        assert summary["limitations"][0].startswith("candles are caller-supplied")

    def test_cross_check_reports_consistency(self, client, alice):
        response = run_mission(client, alice, cross_check=True)
        mission = response.json()
        assert mission["status"] == "succeeded"
        assert mission["summary"]["deterministic_consistency"] is True
        task_keys = [t["task_key"] for t in mission["tasks"]]
        assert "signal-check" in task_keys

    def test_unknown_kind_rejected_at_input(self, client, alice):
        response = run_mission(client, alice, kind="nonsense")
        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "validation_failed"
        assert "available" in str(error["details"])

    def test_failed_mission_when_all_tasks_fail(self, client, alice):
        response = run_mission(client, alice, params={"bogus": 1})
        assert response.status_code == 200
        mission = response.json()
        assert mission["status"] == "failed"
        assert mission["error_count"] == 2
        summary = mission["summary"]
        assert summary["signal"] is None
        assert summary["backtest"] is None
        assert {f["task"] for f in summary["task_failures"]} == {"signal", "backtest"}
        assert all(f["code"] == "validation_failed" for f in summary["task_failures"])
        for task in mission["tasks"]:
            assert task["status"] == "failed"
            assert task["error"]["code"] == "validation_failed"

    def test_orchestrator_permission_required(self, client):
        response = client.post(
            "/api/v1/missions",
            json={"workflow": "strategy_research", "input": research_input()},
        )
        assert response.status_code == 401
