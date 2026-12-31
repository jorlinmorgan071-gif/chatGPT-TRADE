"""Agent registry: discovery, registration, lifecycle, health."""

from __future__ import annotations

from .conftest import auth


class TestAgentRegistry:
    def test_builtins_registered_and_operational(self, client, alice):
        response = client.get("/api/v1/agents", headers=auth(alice))
        assert response.status_code == 200
        agents = {a["agent_id"]: a for a in response.json()}
        assert "analyst" in agents and "archivist" in agents
        for agent in agents.values():
            if agent["is_builtin"]:
                assert agent["status"] == "operational"

    def test_capabilities_advertised(self, client, alice):
        agents = {a["agent_id"]: a for a in
                  client.get("/api/v1/agents", headers=auth(alice)).json()}
        assert "math" in agents["analyst"]["capabilities"]
        assert "memory" in agents["archivist"]["capabilities"]

    def test_get_unknown_agent_404(self, client, alice):
        response = client.get("/api/v1/agents/does-not-exist", headers=auth(alice))
        assert response.status_code == 404

    def test_descriptor_only_agent_is_never_operational(self, client, admin, alice):
        """Registering a definition without an execution client must be honest."""
        response = client.post(
            "/api/v1/agents",
            headers=auth(admin),
            json={
                "agent_id": "zhimski-quant",
                "name": "Zhimski (descriptor)",
                "description": "Future quantitative agent - client not attached yet",
                "capabilities": ["strategy", "backtesting"],
                "version": "0.1.0",
            },
        )
        assert response.status_code == 201
        assert response.json()["status"] == "unavailable"

    def test_user_cannot_register_agents(self, client, alice):
        response = client.post(
            "/api/v1/agents",
            headers=auth(alice),
            json={"agent_id": "sneaky", "name": "Sneaky"},
        )
        assert response.status_code == 403

    def test_heartbeat_updates_liveness(self, client, admin, alice):
        agents = client.get("/api/v1/agents", headers=auth(alice)).json()
        analyst_id = next(a["agent_id"] for a in agents if a["agent_id"] == "analyst")
        response = client.post(f"/api/v1/agents/{analyst_id}/heartbeat", headers=auth(alice))
        assert response.status_code == 204
        fresh = client.get(f"/api/v1/agents/{analyst_id}", headers=auth(alice)).json()
        assert fresh["last_heartbeat_at"] is not None

    def test_deregister_lifecycle(self, client, admin, alice):
        client.post(
            "/api/v1/agents", headers=auth(admin),
            json={"agent_id": "temp-agent", "name": "Temporary",
                  "capabilities": ["math"]},
        )
        response = client.delete("/api/v1/agents/temp-agent", headers=auth(admin))
        assert response.status_code == 204
        assert client.get("/api/v1/agents/temp-agent", headers=auth(alice)).status_code == 404

    def test_execution_counts_track_missions(self, client, alice):
        client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["2+2"]}},
        )
        agents = {a["agent_id"]: a for a in
                  client.get("/api/v1/agents", headers=auth(alice)).json()}
        assert agents["analyst"]["execution_count"] >= 1
        assert agents["analyst"]["failure_count"] == 0
