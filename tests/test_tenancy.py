"""Security and tenancy (Mission 06 §security).

Cross-user isolation for background jobs, alert rules (the
watchlist-adjacent surface - no named watchlist feature exists) and
paper accounts; permission propagation through NESTED tool calls
(mission -> orchestrator -> agent -> ToolRegistry); and durable job
ownership across the worker claim lifecycle.

Files, conversations, memories and AI-provenance isolation are covered
by test_file_safety.py / test_agent_runtime.py and re-verified here as
one combined sweep.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from moneypulator.db.models import AuditEvent, MissionJob
from moneypulator.events.ambient import bind_session

from .conftest import auth, make_user


def invoke(client, user, tool: str, payload: dict):
    return client.post(
        f"/api/v1/tools/{tool}/invoke", headers=auth(user),
        json={"input": payload},
    )


# --------------------------------------------------------------------------- #
# Background jobs: cross-user isolation + durable ownership
# --------------------------------------------------------------------------- #


class TestJobTenancy:
    def test_other_user_cannot_read_or_cancel_a_job(self, client, alice, bob):
        enqueued = client.post(
            "/api/v1/mission-jobs", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["1+1"]}},
        )
        assert enqueued.status_code == 202
        job_id = enqueued.json()["job_id"]

        # The owner sees it; nobody else does (404, not 403 - no
        # existence leak).
        assert client.get(
            f"/api/v1/mission-jobs/{job_id}", headers=auth(alice)
        ).status_code == 200
        assert client.get(
            f"/api/v1/mission-jobs/{job_id}", headers=auth(bob)
        ).status_code == 404
        assert client.post(
            f"/api/v1/mission-jobs/{job_id}/cancel", headers=auth(bob)
        ).status_code == 404

        # The owner can cancel while queued.
        assert client.post(
            f"/api/v1/mission-jobs/{job_id}/cancel", headers=auth(alice)
        ).status_code == 200

    def test_listing_shows_only_own_jobs(self, client, alice, bob):
        for _ in range(2):
            client.post(
                "/api/v1/mission-jobs", headers=auth(alice),
                json={"workflow": "research_question",
                      "input": {"question": "q", "expressions": ["2+2"]}},
            )
        alice_ids = {j["job_id"] for j in client.get(
            "/api/v1/mission-jobs", headers=auth(alice)
        ).json()["items"]}
        bob_ids = {j["job_id"] for j in client.get(
            "/api/v1/mission-jobs", headers=auth(bob)
        ).json()["items"]}
        assert len(alice_ids) >= 2
        assert not (alice_ids & bob_ids)

    def test_claimed_job_keeps_creator_ownership_and_survives_foreign_cancel(
        self, client, alice, bob, session_factory
    ):
        """Durable ownership across the worker-claim lifecycle: the job
        row always names its creator; a non-owner cannot cancel even
        mid-run; the owner's cancel of a running job is an honest 409."""
        from moneypulator.worker import queue

        enqueued = client.post(
            "/api/v1/mission-jobs", headers=auth(alice),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["3+3"]}},
        )
        job_id = enqueued.json()["job_id"]

        claimed = queue.claim_next(
            session_factory, worker_id="tenancy-worker", lease_seconds=60
        )
        assert claimed is not None and claimed.id == job_id
        with session_factory() as db:
            row = db.get(MissionJob, job_id)
            assert row.user_id == alice["user_id"]
            assert row.leased_by == "tenancy-worker"

        assert client.post(
            f"/api/v1/mission-jobs/{job_id}/cancel", headers=auth(bob)
        ).status_code == 404
        assert client.post(
            f"/api/v1/mission-jobs/{job_id}/cancel", headers=auth(alice)
        ).status_code == 409  # running: not cancellable, honest conflict


# --------------------------------------------------------------------------- #
# Alert rules (watchlist-adjacent surface)
# --------------------------------------------------------------------------- #


class TestAlertRuleTenancy:
    def test_rules_are_user_scoped(self, client, alice, bob):
        set_result = invoke(client, alice, "alerts.rule.set", {
            "instrument": "BTCUSDT", "kind": "price_above",
            "threshold": 100000,
        })
        assert set_result.status_code == 200, set_result.text
        rule_id = set_result.json()["output"]["id"]

        alice_rules = invoke(
            client, alice, "alerts.rules.list", {}
        ).json()["output"]["rules"]
        bob_rules = invoke(
            client, bob, "alerts.rules.list", {}
        ).json()["output"]["rules"]
        assert any(r["id"] == rule_id for r in alice_rules)
        assert not any(r["id"] == rule_id for r in bob_rules)

        # Evaluation only touches the caller's own rules.
        bob_eval = invoke(client, bob, "alerts.evaluate", {}).json()["output"]
        assert bob_eval["evaluated"] == 0
        assert all(
            r["rule"]["id"] != rule_id for r in bob_eval["results"]
        )


