"""Authentication, credentials, sessions, permissions and audit records."""

from __future__ import annotations

from sqlalchemy import select

from moneypulator.db.models import ApiKey, AuditEvent
from moneypulator.db.models import Session as SessionModel

from .conftest import auth


class TestAuthentication:
    def test_missing_token_is_401(self, client):
        response = client.get("/api/v1/auth/whoami")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthenticated"

    def test_garbage_token_is_401(self, client):
        response = client.get(
            "/api/v1/auth/whoami", headers={"Authorization": "Bearer nonsense"}
        )
        assert response.status_code == 401

    def test_whoami_returns_principal(self, client, alice):
        response = client.get("/api/v1/auth/whoami", headers=auth(alice))
        assert response.status_code == 200
        payload = response.json()
        assert payload["username"] == "alice"
        assert payload["role"] == "user"
        assert "memory:read" in payload["permissions"]
        assert "admin:users" not in payload["permissions"]

    def test_auth_failure_audited(self, session_factory, client):
        client.get("/api/v1/auth/whoami", headers={"Authorization": "Bearer wrong"})
        with session_factory() as db:
            failures = list(
                db.scalars(
                    select(AuditEvent).where(
                        AuditEvent.action == "auth.authenticate",
                        AuditEvent.result == "failure",
                    )
                )
            )
        assert len(failures) >= 1

    def test_admin_endpoints_forbidden_for_users(self, client, alice):
        response = client.get("/api/v1/users", headers=auth(alice))
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "forbidden"

    def test_admin_can_create_and_list_users(self, client, admin):
        response = client.post(
            "/api/v1/users", headers=auth(admin),
            json={"username": "fresh_user", "role": "user"},
        )
        assert response.status_code == 201
        assert response.json()["username"] == "fresh_user"

        listing = client.get("/api/v1/users", headers=auth(admin))
        assert listing.status_code == 200
        assert "fresh_user" in [u["username"] for u in listing.json()]


class TestApiKeys:
    def test_admin_creates_key_for_user_shown_once(self, client, admin, alice):
        response = client.post(
            "/api/v1/auth/api-keys",
            headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "second-key"},
        )
        assert response.status_code == 201
        token = response.json()["token"]
        assert token.startswith("mpk_") and "." in token

        who = client.get("/api/v1/auth/whoami", headers={"Authorization": f"Bearer {token}"})
        assert who.status_code == 200
        assert who.json()["username"] == "alice"

    def test_only_hash_stored_never_secret(self, session_factory, client, admin, alice):
        client.post(
            "/api/v1/auth/api-keys",
            headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "hash-check"},
        )
        with session_factory() as db:
            keys = list(db.scalars(select(ApiKey).where(ApiKey.label == "hash-check")))
        assert len(keys) == 1
        assert keys[0].secret_hash  # sha256 hex
        assert len(keys[0].secret_hash) == 64

    def test_revoked_key_stops_working(self, client, alice):
        listing = client.get("/api/v1/auth/api-keys", headers=auth(alice))
        key_id = listing.json()[0]["key_id"]

        response = client.delete(f"/api/v1/auth/api-keys/{key_id}", headers=auth(alice))
        assert response.status_code == 204

        who = client.get("/api/v1/auth/whoami", headers=auth(alice))
        assert who.status_code == 401

    def test_user_cannot_revoke_other_users_key(self, client, admin, alice, bob):
        response = client.post(
            "/api/v1/auth/api-keys", headers=auth(admin),
            json={"user_id": bob["user_id"], "label": "bobs-key"},
        )
        assert response.status_code == 201
        bob_key_id = response.json()["key_id"]

        # Alice (a mere user) must not be able to revoke Bob's key.
        denial = client.delete(
            f"/api/v1/auth/api-keys/{bob_key_id}", headers=auth(alice)
        )
        assert denial.status_code == 403

        # Bob's key still works.
        who = client.get("/api/v1/auth/whoami", headers=auth(bob))
        assert who.status_code == 200

    def test_scopes_narrow_user_permissions(self, client, admin, alice):
        """A key restricted to memory:read cannot invoke tools."""
        response = client.post(
            "/api/v1/auth/api-keys",
            headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "narrow",
                  "scopes": ["memory:read"]},
        )
        narrow_token = response.json()["token"]
        headers = {"Authorization": f"Bearer {narrow_token}"}

        assert client.get("/api/v1/memories", headers=headers).status_code == 200
        denied = client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=headers,
            json={"input": {"expression": "1+1"}},
        )
        assert denied.status_code in {403, 422}  # 403 from route-level require


class TestSessions:
    def test_api_key_can_issue_session(self, client, alice):
        response = client.post("/api/v1/auth/sessions", headers=auth(alice))
        assert response.status_code == 201
        session_token = response.json()["token"]
        assert session_token.startswith("mps_")

        who = client.get(
            "/api/v1/auth/whoami",
            headers={"Authorization": f"Bearer {session_token}"},
        )
        assert who.status_code == 200
        assert who.json()["via"] == "session"
        assert who.json()["username"] == "alice"

    def test_session_cannot_issue_session(self, client, alice):
        first = client.post("/api/v1/auth/sessions", headers=auth(alice)).json()
        response = client.post(
            "/api/v1/auth/sessions",
            headers={"Authorization": f"Bearer {first['token']}"},
        )
        assert response.status_code == 403

    def test_revoked_session_stops_working(self, client, alice):
        created = client.post("/api/v1/auth/sessions", headers=auth(alice)).json()
        session_id = created["session_id"]
        token = created["token"]

        response = client.delete(f"/api/v1/auth/sessions/{session_id}", headers=auth(alice))
        assert response.status_code == 204

        who = client.get("/api/v1/auth/whoami", headers={"Authorization": f"Bearer {token}"})
        assert who.status_code == 401

    def test_session_rows_only_store_hashes(self, session_factory, client, alice):
        created = client.post("/api/v1/auth/sessions", headers=auth(alice)).json()
        with session_factory() as db:
            row = db.get(SessionModel, created["session_id"])
            assert row.token_hash != created["token"]
            assert len(row.token_hash) == 64


class TestBootstrapAdmin:
    def test_bootstrap_token_authenticates_as_admin(self, tmp_path):
        from moneypulator.app import create_app

        settings = __import__("moneypulator.config", fromlist=["Settings"]).Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/boot.db",
            secret_key="k",
            bootstrap_admin_token="super-long-bootstrap-secret-token",
        )
        app = create_app(settings)
        from fastapi.testclient import TestClient

        with TestClient(app) as c:
            who = c.get(
                "/api/v1/auth/whoami",
                headers={"Authorization": "Bearer super-long-bootstrap-secret-token"},
            )
            assert who.status_code == 200
            assert who.json()["role"] == "admin"
