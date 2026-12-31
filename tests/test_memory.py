"""Memory engine: conversations, messages, memories - CRUD, search, export."""

from __future__ import annotations

from .conftest import auth


class TestConversations:
    def test_create_and_list(self, client, alice):
        created = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "Trading plan"}
        )
        assert created.status_code == 201
        assert created.json()["id"].startswith("cnv_")

        listing = client.get("/api/v1/conversations", headers=auth(alice)).json()
        assert [c["title"] for c in listing["items"]] == ["Trading plan"]

    def test_add_and_list_messages_in_order(self, client, alice):
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "chat"}
        ).json()["id"]

        for role, content in [("user", "first"), ("assistant", "second")]:
            response = client.post(
                f"/api/v1/conversations/{conversation_id}/messages",
                headers=auth(alice),
                json={"role": role, "content": content},
            )
            assert response.status_code == 201

        messages = client.get(
            f"/api/v1/conversations/{conversation_id}/messages", headers=auth(alice)
        ).json()["items"]
        assert [m["content"] for m in messages] == ["first", "second"]
        assert [m["role"] for m in messages] == ["user", "assistant"]

    def test_invalid_message_role_rejected(self, client, alice):
        conversation_id = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "chat"}
        ).json()["id"]
        response = client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            headers=auth(alice),
            json={"role": "intruder", "content": "x"},
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "validation_failed"


class TestMemories:
    def _save(self, client, alice, **overrides):
        body = {
            "title": "Default",
            "content": "content",
            "kind": "note",
            "tags": ["general"],
            "importance": 1,
        }
        body.update(overrides)
        return client.post("/api/v1/memories", headers=auth(alice), json=body)

    def test_save_and_get(self, client, alice):
        saved = self._save(client, alice, title="Gold observation",
                           content="Gold held 2000 support", kind="investigation")
        assert saved.status_code == 201
        memory_id = saved.json()["id"]

        fetched = client.get(f"/api/v1/memories/{memory_id}", headers=auth(alice))
        assert fetched.status_code == 200
        assert fetched.json()["title"] == "Gold observation"
        assert fetched.json()["kind"] == "investigation"

    def test_search_by_text_kind_and_tag(self, client, alice):
        self._save(client, alice, title="EURUSD breakout",
                   content="broke resistance", tags=["fx"], importance=5)
        self._save(client, alice, title="Journal entry",
                   content="EURUSD observation in journal", kind="journal", tags=["log"])

        by_query = client.get("/api/v1/memories?q=EURUSD", headers=auth(alice)).json()
        assert len(by_query["items"]) == 2

        by_kind = client.get("/api/v1/memories?kind=journal", headers=auth(alice)).json()
        assert len(by_kind["items"]) == 1
        assert by_kind["items"][0]["kind"] == "journal"

        by_tag = client.get("/api/v1/memories?tag=fx", headers=auth(alice)).json()
        assert len(by_tag["items"]) == 1

    def test_correction_via_patch(self, client, alice):
        memory_id = self._save(client, alice, title="Wrong",
                               content="this was wrong").json()["id"]
        patched = client.patch(
            f"/api/v1/memories/{memory_id}", headers=auth(alice),
            json={"content": "corrected content", "importance": 7},
        )
        assert patched.status_code == 200
        assert patched.json()["content"] == "corrected content"
        assert patched.json()["importance"] == 7
        assert patched.json()["title"] == "Wrong"  # untouched fields preserved

    def test_delete(self, client, alice):
        memory_id = self._save(client, alice).json()["id"]
        deleted = client.delete(f"/api/v1/memories/{memory_id}", headers=auth(alice))
        assert deleted.status_code == 204
        gone = client.get(f"/api/v1/memories/{memory_id}", headers=auth(alice))
        assert gone.status_code == 404

    def test_export_contains_everything(self, client, alice):
        self._save(client, alice, title="one", content="first")
        self._save(client, alice, title="two", content="second")
        exported = client.get("/api/v1/memories/export", headers=auth(alice)).json()
        assert exported["count"] == 2
        assert {m["title"] for m in exported["memories"]} == {"one", "two"}

    def test_invalid_kind_rejected(self, client, alice):
        response = self._save(client, alice, kind="bogus")
        assert response.status_code == 422
