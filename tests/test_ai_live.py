"""Live AI verification (opt-in only, NEVER in the default gate).

Run with MONEYPULATOR_LIVE_TESTS=1. Hits the REAL free inference path
(the z-ai CLI, observed live when building the roster) and proves the
Mission 04 acceptance criteria end-to-end:

- real model inference performs a conversation turn,
- a model-generated tool call executes through the agent system with
  full registry enforcement,
- a vision-capable free model reads a real uploaded chart image and the
  agent uses the returned content.

Without the env flag every test here skips - CI stays deterministic.
"""

from __future__ import annotations

import io
import os

import pytest
from sqlalchemy import select

from moneypulator.ai.contracts import ModelCapability
from moneypulator.db.models import AITurn, ToolExecution

from .conftest import auth

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("MONEYPULATOR_LIVE_TESTS") != "1",
        reason="live tests opt-in via MONEYPULATOR_LIVE_TESTS=1",
    ),
]


def _chart_png() -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (500, 140), "white")
    draw = ImageDraw.Draw(image)
    draw.text((30, 20), "EURUSD 1.0842", fill="black")
    draw.text((30, 100), "H1 timeframe", fill="black")
    draw.line((30, 70, 470, 60), fill="blue", width=3)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


class TestLiveRosterVerificationSweep:
    """Mission 06 §provider governance: verify EVERY advertised model
    with a real provider call, recording provider, model ID, observed
    timestamp, latency, real usage and free-tier evidence - for the
    roster AND the persisted provenance row."""

    def test_every_advertised_model_gets_a_real_verified_call(
        self, client, alice, session_factory
    ):
        import datetime

        from moneypulator.ai.contracts import ModelCapability

        roster = client.app.state.ai_router.list_models()
        assert roster, "roster must not be empty"

        from moneypulator.ai.roster import Roster
        from moneypulator.ai.router import AIRouter
        from moneypulator.ai.service import AIService

        # A sweep must pin EACH advertised model: the shared router
        # would deterministically pick its preferred candidate, so a
        # one-model router per entry forces the real call to that model.
        router = client.app.state.ai_router
        providers = router.providers
        evidence: dict[str, dict] = {}
        for model in roster:
            descriptor = router.get_descriptor(model["model_id"])
            pinned_router = AIRouter(
                Roster(models=[descriptor]), providers
            )
            service = AIService(pinned_router, client.app.state.bus)
            capabilities = frozenset(model["capabilities"])
            if "vision" in capabilities:
                messages = [
                    {"role": "user", "content":
                     "Describe: a solid blue square image."}
                ]
                request_caps = frozenset({ModelCapability.VISION})
            else:
                messages = [
                    {"role": "system", "content": "Answer in one word."},
                    {"role": "user", "content": "2+2=?"},
                ]
                request_caps = frozenset({ModelCapability.REASONING})
            result, record = service.run_turn(
                client.app.state.session_factory(),  # type: ignore[arg-type]
                user_id=alice["user_id"],
                agent_id="roster-verification-sweep",
                messages=messages,
                capabilities=request_caps,
            )
            assert record.status == "succeeded", (
                f"verification call failed for {model['model_id']}"
            )
            evidence[result.model_id] = {
                "provider": result.provider,
                "observed_capabilities": sorted(capabilities),
                "observed_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "latency_ms": result.latency_ms,
                "usage": result.usage.model_dump(exclude={"raw"}),
                "request_id": result.provider_request_id,
                "free_tier_evidence": model["source"],
                "verified_at": model["verified_at"],
            }
        # Every advertised model was reached and recorded.
        advertised = {m["model_id"] for m in roster}
        assert set(evidence) == advertised
        for model_id, entry in evidence.items():
            assert entry["provider"]
            assert entry["latency_ms"] >= 0
            assert entry["request_id"], f"{model_id}: provider request id missing"
            assert entry["usage"]["prompt_tokens"], (
                f"{model_id}: real usage tokens required (never estimated)"
            )
            assert entry["free_tier_evidence"], (
                f"{model_id}: free-tier evidence required"
            )
        print("roster verification evidence:", evidence)


