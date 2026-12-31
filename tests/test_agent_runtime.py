"""Agent runtime: plan -> specialists -> validated tool calls -> answer.

The AI provider here is StubScriptedAI - a TEST-ONLY double, clearly
named, never production code. It scripts planner/specialist/aggregator
responses to drive the REAL runtime: real ToolRegistry, real
permissions, real audit/event recording, real persistence. Live
inference verification lives in test_ai_live.py (opt-in).
"""

from __future__ import annotations

import json

from sqlalchemy import select

from moneypulator.agents.ai_runtime import SPECIALIST_ROLES, AgentRuntime
from moneypulator.ai.contracts import (
    CompletionRequest,
    CompletionResult,
    ModelCapability,
    ModelDescriptor,
    ProviderKind,
    ProviderStatus,
    UsageMetadata,
)
from moneypulator.ai.roster import Roster
from moneypulator.ai.router import AIRouter
from moneypulator.ai.service import AIService
from moneypulator.db.models import AITurn, AuditEvent, ToolExecution
from moneypulator.memory.service import MemoryService

from .conftest import auth

STUB_MODEL = ModelDescriptor(
    model_id="stub-free-model",
    provider="stub",
    kind=ProviderKind.ZAI_CLI,
    capabilities=frozenset(
        {ModelCapability.REASONING, ModelCapability.TOOL_CALLING,
         ModelCapability.VISION}
    ),
    free_tier=True,
    source="test fixture",
    priority=1,
)


class StubScriptedAI:
    """TEST-ONLY scripted provider: pops responses from a FIFO queue."""

    def __init__(self, script: list[str]) -> None:
        self.script = list(script)
        self.requests: list[CompletionRequest] = []

    def status(self) -> ProviderStatus:
        return ProviderStatus.OPERATIONAL

    def complete(self, model, request) -> CompletionResult:
        self.requests.append(request)
        text = self.script.pop(0)
        return CompletionResult(
            text=text,
            provider="stub",
            model_id=model.model_id,
            usage=UsageMetadata(prompt_tokens=7, completion_tokens=3),
            latency_ms=1,
        )


def install_runtime(app, script: list[str]) -> None:
    """Replace the app's AI stack with the scripted stub (test-only)."""
    stub = StubScriptedAI(script)
    router = AIRouter(Roster(models=[STUB_MODEL]), {ProviderKind.ZAI_CLI: stub})
    service = AIService(router, app.state.bus)
    app.state.ai_service = service
    app.state.ai_router = router
    app.state.agent_runtime = AgentRuntime(
        settings=app.state.settings,
        ai_service=service,
        tools=app.state.tools,
        memory=MemoryService(),
        bus=app.state.bus,
        session_factory=app.state.session_factory,
    )


def run_turn(client, user, message: str, conversation_id: str | None = None):
    if conversation_id is None:
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(user),
            json={"title": "agent chat"},
        ).json()["id"]
    response = client.post(
        f"/api/v1/ai/conversations/{conversation_id}/agent-turn",
        headers=auth(user), json={"message": message},
    )
    return conversation_id, response


class TestPlanAndDispatch:
    def test_specialists_dispatched_and_answered(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": ["quant_strategy"], "reasoning": "math"}),  # plan
            "FINAL: two plus three is five",                                # quant
            "The quant specialist computed the answer.",                   # aggregate
        ])
        conversation_id, response = run_turn(client, alice, "what is 2+3?")
        assert response.status_code == 201, response.text
        payload = response.json()
        assert payload["roles_used"] == ["quant_strategy"]
        assert payload["response"] == "The quant specialist computed the answer."
        assert payload["specialists"][0]["status"] == "succeeded"
        assert payload["specialists"][0]["model_id"] == "stub-free-model"
        assert payload["partial_failures"] == []

    def test_no_specialists_direct_answer(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": [], "reasoning": "conversational"}),
            "Hello! How can I help you today?",
        ])
        _, response = run_turn(client, alice, "hi there")
        assert response.status_code == 201
        payload = response.json()
        assert payload["roles_used"] == []
        assert "How can I help" in payload["response"]

    def test_messages_and_provenance_persisted(self, client, alice, session_factory):
        install_runtime(client.app, [
            json.dumps({"roles": ["memory_archivist"], "reasoning": "recall"}),
            "FINAL: you saved a note about gold support",
            "Summarized your memory.",
        ])
        conversation_id, response = run_turn(client, alice, "what did I save?")
        assert response.status_code == 201

        with session_factory() as db:
            messages = list(db.scalars(select(
                __import__("moneypulator.db.models", fromlist=["Message"]).Message
            ).where(
                __import__("moneypulator.db.models", fromlist=["Message"]).Message
                .conversation_id == conversation_id
            )))
            roles = [m.role for m in messages]
            assert roles[-2:] == ["user", "assistant"]

            turns = list(db.scalars(select(AITurn).where(
                AITurn.conversation_id == conversation_id
            )))
            assert len(turns) == 3  # plan + specialist + aggregate
            assert all(t.status == "succeeded" for t in turns)
            assert all(t.provider == "stub" for t in turns)
            assert turns[0].prompt_tokens == 7  # real usage metadata persisted
            assert turns[0].routing is not None  # routing provenance persisted
            assert turns[0].routing["attempts"][-1]["status"] == "succeeded"