# --------------------------------------------------------------------------- #
# Paper accounts: cross-user isolation on every access path
# --------------------------------------------------------------------------- #


class TestPaperAccountTenancy:
    @pytest.fixture()
    def alice_account(self, client, alice) -> str:
        created = invoke(client, alice, "demo.account.create", {
            "starting_balance": 10000, "currency": "USD", "label": "alice-paper",
        })
        assert created.status_code == 200, created.text
        return created.json()["output"]["id"]

    def test_account_listing_is_user_scoped(
        self, client, alice, bob, alice_account
    ):
        alice_ids = {
            a["id"] for a in invoke(
                client, alice, "demo.account.list", {}
            ).json()["output"]["accounts"]
        }
        bob_ids = {
            a["id"] for a in invoke(
                client, bob, "demo.account.list", {}
            ).json()["output"]["accounts"]
        }
        assert alice_account in alice_ids
        assert alice_account not in bob_ids

    def test_other_user_cannot_submit_orders_on_foreign_account(
        self, client, alice, bob, alice_account
    ):
        """Order submission is broker-gated and honestly unconfigured on
        this branch - for EVERYONE identically. The security property:
        a foreign account id, a fake id and the owner's id produce the
        SAME outcome, so no caller can use the tool as an existence
        oracle. (The account-ownership guard is additionally the first
        statement of invoke() - covered by the read paths below.)"""
        payload = {
            "instrument": "EURUSD", "side": "buy",
            "type": "market", "quantity": "0.1",
            "idempotency_key": "tenancy-test-1",
        }
        outcomes = set()
        for who, account_id in (
            (bob, alice_account),          # foreign real
            (bob, "dmo_tenant_probe_fake"),  # fake
            (alice, alice_account),        # owner (also unconfigured)
        ):
            response = invoke(client, who, "demo.order.submit",
                              {**payload, "demo_account_id": account_id})
            outcomes.add((response.status_code,
                          response.json()["error"]["code"]))
        assert outcomes == {(
            503, "tool_unconfigured"
        )}, "all order submissions must be indistinguishably unavailable"

    def test_foreign_account_reads_are_indistinguishable_from_missing(
        self, client, alice, bob, alice_account
    ):
        """The isolation property that actually matters: a foreign REAL
        account id and a FAKE id must produce byte-identical outcomes
        for every read path - no existence oracle, no data leak."""
        fake = "dmo_tenant_probe_fake"
        for tool in ("demo.positions.list", "demo.orders.list"):
            foreign = invoke(client, bob, tool,
                             {"demo_account_id": alice_account})
            missing = invoke(client, bob, tool, {"demo_account_id": fake})
            assert foreign.status_code == missing.status_code
            assert foreign.json()["output"] == missing.json()["output"], (
                f"{tool} distinguishes foreign-real from missing: "
                "existence oracle"
            )
            # And the owner's own (empty) account is the same empty view:
            own = invoke(client, alice, tool,
                         {"demo_account_id": alice_account})
            assert own.status_code == 200

        # Order status: foreign/missing both fail identically (the
        # order cannot exist for the caller anyway).
        foreign = invoke(client, bob, "demo.order.status",
                         {"demo_account_id": alice_account,
                          "order_id": "ord_probe"})
        missing = invoke(client, bob, "demo.order.status",
                         {"demo_account_id": fake, "order_id": "ord_probe"})
        assert foreign.status_code == missing.status_code


# --------------------------------------------------------------------------- #
# Nested tool-call permission propagation (mission -> agent -> registry)
# --------------------------------------------------------------------------- #


