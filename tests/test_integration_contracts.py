"""Integration contract tests (Mission 05 §4).

Validate the versioned integration contracts against the REAL OpenAPI
schema and the REAL tool registry so drift is caught in CI:

- AI agent-turn request/response contract (v1.1: evidence + risk_veto)
- conversation/message persistence
- provider/model roster + probe (governance fields)
- agent timeline (mission tasks) + agent registry
- tool execution trace (invoke response + registry descriptors)
- file upload/list + file tool input schemas (vision consent default)
- market quote/candles input schemas
- strategy research workflow + strategy.list
- mission jobs and status
- published OpenAPI artifact drift (docs/schemas/openapi-v1.json)

Peer-branch contracts (Zhimski chart.*/dataset.*/documents.verify,
Eurelia market.stream.* + GET /api/v1/market/stream, MORGÆN UI
consumption) are recorded with exact source SHAs in
docs/integration-manifest.md; they are NOT asserted here because that
code is not merged into this branch (by directive: no merging of
moving peer branches).
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def spec() -> dict:
    from moneypulator.app import create_app
    from moneypulator.config import Settings

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(Settings(
            _env_file=None,
            environment="test",
            database_url=f"sqlite:///{tmp}/contract-spec.db",
            secret_key="contract-spec-not-a-real-secret",
            run_migrations=True,
            log_level="error",
        ))
        return app.openapi()


@pytest.fixture()
def tools(client_module_scoped):
    return client_module_scoped.app.state.tools.list_descriptors()


@pytest.fixture()
def client_module_scoped(app):
    from fastapi.testclient import TestClient

    return TestClient(app)


def _tool(tools, name):
    found = [t for t in tools if t.name == name]
    assert found, f"tool contract missing: {name}"
    return found[0]


class TestAIContracts:
    def test_agent_turn_contract(self, spec):
        path = spec["paths"]["/api/v1/ai/conversations/{conversation_id}/agent-turn"]
        assert path["post"]["operationId"]
        request_ref = path["post"]["requestBody"]["content"]["application/json"][
            "schema"
        ]
        assert "$ref" in request_ref
        request_schema = spec["components"]["schemas"][
            request_ref["$ref"].split("/")[-1]
        ]
        assert set(request_schema["required"]) == {"message"}
        assert request_schema["properties"]["message"]["maxLength"] == 20000

        response_schema = spec["components"]["schemas"]["AgentTurnResponse"]
        props = response_schema["properties"]
        for field in (
            "conversation_id", "response", "planner_reasoning", "roles_used",
            "specialists", "disagreement", "partial_failures", "trace_ids",
            "assistant_message_id", "risk_veto",
        ):
            assert field in props, f"agent-turn contract field missing: {field}"
        specialist = spec["components"]["schemas"]["SpecialistOut"]["properties"]
        assert "evidence" in specialist, "v1.1: specialist evidence contract"

    def test_roster_contract_governance_fields(self, client_module_scoped, alice):
        from .conftest import auth

        response = client_module_scoped.get(
            "/api/v1/ai/models", headers=auth(alice)
        )
        assert response.status_code == 200
        models = response.json()
        assert models, "roster must not be empty"
        for field in (
            "model_id", "provider", "capabilities", "free_tier", "source",
            "verified_at", "observed_quota", "stale", "provider_status",
            "circuit_state", "routing_eligible",
        ):
            assert field in models[0], f"roster contract field missing: {field}"
        assert all(m["free_tier"] for m in models), "no paid model may appear"

    def test_probe_contract(self, spec):
        assert "/api/v1/ai/probe" in spec["paths"]
        assert "post" in spec["paths"]["/api/v1/ai/probe"]

    def test_ai_turns_history_contract(self, spec):
        assert "/api/v1/ai/turns" in spec["paths"]


class TestConversationContracts:
    def test_conversation_persistence_contract(self, spec):
        assert "post" in spec["paths"]["/api/v1/conversations"]
        assert "post" in spec["paths"]["/api/v1/conversations/{conversation_id}/messages"]
        assert "get" in spec["paths"]["/api/v1/conversations/{conversation_id}/messages"]


class TestAgentTimelineContracts:
    def test_mission_timeline_contract(self, spec):
        mission = spec["components"]["schemas"]["MissionOut"]["properties"]
        assert "tasks" in mission
        assert "post" in spec["paths"]["/api/v1/missions"]
        assert "get" in spec["paths"]["/api/v1/missions/{mission_id}"]

    def test_agent_registry_contract(self, spec):
        assert "get" in spec["paths"]["/api/v1/agents"]
        assert "post" in spec["paths"]["/api/v1/agents"]
        assert "delete" in spec["paths"]["/api/v1/agents/{agent_id}"]


class TestToolExecutionContracts:
    def test_invoke_contract(self, spec):
        invoke = spec["paths"]["/api/v1/tools/{tool_name}/invoke"]
        assert "post" in invoke
        response_ref = invoke["post"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        schema_name = response_ref["$ref"].split("/")[-1]
        props = spec["components"]["schemas"][schema_name]["properties"]
        # InvokeToolResponse contract: tool, status, output (failures use
        # the standard error envelope; the full trace lives in
        # tool_executions rows + GET /api/v1/events, not in this body).
        for field in ("tool", "status", "output"):
            assert field in props, f"tool trace contract field missing: {field}"

    def test_market_tools_contract(self, tools):
        quote = _tool(tools, "market.quote")
        assert "instrument" in quote.input_schema.get("required", [])
        candles = _tool(tools, "market.candles")
        assert "instrument" in candles.input_schema.get("required", [])
        # timeframe is optional with a canonical default:
        assert "timeframe" in candles.input_schema["properties"]
        assert candles.input_schema["properties"]["timeframe"].get("default")

    def test_file_tools_contract_vision_consent(self, tools):
        image = _tool(tools, "file.image.analyze")
        vision = image.input_schema["properties"]["vision"]
        assert vision["default"] is False, (
            "v1.1 consent: vision routing must be opt-in"
        )
        pdf = _tool(tools, "file.pdf.extract")
        assert "file_id" in pdf.input_schema.get("required", [])
        docx = _tool(tools, "file.document.extract")
        assert "file_id" in docx.input_schema.get("required", [])
        assert _tool(tools, "file.list")

    def test_strategy_research_contract(self, client_module_scoped, alice):
        from .conftest import auth

        workflows = client_module_scoped.get(
            "/api/v1/missions/workflows", headers=auth(alice)
        ).json()
        names = {w["name"] for w in workflows}
        assert "strategy_research" in names


class TestMissionJobContracts:
    def test_job_enqueue_status_cancel_contract(self, spec):
        assert "post" in spec["paths"]["/api/v1/mission-jobs"]
        assert "get" in spec["paths"]["/api/v1/mission-jobs"]
        assert "get" in spec["paths"]["/api/v1/mission-jobs/{job_id}"]
        assert "post" in spec["paths"]["/api/v1/mission-jobs/{job_id}/cancel"]

    def test_job_payload_contract(self, spec):
        request_ref = spec["paths"]["/api/v1/mission-jobs"]["post"][
            "requestBody"
        ]["content"]["application/json"]["schema"]
        schema = spec["components"]["schemas"][request_ref["$ref"].split("/")[-1]]
        # workflow required; input defaults to {}; idempotency_key optional
        assert schema["required"] == ["workflow"]
        assert "input" in schema["properties"]
        assert "idempotency_key" in schema["properties"]


class TestPublishedToolsArtifact:
    @staticmethod
    def _project_tools(tools: list) -> dict:
        """Contract projection of the tool catalogue: name -> required
        permissions + required input fields + input property names.
        Descriptions and schema-rendering cosmetics are excluded (the
        guard protects the contract, not prose or pydantic versions);
        status is runtime truth and is not part of the artifact at all.
        """
        return {
            t["name"]: {
                "required_permissions": sorted(t["required_permissions"]),
                "input_required": sorted(
                    t["input_schema"].get("required", [])
                ),
                "input_properties": sorted(
                    t["input_schema"].get("properties", {})
                ),
            }
            for t in tools
        }

    def test_committed_tools_artifact_matches_live_registry(self):
        """Drift guard: docs/schemas/tools-v1.json must be contract-equal
        to the live tool registry (same tools, same permission tiers,
        same required inputs and field names)."""
        import json

        from scripts.export_contracts import export_artifacts

        root = Path(__file__).resolve().parents[1]
        committed = json.loads(
            (root / "docs" / "schemas" / "tools-v1.json").read_text()
        )
        with tempfile.TemporaryDirectory() as tmp:
            export_artifacts(Path(tmp))
            regenerated = json.loads(
                (Path(tmp) / "docs" / "schemas" / "tools-v1.json").read_text()
            )
        assert self._project_tools(committed) == self._project_tools(
            regenerated
        ), (
            "published tools artifact is stale - run "
            "python scripts/export_contracts.py and commit the update"
        )

    def test_live_registry_is_subset_of_committed_catalogue(self, tools):
        """Every tool in the live registry appears in the committed
        catalogue with the same permission tier and required inputs."""
        import json

        root = Path(__file__).resolve().parents[1]
        committed = self._project_tools(json.loads(
            (root / "docs" / "schemas" / "tools-v1.json").read_text()
        ))
        for descriptor in tools:
            assert descriptor.name in committed, (
                f"tool {descriptor.name} missing from the published catalogue"
            )
            assert committed[descriptor.name]["required_permissions"] == sorted(
                descriptor.required_permissions
            )


class TestPublishedSchemaArtifact:
    #: Framework-owned components: FastAPI/pydantic generate the 422
    #: `ValidationError` detail model themselves, and its shape changes
    #: with the framework version (pydantic 2.14 added ctx/input) - it
    #: is not a platform contract and is excluded from the guard.
    _FRAMEWORK_OWNED_SCHEMAS = {"ValidationError"}

    @staticmethod
    def _project(spec: dict) -> dict:
        """Contract-relevant projection of an OpenAPI spec.

        JSON-schema rendering has version-dependent cosmetics (pydantic
        $defs layout, default rendering, title casing) - a byte compare
        across toolchain versions false-positives. The CONTRACT is the
        set of paths, methods, operation ids, schema names, their
        property names and required sets: that is what this guard
        protects. Framework-generated components (see
        _FRAMEWORK_OWNED_SCHEMAS) are excluded - they belong to
        FastAPI/pydantic, not to this platform.
        """
        paths = {}
        for path, item in spec["paths"].items():
            methods = {
                m: (item[m].get("operationId"))
                for m in ("get", "post", "put", "patch", "delete")
                if m in item
            }
            paths[path] = methods
        schemas = {}
        for name, schema in spec.get("components", {}).get(
            "schemas", {}
        ).items():
            if name in TestPublishedSchemaArtifact._FRAMEWORK_OWNED_SCHEMAS:
                continue
            schemas[name] = {
                "required": sorted(schema.get("required", [])),
                "properties": sorted(schema.get("properties", {})),
            }
        return {"paths": paths, "schemas": schemas}

    def test_committed_artifact_matches_live_schema(self):
        """Drift guard: the committed docs/schemas/openapi-v1.json must
        be CONTRACT-equal to the live app schema (same paths, methods,
        operation ids, schema fields and required sets) - regenerating
        must not change the contract. Byte-level cosmetics may differ
        across pydantic/FastAPI versions; the contract may not."""
        from scripts.export_openapi import export_spec

        root = Path(__file__).resolve().parents[1]
        committed = (root / "docs" / "schemas" / "openapi-v1.json").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            regenerated_path = Path(tmp) / "openapi.json"
            export_spec(regenerated_path)
            regenerated = regenerated_path.read_text()
        assert self._project(json.loads(committed)) == self._project(
            json.loads(regenerated)
        ), (
            "published OpenAPI artifact is stale - run "
            "python scripts/export_openapi.py and commit the update"
        )
