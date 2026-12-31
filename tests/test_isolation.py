"""Cross-user isolation: one user must NEVER see another user's data."""

from __future__ import annotations

from .conftest import auth


class TestCrossUserIsolation:
    def test_conversation_of_other_user_is_404(self, client, alice, bob):
        created = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "alice private"}
        )
        conversation_id = created.json()["id"]

        # Bob sees nothing - not even evidence that it exists.
        response = client.get(f"/api/v1/conversations/{conversation_id}", headers=auth(bob))
        assert response.status_code == 404

    def test_messages_of_other_user_not_listable(self, client, alice, bob):
        created = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "private"}
        ).json()
        client.post(
            f"/api/v1/conversations/{created['id']}/messages",
            headers=auth(alice),
            json={"role": "user", "content": "secret alpha strategy"},
        )

        listing = client.get(
            f"/api/v1/conversations/{created['id']}/messages", headers=auth(bob)
        )
        assert listing.status_code == 404

    def test_bob_cannot_write_into_alice_conversation(self, client, alice, bob):
        created = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "private"}
        ).json()
        response = client.post(
            f"/api/v1/conversations/{created['id']}/messages",
            headers=auth(bob),
            json={"role": "user", "content": "injected"},
        )
        assert response.status_code == 404

    def test_memory_search_only_returns_own_rows(self, client, alice, bob):
        client.post(
            "/api/v1/memories", headers=auth(alice),
            json={"title": "alpha", "content": "alice secret research"},
        )
        client.post(
            "/api/v1/memories", headers=auth(bob),
            json={"title": "alpha", "content": "bob public note"},
        )
        results = client.get("/api/v1/memories?q=alpha", headers=auth(alice)).json()
        contents = [m["content"] for m in results["items"]]
        assert contents == ["alice secret research"]

    def test_memory_update_delete_isolated(self, client, alice, bob):
        memory_id = client.post(
            "/api/v1/memories", headers=auth(alice),
            json={"title": "keep", "content": "private"},
        ).json()["id"]

        assert client.patch(
            f"/api/v1/memories/{memory_id}", headers=auth(bob),
            json={"content": "tampered"},
        ).status_code == 404
        assert client.delete(
            f"/api/v1/memories/{memory_id}", headers=auth(bob)
        ).status_code == 404

        original = client.get(f"/api/v1/memories/{memory_id}", headers=auth(alice))
        assert original.json()["content"] == "private"

    def test_mission_records_isolated(self, client, alice, bob):
        mission_id = client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1+1"]}},
        ).json()["mission_id"]

        assert client.get(f"/api/v1/missions/{mission_id}", headers=auth(bob)).status_code == 404
        listing = client.get("/api/v1/missions", headers=auth(bob)).json()
        assert listing["items"] == []

    def test_notifications_isolated(self, client, alice, bob):
        client.post(
            "/api/v1/missions", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1+1"]}},
        )
        bob_notifications = client.get("/api/v1/notifications", headers=auth(bob)).json()
        assert bob_notifications["items"] == []
        alice_notifications = client.get("/api/v1/notifications", headers=auth(alice)).json()
        assert len(alice_notifications["items"]) >= 1