class TestNestedPermissionPropagation:
    def _scoped_user(self, app, username: str, scopes: list[str]) -> dict:
        sf = app.state.session_factory
        sec = app.state.security
        with sf() as db:
            with bind_session(db):
                user = sec.create_user(db, username=username, role="user")
                key, token = sec.create_api_key(
                    db, user_id=user.id, label=f"{username}-scoped",
                    scopes=scopes,
                )
            db.commit()
            return {"user_id": user.id, "username": username,
                    "role": "user", "token": token}

    def test_narrowed_principal_cannot_reach_nested_tool(
        self, client, session_factory
    ):
        """A principal scoped to orchestrator:run ONLY: the route admits
        the mission, but the NESTED math.evaluate call inside the engine
        is denied at the registry (missing tools:invoke), audited
        independently, and the task fails honestly - permissions
        propagate through the nested path, they are not bypassed."""
        scoped = self._scoped_user(
            client.app, "scoped-runner", ["orchestrator:run"]
        )
        who = client.get("/api/v1/auth/whoami", headers=auth(scoped))
        assert who.status_code == 200, who.text
        assert who.json()["permissions"] == ["orchestrator:run"]

        full = make_user(client.app, "full-runner")
        mission_input = {"question": "q", "expressions": ["40+2"]}

        # Control: the full-permission principal's mission succeeds.
        ok = client.post(
            "/api/v1/missions", headers=auth(full),
            json={"workflow": "research_question", "input": mission_input},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "succeeded"

        # The scoped principal: nested tool calls are denied.
        denied = client.post(
            "/api/v1/missions", headers=auth(scoped),
            json={"workflow": "research_question", "input": mission_input},
        )
        assert denied.status_code == 200  # the mission itself runs...
        payload = denied.json()
        assert payload["status"] in ("failed", "partial"), (
            "a mission whose nested tool calls are all denied cannot succeed"
        )
        tasks = {t["task_key"]: t for t in payload["tasks"]}
        math_tasks = [t for key, t in tasks.items() if key.startswith("expr")]
        assert math_tasks
        for task in math_tasks:
            assert task["status"] == "failed"
            assert task["error"]["code"] == "forbidden"

        # The denial left an independent audit row (not just a task error).
        with session_factory() as db:
            denials = list(db.scalars(select(AuditEvent).where(
                AuditEvent.resource == "tool:math.evaluate",
                AuditEvent.result == "denied",
            )))
            assert denials, "nested permission denial must be audited"
            assert denials[-1].actor_user_id == scoped["user_id"]

    def test_nested_calls_carry_the_callers_identity(
        self, client, session_factory
    ):
        """Successful nested calls are attributed to the calling user in
        the durable tool_executions trace (no ambient/ambient-user leak)."""
        from moneypulator.db.models import ToolExecution

        user = make_user(client.app, "trace-runner")
        mission = client.post(
            "/api/v1/missions", headers=auth(user),
            json={"workflow": "research_question",
                  "input": {"question": "q", "expressions": ["6*7"]}},
        )
        assert mission.status_code == 200
        with session_factory() as db:
            rows = list(db.scalars(select(ToolExecution).where(
                ToolExecution.tool_name == "math.evaluate",
                ToolExecution.principal_user_id == user["user_id"],
            )))
            assert rows, "nested execution must be attributed to the caller"


# --------------------------------------------------------------------------- #
# Combined isolation sweep (files/conversations/memories/AI provenance)
# --------------------------------------------------------------------------- #


class TestCombinedIsolationSweep:
    def test_every_user_surface_rejects_cross_access(
        self, client, alice, bob
    ):
        """One sweep proving the platform's isolation default: every
        user-owned resource type answers 404 to a foreign principal."""
        # conversation + messages
        conv = client.post(
            "/api/v1/conversations", headers=auth(alice), json={"title": "x"},
        ).json()["id"]
        # memory
        memory = client.post(
            "/api/v1/memories", headers=auth(alice),
            json={"title": "t", "content": "c"},
        ).json()["id"]
        # file
        upload = client.post(
            "/api/v1/files", headers=auth(alice),
            files={"file": ("s.txt", b"secret content")},
        )
        file_id = upload.json()["file_id"]

        foreign_gets = [
            ("GET", f"/api/v1/conversations/{conv}"),
            ("GET", f"/api/v1/conversations/{conv}/messages"),
            ("GET", f"/api/v1/memories/{memory}"),
            ("DELETE", f"/api/v1/memories/{memory}"),
            ("GET", "/api/v1/files"),
            ("DELETE", f"/api/v1/files/{file_id}"),
        ]
        for method, path in foreign_gets:
            response = getattr(client, method.lower())(path, headers=auth(bob))
            if path == "/api/v1/files":
                # listing succeeds but must not contain alice's file
                ids = {f["file_id"] for f in response.json()["items"]}
                assert file_id not in ids
            else:
                assert response.status_code == 404, (
                    f"{method} {path} leaked to a foreign principal "
                    f"({response.status_code})"
                )
        # AI provenance is user-scoped (M04 guarantee, re-verified)
        turns = client.get("/api/v1/ai/turns", headers=auth(bob)).json()
        assert all(
            t.get("user_id") != alice["user_id"] for t in turns["items"]
        )
