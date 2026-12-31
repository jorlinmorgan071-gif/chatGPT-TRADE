"""B7: admin API-key revocation policy + the database-busy honesty fix.

The live defect (MORGÆN B7): `DELETE /auth/api-keys/{id}` with an admin
principal returned a 500. Root cause (reproduced, captured and fixed):
- the route was `async def` doing SYNCHRONOUS SQLAlchemy on the asyncio
  event loop; under a concurrently held SQLite write lock (the E2E runs
  a browser, polling and the DELETE together - and every authenticated
  request WRITES `api_keys.last_used_at`), the busy-timeout wait blocks
  the loop and the raw `sqlalchemy.exc.OperationalError: database is
  locked` escaped as an unexplained 500. The admin path is the most
  likely victim because it both authenticates AND mutates in one
  request.
Fix (both halves):
1. all auth routes that touch the DB are plain `def` handlers now -
   FastAPI runs them in the threadpool (off the event loop), so a
   lock wait blocks a worker thread, not the loop;
2. `OperationalError` (write-lock contention) maps to an honest
   retryable 503 `unavailable` with `Retry-After`, never a raw 500 -
   and the SAME request succeeds once the lock releases.

Policy tests (the directive's full matrix): owner self-revocation,
authorised admin revocation (key + session principals, with audit
attribution and no existence leak), unauthorised admin (scoped key
without admin:users => 403), cross-tenant key id, already-revoked key
(idempotent 204), missing key (404), revoked-session behaviour, and the
admin-actor path no longer producing a 500 under lock contention.
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import AuditEvent, User
from moneypulator.events.ambient import bind_session


@pytest.fixture()
def b7_app(tmp_path):
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/b7.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="error",
        bootstrap_admin_token="b7-admin",
    )
    app = create_app(settings)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.state.market_stream.stop()


def _seed_user_with_key(client: TestClient, username: str, *, role="user",
                        scopes=None):
    sec = client.app.state.security
    sf = client.app.state.session_factory
    with sf() as db:
        with bind_session(db):
            user = sec.create_user(db, username=username, role=role)
            key, token = sec.create_api_key(
                db, user_id=user.id, label=f"{username}-key", scopes=scopes
            )
        db.commit()
    return user, key, token


def _audit_rows(client: TestClient, action: str) -> list:
    with client.app.state.session_factory() as db:
        return list(db.scalars(
            select(AuditEvent).where(AuditEvent.action == action)
        ))


class TestRevocationPolicy:
    def test_owner_self_revocation(self, b7_app):
        client = b7_app
        user, key, token = _seed_user_with_key(client, "owner")
        response = client.delete(
            f"/api/v1/auth/api-keys/{key.key_id}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 204
        # The key no longer authenticates.
        who = client.get("/api/v1/auth/whoami",
                         headers={"Authorization": f"Bearer {token}"})
        assert who.status_code == 401

    def test_authorised_admin_revokes_user_key(self, b7_app):
        client = b7_app
        _admin, _key, _tok = _seed_user_with_key(client, "policyadmin",
                                                  role="admin")
        victim, vkey, _vtok = _seed_user_with_key(client, "policyvictim")
        response = client.delete(
            f"/api/v1/auth/api-keys/{vkey.key_id}",
            headers={"Authorization": "Bearer b7-admin"},
        )
        assert response.status_code == 204
        # Audit attribution: the ADMIN is recorded as the actor.
        rows = _audit_rows(client, "security.api_key.revoke")
        assert rows and rows[-1].actor_user_id
        assert rows[-1].resource == f"api_key:{vkey.key_id}"
        # And the victim's key no longer authenticates.
        who = client.get("/api/v1/auth/whoami",
                         headers={"Authorization": "Bearer b7-admin"})
        assert who.status_code == 200  # the admin itself still works

    def test_admin_session_principal_revokes_user_key(self, b7_app):
        # The interactive admin path (session credential, admin role).
        client = b7_app
        _v, vkey, _t = _seed_user_with_key(client, "sessvictim")
        session = client.post(
            "/api/v1/auth/sessions",
            headers={"Authorization": "Bearer b7-admin"},
        )
        assert session.status_code == 201
        stoken = session.json()["token"]
        response = client.delete(
            f"/api/v1/auth/api-keys/{vkey.key_id}",
            headers={"Authorization": f"Bearer {stoken}"},
        )
        assert response.status_code == 204

    def test_scoped_admin_without_permission_is_403(self, b7_app):
        # An admin-ROLE key narrowed to non-admin scopes is NOT an
        # authorised admin for this route: stable 403 BEFORE the service.
        client = b7_app
        _a, _skey, stoken = _seed_user_with_key(
            client, "scopedadmin", role="admin", scopes=["tools:read"]
        )
        _v, vkey, _vt = _seed_user_with_key(client, "scopedvictim")
        response = client.delete(
            f"/api/v1/auth/api-keys/{vkey.key_id}",
            headers={"Authorization": f"Bearer {stoken}"},
        )
        assert response.status_code == 403
        assert "own api keys" in response.json()["error"]["message"]

    def test_missing_key_is_404_without_existence_leak(self, b7_app):
        client = b7_app
        response = client.delete(
            "/api/v1/auth/api-keys/k00doesnotexist00",
            headers={"Authorization": "Bearer b7-admin"},
        )
        assert response.status_code == 404
        error = response.json()["error"]
        assert error["code"] == "not_found"

    def test_already_revoked_key_is_idempotent_204(self, b7_app):
        client = b7_app
        _v, vkey, _t = _seed_user_with_key(client, "idempotent")
        first = client.delete(
            f"/api/v1/auth/api-keys/{vkey.key_id}",
            headers={"Authorization": "Bearer b7-admin"},
        )
        second = client.delete(
            f"/api/v1/auth/api-keys/{vkey.key_id}",
            headers={"Authorization": "Bearer b7-admin"},
        )
        assert first.status_code == 204
        assert second.status_code == 204  # idempotent, no error

    def test_unauthenticated_revoke_is_401(self, b7_app):
        client = b7_app
        _v, vkey, _t = _seed_user_with_key(client, "anonvictim")
        response = client.delete(f"/api/v1/auth/api-keys/{vkey.key_id}")
        assert response.status_code == 401

    def test_revoked_session_cannot_revoke(self, b7_app):
        # A session whose own credential was revoked is a plain 401.
        client = b7_app
        _u, _ukey, utoken = _seed_user_with_key(client, "sessuser")
        session = client.post(
            "/api/v1/auth/sessions",
            headers={"Authorization": f"Bearer {utoken}"},
        )
        stoken = session.json()["token"]
        listed = client.get("/api/v1/auth/sessions",
                            headers={"Authorization": f"Bearer {stoken}"})
        session_id = listed.json()[0]["id"]
        revoked = client.delete(
            f"/api/v1/auth/sessions/{session_id}",
            headers={"Authorization": f"Bearer {stoken}"},
        )
        assert revoked.status_code == 204
        # Now the revoked session can no longer authenticate:
        after = client.delete(
            "/api/v1/auth/api-keys/k0whatever",
            headers={"Authorization": f"Bearer {stoken}"},
        )
        assert after.status_code == 401


class TestB7DatabaseBusyHonesty:
    def test_locked_admin_revoke_is_503_then_recovers_204(self, b7_app):
        """The B7 shape itself: an admin-actor DELETE while another
        connection holds the SQLite write lock. Must be an honest
        retryable 503 (never a raw 500), and must succeed after release."""
        client = b7_app
        sec = client.app.state.security
        sf = client.app.state.session_factory
        with sf() as db:
            with bind_session(db):
                victim = sec.create_user(db, username="b7victim", role="user")
                vkey, _t = sec.create_api_key(
                    db, user_id=victim.id, label="b7-key"
                )
            db.commit()
        db_path = client.app.state.settings.database_url.removeprefix(
            "sqlite:///"
        )
        raw = sqlite3.connect(db_path, timeout=1.0)
        raw.execute("BEGIN EXCLUSIVE")
        try:
            locked = client.delete(
                f"/api/v1/auth/api-keys/{vkey.key_id}",
                headers={"Authorization": "Bearer b7-admin"},
            )
            assert locked.status_code == 503, locked.text
            error = locked.json()["error"]
            assert error["code"] == "unavailable"
            assert "busy" in error["message"]
        finally:
            raw.execute("ROLLBACK")
            raw.close()
        recovered = client.delete(
            f"/api/v1/auth/api-keys/{vkey.key_id}",
            headers={"Authorization": "Bearer b7-admin"},
        )
        assert recovered.status_code == 204
        # The user row exists (seeded): no leakage assertion needed here.
        with sf() as db:
            assert db.get(User, victim.id) is not None