class TestToolProtocolThroughRegistry:
    def test_model_tool_call_executes_via_registry_with_full_contract(
        self, client, alice, session_factory
    ):
        install_runtime(client.app, [
            json.dumps({"roles": ["quant_strategy"], "reasoning": "math"}),
            'TOOL_CALL: {"tool": "math.evaluate", "input": {"expression": "12*11"}}',
            "FINAL: the exact answer is 132",
            "The quant specialist computed 132.",
        ])
        _, response = run_turn(client, alice, "what is 12 times 11?")
        assert response.status_code == 201
        specialist = response.json()["specialists"][0]
        assert specialist["tool_calls"][0]["tool"] == "math.evaluate"
        assert specialist["tool_calls"][0]["output"]["value"] == 132.0

        # The registry contract applied to the MODEL-INITIATED call:
        with session_factory() as db:
            execution = db.scalar(select(ToolExecution).where(
                ToolExecution.tool_name == "math.evaluate"
            ))
            assert execution is not None
            assert execution.status == "succeeded"
            assert execution.principal_user_id == alice["user_id"]
            audit = db.scalar(select(AuditEvent).where(
                AuditEvent.action == "tool.invoke",
                AuditEvent.result == "allowed",
            ))
            assert audit is not None

    def test_allowlist_blocks_non_permitted_tool(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": ["market_news"], "reasoning": "market"}),
            # market_news is NOT allowed to call memory.note:
            'TOOL_CALL: {"tool": "memory.note", "input": {"title": "x", "content": "y"}}',
            "FINAL: I could not store that note (not in my tools).",
            "Market specialist answered.",
        ])
        _, response = run_turn(client, alice, "save this note")
        specialist = response.json()["specialists"][0]
        assert specialist["status"] == "succeeded"
        # The blocked call never executed - and since Mission 05 the
        # ATTEMPT is recorded as visible evidence (blocked_by_allowlist).
        calls = specialist["tool_calls"]
        assert len(calls) == 1
        assert calls[0]["tool"] == "memory.note"
        assert calls[0]["status"] == "blocked_by_allowlist"

    def test_loop_detection_blocks_duplicate_calls(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": ["quant_strategy"], "reasoning": "math"}),
            'TOOL_CALL: {"tool": "math.evaluate", "input": {"expression": "7*6"}}',
            'TOOL_CALL: {"tool": "math.evaluate", "input": {"expression": "7*6"}}',
            "FINAL: 42",
            "42.",
        ])
        _, response = run_turn(client, alice, "7 times 6 twice")
        specialist = response.json()["specialists"][0]
        # Executed exactly once despite the model repeating itself.
        assert len(specialist["tool_calls"]) == 1
        assert specialist["tool_calls"][0]["output"]["value"] == 42.0

    def test_failed_tool_reported_honestly_to_model(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": ["quant_strategy"], "reasoning": "math"}),
            'TOOL_CALL: {"tool": "math.evaluate", "input": {"expression": "1/0"}}',
            "FINAL: the tool refused division by zero",
            "Division by zero is impossible.",
        ])
        _, response = run_turn(client, alice, "divide 1 by 0")
        specialist = response.json()["specialists"][0]
        assert specialist["tool_calls"][0]["status"] == "failed"
        assert specialist["tool_calls"][0]["error"]["code"] == "validation_failed"


