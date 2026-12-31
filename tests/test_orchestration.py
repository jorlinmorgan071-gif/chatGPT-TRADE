"""Orchestration engine: workflows, success/partial/failed missions, conflicts."""

from __future__ import annotations

from sqlalchemy import select

from moneypulator.db.models import EventRecord, Mission, MissionTask
from moneypulator.orchestration.models import TaskOutcome, TaskStatus
from moneypulator.orchestration.workflows import _aggregate_research

from .conftest import auth


class TestWorkflows:
    def test_workflow_listing(self, client, alice):
        workflows = client.get("/api/v1/missions/workflows", headers=auth(alice)).json()
        assert "research_question" in [w["name"] for w in workflows]

    def test_unknown_workflow_404(self, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "nonexistent", "input": {}},
        )
        assert response.status_code == 404

    def test_invalid_workflow_input_422(self, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question", "input": {"question": "q", "expressions": []}},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_failed"

    def test_orchestrator_permission_required(self, client):
        response = client.post(
            "/api/v1/missions",
            json={"workflow": "research_question", "input": {}},
        )
        assert response.status_code == 401


class TestMissionExecution:
    def test_successful_mission_computes_and_persists(self, session_factory, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={
                "workflow": "research_question",
                "input": {
                    "question": "position sizing check",
                    "expressions": ["100000 * 0.01", "sqrt(2)**2"],
                    "memory_query": "risk rules",
                },
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "succeeded"
        assert payload["error_count"] == 0
        assert abs(payload["summary"]["answers"]["100000 * 0.01"] - 1000.0) < 1e-9
        assert abs(payload["summary"]["answers"]["sqrt(2)**2"] - 2.0) < 1e-9
        assert payload["summary"]["memory"] is not None
        assert len(payload["tasks"]) == 3  # 2 math + 1 memory
        assert all(t["status"] == "succeeded" for t in payload["tasks"])
        assert payload["trace_id"].startswith("trc_")

        with session_factory() as db:
            mission = db.get(Mission, payload["mission_id"])
            assert mission is not None and mission.status == "succeeded"
            tasks = list(db.scalars(
                select(MissionTask).where(MissionTask.mission_id == mission.id)
            ))
            assert len(tasks) == 3
            started = db.scalar(
                select(EventRecord).where(
                    EventRecord.name == "MISSION_STARTED",
                    EventRecord.causation_id == mission.id,
                )
            )
            completed = db.scalar(
                select(EventRecord).where(
                    EventRecord.name == "MISSION_COMPLETED",
                    EventRecord.causation_id == mission.id,
                )
            )
            assert started is not None
            assert completed is not None

    def test_mission_with_failing_task_is_partial(self, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={
                "workflow": "research_question",
                "input": {"question": "mixed", "expressions": ["1+1", "1/0"]},
            },
        )
        payload = response.json()
        assert payload["status"] == "partial"
        assert payload["error_count"] == 1
        statuses = {t["task_key"]: t["status"] for t in payload["tasks"]}
        assert statuses["expr-0"] == "succeeded"
        assert statuses["expr-1"] == "failed"
        failure = next(t for t in payload["tasks"] if t["task_key"] == "expr-1")
        assert failure["error"]["code"] == "validation_failed"
        # the succeeded part still produced its answer
        assert payload["summary"]["answers"]["1+1"] == 2.0

    def test_all_tasks_failing_mission_is_failed(self, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={
                "workflow": "research_question",
                "input": {"question": "doomed", "expressions": ["1/0"]},
            },
        )
        payload = response.json()
        assert payload["status"] == "failed"
        assert payload["error_count"] == 1

    def test_cross_check_produces_consistent_results(self, client, alice):
        response = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={
                "workflow": "research_question",
                "input": {"question": "verify", "expressions": ["6*7"], "cross_check": True},
            },
        )
        payload = response.json()
        assert payload["status"] == "succeeded"
        assert payload["summary"]["cross_check_conflicts"] == []
        assert len(payload["tasks"]) == 2  # original + check

    def test_mission_history_and_detail(self, client, alice):
        first = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "a", "expressions": ["1+1"]}},
        ).json()
        client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "b", "expressions": ["2+2"]}},
        )
        listing = client.get("/api/v1/missions", headers=auth(alice)).json()
        assert len(listing["items"]) == 2

        detail = client.get(f"/api/v1/missions/{first['mission_id']}", headers=auth(alice))
        assert detail.status_code == 200
        assert detail.json()["summary"]["answers"] == {"1+1": 2.0}


class TestConflictDetection:
    """Unit test of the aggregation contract (conflicting-result detection)."""

    def test_conflicting_cross_check_values_detected(self):
        from moneypulator.orchestration.workflows import ResearchQuestionInput

        input_model = ResearchQuestionInput(question="q", expressions=["2+2"])
        outcomes = [
            TaskOutcome(task_key="expr-0", capability="math", status=TaskStatus.SUCCEEDED,
                        output={"expression": "2+2", "value": 4.0}),
            TaskOutcome(task_key="expr-0-check", capability="math", status=TaskStatus.SUCCEEDED,
                        output={"expression": "2+2", "value": 5.0}),
        ]
        summary = _aggregate_research(input_model, outcomes)
        assert summary["cross_check_conflicts"] == [
            {"expression": "2+2", "values": [4.0, 5.0]}
        ]

    def test_consistent_values_produce_no_conflict(self):
        from moneypulator.orchestration.workflows import ResearchQuestionInput

        input_model = ResearchQuestionInput(question="q", expressions=["2+2"])
        outcomes = [
            TaskOutcome(task_key="expr-0", capability="math", status=TaskStatus.SUCCEEDED,
                        output={"expression": "2+2", "value": 4.0}),
            TaskOutcome(task_key="expr-0-check", capability="math", status=TaskStatus.SUCCEEDED,
                        output={"expression": "2+2", "value": 4.0}),
        ]
        summary = _aggregate_research(input_model, outcomes)
        assert summary["cross_check_conflicts"] == []

    def test_failed_tasks_excluded_from_conflicts(self):
        from moneypulator.orchestration.workflows import ResearchQuestionInput

        input_model = ResearchQuestionInput(question="q", expressions=["2+2"])
        outcomes = [
            TaskOutcome(task_key="expr-0", capability="math", status=TaskStatus.SUCCEEDED,
                        output={"expression": "2+2", "value": 4.0}),
            TaskOutcome(task_key="expr-0-check", capability="math", status=TaskStatus.FAILED,
                        error={"code": "validation_failed"}),
        ]
        summary = _aggregate_research(input_model, outcomes)
        assert summary["cross_check_conflicts"] == []