class TestLiveRouterAndService:
    def test_real_completion_with_provenance(self, client, alice, session_factory):
        response = client.post(
            "/api/v1/tools/math.evaluate/invoke", headers=auth(alice),
            json={"input": {"expression": "6*7"}},
        )
        assert response.status_code == 200  # platform healthy

        service = client.app.state.ai_service

        result, record = service.run_turn(
            client.app.state.session_factory(),  # type: ignore[arg-type]
            user_id=alice["user_id"],
            agent_id="live-smoke",
            messages=[
                {"role": "system", "content": "Answer in one short sentence."},
                {"role": "user", "content": "Name the capital of France."},
            ],
            capabilities=frozenset({ModelCapability.REASONING}),
        )
        assert "paris" in result.text.lower()
        assert result.provider == "zai"
        # REAL usage metadata from the provider (never estimated):
        assert result.usage.prompt_tokens is not None
        assert result.usage.prompt_tokens > 0
        assert result.latency_ms >= 0
        assert record.routing is not None

    def test_roster_reports_operational_provider(self, client, alice):
        models = client.get("/api/v1/ai/models", headers=auth(alice)).json()
        assert len(models) >= 2
        free = [m for m in models if m["free_tier"]]
        assert len(free) == len(models), "no paid models may appear"
        assert any(m["provider_status"] == "operational" for m in models)


class TestLiveAgentTurn:
    def test_real_conversation_with_tool_call(self, client, alice, session_factory):
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice),
            json={"title": "live agent chat"},
        ).json()["id"]

        response = client.post(
            f"/api/v1/ai/conversations/{conversation_id}/agent-turn",
            headers=auth(alice),
            json={"message": (
                "Compute 138 * 7 with your math tool and give the exact result."
            )},
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        assert payload["response"], "aggregator produced an empty answer"

        # A real model-generated tool call went through the registry:
        with session_factory() as db:
            execution = db.scalar(select(ToolExecution).where(
                ToolExecution.tool_name == "math.evaluate"
            ))
            assert execution is not None
            assert execution.status == "succeeded"
            assert "138" in str(execution.input["expression"])
            assert execution.output["value"] == 966.0

            turns = list(db.scalars(select(AITurn).where(
                AITurn.conversation_id == conversation_id
            )))
            assert turns, "provenance rows missing"
            assert all(t.provider == "zai" for t in turns)
            assert all(t.model_id for t in turns)
            assert any(t.routing for t in turns)

        # The final response is stored as the assistant message.
        messages = client.get(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=auth(alice),
        ).json()["items"]
        assert messages[-1]["role"] == "assistant"
        assert messages[-1]["content"] == payload["response"]

    def test_real_vision_model_reads_uploaded_chart(
        self, client, alice, session_factory
    ):
        upload = client.post(
            "/api/v1/files", headers=auth(alice),
            files={"file": ("chart.png", _chart_png())},
        )
        assert upload.status_code == 201
        file_id = upload.json()["file_id"]

        response = client.post(
            "/api/v1/tools/file.image.analyze/invoke", headers=auth(alice),
            json={"input": {"file_id": file_id, "vision": True}},
        )
        assert response.status_code == 200, response.text
        output = response.json()["output"]
        # Deterministic OCR ground truth:
        assert "EURUSD" in output["ocr_text"]
        # Real vision-model observations with provenance:
        assert output["visual_analysis"], "vision analysis missing"
        assert output["vision_model"], "vision model id missing"
        analysis = output["visual_analysis"].lower()
        assert "eurusd" in analysis or "1.0842" in analysis, (
            "the vision model must use the actual image content"
        )

        # End-to-end acceptance: an AGENT TURN that references the file
        # and uses the returned content (not just the tool call).
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice),
            json={"title": "chart review"},
        ).json()["id"]
        agent_response = client.post(
            f"/api/v1/ai/conversations/{conversation_id}/agent-turn",
            headers=auth(alice),
            json={"message": (
                f"Analyze uploaded file {file_id}. What instrument and "
                "price are shown? Use your file tools."
            )},
        )
        assert agent_response.status_code == 201, agent_response.text
        payload = agent_response.json()
        answer = payload["response"].lower()
        assert "eurusd" in answer, "agent answer must use the file content"
        assert "1.0842" in answer, "agent answer must quote the real price"
        roles = payload["roles_used"]
        assert roles and set(roles) & {"chart_visual", "document_research"}, (
            f"planner must route to a file-capable specialist, got: {roles}"
        )