class TestGuardrails:
    def test_budget_exhaustion_is_honest_partial_failure(self, client, alice):
        script = [json.dumps({"roles": ["quant_strategy"], "reasoning": "math"})]
        # Never FINAL: repeated (varying) calls until the budget is hit.
        budget = client.app.state.settings.ai_max_tool_calls_per_turn
        for i in range(budget + 2):
            script.append(
                f'TOOL_CALL: {{"tool": "math.evaluate", "input": {{"expression": "{i}+1"}}}}'
            )
        script.append("Aggregated despite the partial failure.")
        install_runtime(client.app, script)

        _, response = run_turn(client, alice, "loop forever")
        assert response.status_code == 201
        payload = response.json()
        specialist = payload["specialists"][0]
        assert specialist["status"] == "failed"
        assert specialist["error_code"] == "tool_budget_exhausted"
        assert payload["partial_failures"], "partial failure must be exposed"
        assert "tool_budget_exhausted" in payload["partial_failures"][0]

    def test_malformed_plan_retried_then_fails_honestly(self, client, alice):
        install_runtime(client.app, [
            "I will just answer directly, no JSON here",  # malformed plan 1
            '{"roles": ["bogus_role"], "reasoning": "???"}',  # roles validated
            "unreachable aggregate",
        ])
        _, response = run_turn(client, alice, "hello")
        assert response.status_code == 422
        assert "invalid plan" in response.json()["error"]["message"]

    def test_unknown_planner_roles_reported(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": ["nonexistent"], "reasoning": "x"}),
            "still not a plan",
        ])
        _, response = run_turn(client, alice, "hello")
        # Unknown roles fail plan validation on both attempts:
        assert response.status_code == 422
        assert "invalid plan" in response.json()["error"]["message"]

    def test_risk_guardian_disagreement_surfaced(self, client, alice):
        install_runtime(client.app, [
            json.dumps({"roles": ["risk_guardian"], "reasoning": "trade"}),
            "FINAL: the proposed trade VIOLATES the max position limit",
            "The risk guardian rejected the proposal.",
        ])
        _, response = run_turn(client, alice, "should I go all in?")
        payload = response.json()
        assert payload["disagreement"], (
            "guardian challenge must be surfaced, never averaged away"
        )


class TestPermissionsAndIsolation:
    def test_agent_turn_requires_conversation_permission(self, client, admin, alice):
        created = client.post(
            "/api/v1/auth/api-keys", headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "no-ai",
                  "scopes": ["memory:read"]},
        ).json()
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice),
            json={"title": "mine"},
        ).json()["id"]
        response = client.post(
            f"/api/v1/ai/conversations/{conversation_id}/agent-turn",
            headers={"Authorization": f"Bearer {created['token']}"},
            json={"message": "hi"},
        )
        assert response.status_code == 403

    def test_other_users_conversation_is_404(self, client, alice, bob):
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice),
            json={"title": "private"},
        ).json()["id"]
        response = client.post(
            f"/api/v1/ai/conversations/{conversation_id}/agent-turn",
            headers=auth(bob), json={"message": "hi"},
        )
        assert response.status_code == 404

    def test_provenance_history_is_user_scoped(self, client, alice, bob):
        install_runtime(client.app, [
            json.dumps({"roles": [], "reasoning": "conversational"}),
            "hello",
            json.dumps({"roles": [], "reasoning": "conversational"}),
            "hello to bob",
        ])
        run_turn(client, alice, "hi")
        run_turn(client, bob, "hi")

        alice_turns = client.get("/api/v1/ai/turns", headers=auth(alice)).json()
        bob_turns = client.get("/api/v1/ai/turns", headers=auth(bob)).json()
        # Each user turn = plan + aggregate = 2 provenance rows, and each
        # user sees ONLY their own.
        assert len(alice_turns["items"]) == 2
        assert len(bob_turns["items"]) == 2
        assert alice_turns["items"][0]["provider"] == "stub"
        assert alice_turns["items"][0]["model_id"] == "stub-free-model"


class TestSpecialistRoleCharters:
    def test_every_role_has_charter_and_allowlist(self):
        for role_id, role in SPECIALIST_ROLES.items():
            assert role.role_id == role_id
            assert len(role.charter) > 50, f"{role_id} charter too thin"
            assert role.tool_allowlist, f"{role_id} has no tools"

    def test_risk_guardian_cannot_place_orders(self):
        guardian = SPECIALIST_ROLES["risk_guardian"]
        forbidden = {
            "demo.order.submit", "demo.order.cancel", "risk.emergency_stop",
            "risk.limits.set",
        }
        assert forbidden.isdisjoint(guardian.tool_allowlist), (
            "the guardian challenges; it must not trade"
        )
