"""Concurrency regression tests (Mission 04 priority-zero fix).

These exist to catch the server-side concurrent-write deadlock found by
MORGÆN in Mission 03 (root-caused with py-spy): request transactions
committed at dependency teardown ran AFTER the response was transmitted,
so one request held the SQLite write lock across its response send while
a second writing route busy-waited for that lock ON THE ASYNCIO EVENT
LOOP. Measured before the fix (real uvicorn, 8 concurrent POSTs): the
health endpoint froze for the full 30-second SQLite busy timeout and 6
of 8 writes failed with 500.

The fix (api/deps.py): every route handler is a sync ``def`` (FastAPI
runs it in the anyio threadpool - sqlite waits never touch the loop) and
write routes commit via the ``committing`` decorator BEFORE the response
is serialized and sent.

Each test here boots a REAL uvicorn server on a real per-test SQLite
database (real migrations) and drives it over real HTTP with concurrent
threads, proving:

- bounded completion (no 30s stalls),
- no event-loop freeze (health probe stays fast during write storms),
- durability (every accepted write is persisted),
- correct rollback (rejected writes leave nothing behind),
- isolation (concurrent users never see each other's data),
- idempotency where the contract promises it.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import uvicorn
from sqlalchemy import func, select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import (
    AuditEvent,
    Conversation,
    EventRecord,
    Memory,
    Mission,
    ToolExecution,
)
from moneypulator.db.models import Session as SessionRow

from .conftest import auth, make_user

# Generous-but-discriminating bounds: the broken code took 30+s and failed
# requests; healthy runs measured 0.06s wall for 8 writers, probe < 0.2s.
WALL_LIMIT_S = 15.0
PROBE_LIMIT_S = 2.0


class LiveServer:
    """Real uvicorn server on a real migrated SQLite database."""

    def __init__(self, tmp_path: str, **settings_overrides) -> None:
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/concurrency.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=10_000,
            rate_limit_window_seconds=60,
            log_level="warning",
            orchestrator_max_workers=4,
            **settings_overrides,
        )
        self.app = create_app(settings)
        self.port = 8890 + (hash(tmp_path) % 60)
        config = uvicorn.Config(
            self.app, host="127.0.0.1", port=self.port, log_level="error"
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> LiveServer:
        self.thread.start()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("uvicorn did not start")

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def seed_user(self, username: str, role: str = "user") -> dict:
        user = make_user(self.app, username, role=role)
        # Warm the connection pool so seeding does not pollute measurements.
        httpx.get(f"{self.base}/health/live", timeout=10)
        return user


class WriteStorm:
    """Runs N concurrent HTTP calls plus a health-freeze probe."""

    def __init__(self, server: LiveServer, n: int) -> None:
        self.server = server
        self.n = n
        self.probe_latencies: list[float] = []
        self._probe_stop = threading.Event()
        self.results: list[tuple[int, object]] = []
        self._lock = threading.Lock()

    def _probe_loop(self) -> None:
        while not self._probe_stop.is_set():
            t0 = time.monotonic()
            try:
                response = httpx.get(f"{self.server.base}/health/live", timeout=30)
                assert response.status_code == 200
            except Exception:  # noqa: BLE001 - recorded as a freeze
                pass
            self.probe_latencies.append(time.monotonic() - t0)
            time.sleep(0.02)

    def run(self, request_fn) -> list[tuple[int, object]]:
        """request_fn(i) -> (status_code, payload-or-exception)."""
        probe = threading.Thread(target=self._probe_loop, daemon=True)
        probe.start()
        barrier = threading.Barrier(self.n)

        def worker(i: int) -> None:
            barrier.wait(timeout=15)
            outcome = request_fn(i)
            with self._lock:
                self.results.append(outcome)

        with ThreadPoolExecutor(max_workers=self.n) as pool:
            t0 = time.monotonic()
            futures = [pool.submit(worker, i) for i in range(self.n)]
            for future in futures:
                future.result(timeout=WALL_LIMIT_S * 4)
            self.wall = time.monotonic() - t0
        self._probe_stop.set()
        probe.join(timeout=5)
        return self.results

    def assert_healthy(self) -> None:
        assert self.wall < WALL_LIMIT_S, (
            f"write storm took {self.wall:.1f}s (bounded completion violated)"
        )
        worst = max(self.probe_latencies) if self.probe_latencies else 0.0
        assert worst < PROBE_LIMIT_S, (
            f"health probe froze for {worst:.2f}s (event loop blocked)"
        )


class TestConcurrentMemoryWrites:
    def test_bounded_completion_no_freeze_durability(
        self, tmp_path, session_factory_unused=None
    ):
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            storm = WriteStorm(server, 16)

            def write(i: int):
                response = httpx.post(
                    f"{server.base}/api/v1/memories", headers=auth(alice),
                    json={"title": f"m{i}", "content": f"body {i}"},
                    timeout=WALL_LIMIT_S * 2,
                )
                return response.status_code, response.json()

            results = storm.run(write)
            storm.assert_healthy()
            assert [status for status, _ in results] == [201] * 16

            with server.app.state.session_factory() as db:
                count = db.scalar(
                    select(func.count()).select_from(Memory).where(
                        Memory.user_id == alice["user_id"]
                    )
                )
            assert count == 16  # durability: every accepted write persisted


class TestConcurrentToolInvocations:
    def test_tool_executions_and_events_survive_write_storm(self, tmp_path):
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            storm = WriteStorm(server, 12)

            def invoke(i: int):
                response = httpx.post(
                    f"{server.base}/api/v1/tools/math.evaluate/invoke",
                    headers=auth(alice),
                    json={"input": {"expression": f"{i} * 11"}},
                    timeout=WALL_LIMIT_S * 2,
                )
                return response.status_code, (i, response.json())

            results = storm.run(invoke)
            storm.assert_healthy()
            assert [s for s, _ in results] == [200] * 12
            for _status, (i, payload) in results:
                assert payload["output"]["value"] == i * 11  # correct results

            with server.app.state.session_factory() as db:
                executions = db.scalar(
                    select(func.count()).select_from(ToolExecution).where(
                        ToolExecution.status == "succeeded"
                    )
                )
                events = db.scalar(
                    select(func.count()).select_from(EventRecord).where(
                        EventRecord.name == "TOOL_EXECUTION_COMPLETED"
                    )
                )
                audits = db.scalar(
                    select(func.count()).select_from(AuditEvent).where(
                        AuditEvent.action == "tool.invoke",
                        AuditEvent.result == "allowed",
                    )
                )
            assert executions == 12  # durability under concurrency
            assert events == 12
            assert audits == 12


class TestConcurrentAuthWrites:
    def test_session_creation_and_revocation_storm(self, tmp_path):
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            storm = WriteStorm(server, 10)

            def session_cycle(i: int):
                # create + revoke a session per worker: two writes each
                created = httpx.post(
                    f"{server.base}/api/v1/auth/sessions", headers=auth(alice),
                    timeout=WALL_LIMIT_S * 2,
                )
                if created.status_code != 201:
                    return created.status_code, created.json()
                token = created.json()["token"]
                session_id = created.json()["session_id"]
                revoked = httpx.delete(
                    f"{server.base}/api/v1/auth/sessions/{session_id}",
                    headers=auth(alice), timeout=WALL_LIMIT_S * 2,
                )
                return (created.status_code, revoked.status_code), token

            results = storm.run(session_cycle)
            storm.assert_healthy()
            for statuses, _ in results:
                assert statuses == (201, 204)

            with server.app.state.session_factory() as db:
                rows = list(
                    db.scalars(
                        select(SessionRow).where(
                            SessionRow.user_id == alice["user_id"]
                        )
                    )
                )
            assert len(rows) == 10
            assert all(row.revoked_at is not None for row in rows)


class TestConcurrentMissionWrites:
    def test_parallel_mission_runs_persist_all_outcomes(self, tmp_path):
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            storm = WriteStorm(server, 6)

            def run_mission(i: int):
                response = httpx.post(
                    f"{server.base}/api/v1/missions", headers=auth(alice),
                    json={
                        "workflow": "research_question",
                        "input": {"question": f"q{i}",
                                  "expressions": [f"{i}+1", f"{i}*2"],
                                  "cross_check": True},
                    },
                    timeout=WALL_LIMIT_S * 2,
                )
                return response.status_code, (i, response.json())

            results = storm.run(run_mission)
            storm.assert_healthy()
            assert [s for s, _ in results] == [200] * 6
            for _, (i, payload) in results:
                assert payload["status"] == "succeeded"
                assert payload["summary"]["answers"][f"{i}+1"] == i + 1

            with server.app.state.session_factory() as db:
                missions = db.scalar(
                    select(func.count()).select_from(Mission).where(
                        Mission.requested_by_user_id == alice["user_id"]
                    )
                )
            assert missions == 6


class TestRollbackUnderConcurrency:
    def test_rejected_writes_leave_nothing_behind(self, tmp_path):
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            storm = WriteStorm(server, 16)

            def mixed_write(i: int):
                # Even workers send valid writes, odd workers send invalid
                # ones (bad kind) that must be rejected and rolled back.
                body = (
                    {"title": f"ok{i}", "content": "fine"}
                    if i % 2 == 0
                    else {"title": f"bad{i}", "content": "x", "kind": "bogus"}
                )
                response = httpx.post(
                    f"{server.base}/api/v1/memories", headers=auth(alice),
                    json=body, timeout=WALL_LIMIT_S * 2,
                )
                return response.status_code, i

            results = storm.run(mixed_write)
            storm.assert_healthy()
            statuses = {i: status for status, i in results}
            for i in range(16):
                expected = 201 if i % 2 == 0 else 422
                assert statuses[i] == expected

            with server.app.state.session_factory() as db:
                titles = {
                    row.title
                    for row in db.scalars(
                        select(Memory).where(Memory.user_id == alice["user_id"])
                    )
                }
            # exactly the 8 valid writes persisted - no partial/ghost rows
            assert titles == {f"ok{i}" for i in range(0, 16, 2)}


class TestIsolationUnderConcurrency:
    def test_concurrent_users_never_see_each_other(self, tmp_path):
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            bob = server.seed_user("bob")
            storm = WriteStorm(server, 20)

            def write_as(i: int):
                user = alice if i % 2 == 0 else bob
                response = httpx.post(
                    f"{server.base}/api/v1/conversations", headers=auth(user),
                    json={"title": f"private-{i}"}, timeout=WALL_LIMIT_S * 2,
                )
                return response.status_code, (user["username"], i)

            results = storm.run(write_as)
            storm.assert_healthy()
            assert [s for s, _ in results] == [201] * 20

            with server.app.state.session_factory() as db:
                alice_rows = list(db.scalars(
                    select(Conversation).where(
                        Conversation.user_id == alice["user_id"]
                    )))
                bob_rows = list(db.scalars(
                    select(Conversation).where(
                        Conversation.user_id == bob["user_id"]
                    )))
            assert len(alice_rows) == 10
            assert len(bob_rows) == 10

            # Live check too: each listing shows only its owner's threads.
            alice_seen = httpx.get(
                f"{server.base}/api/v1/conversations", headers=auth(alice),
                timeout=10,
            ).json()["items"]
            bob_seen = httpx.get(
                f"{server.base}/api/v1/conversations", headers=auth(bob),
                timeout=10,
            ).json()["items"]
            assert len(alice_seen) == 10 and len(bob_seen) == 10
            assert {c["title"] for c in alice_seen} == {
                f"private-{i}" for i in range(0, 20, 2)
            }


class TestIdempotencyUnderConcurrency:
    def test_duplicate_enqueue_single_job(self, tmp_path):
        """Same idempotency key fired concurrently -> exactly one job."""
        with LiveServer(tmp_path) as server:
            alice = server.seed_user("alice")
            storm = WriteStorm(server, 8)

            def enqueue(_i: int):
                response = httpx.post(
                    f"{server.base}/api/v1/mission-jobs", headers=auth(alice),
                    json={
                        "workflow": "research_question",
                        "input": {"question": "idem", "expressions": ["1+1"]},
                        "idempotency_key": "same-key",
                    },
                    timeout=WALL_LIMIT_S * 2,
                )
                return response.status_code, response.json()["job_id"]

            results = storm.run(enqueue)
            storm.assert_healthy()
            job_ids = {job_id for _, job_id in results}
            # All concurrent duplicates resolved to ONE job row.
            assert len(job_ids) == 1


# --------------------------------------------------------------------------- #
# Mission 05 §5: no DB write transaction open during inference
# --------------------------------------------------------------------------- #


class SlowScriptedProvider:
    """TEST-ONLY provider: real latency (sleep) then a canned FINAL.

    Simulates a slow free-model call so the test can prove, from the
    OUTSIDE, that the platform holds no SQLite write transaction while
    inference runs.
    """

    def __init__(self, latency_s: float = 1.5) -> None:
        self.latency_s = latency_s
        self.calls = 0

    def status(self):
        from moneypulator.ai.contracts import ProviderStatus

        return ProviderStatus.OPERATIONAL

    def complete(self, model, request):
        self.calls += 1
        time.sleep(self.latency_s)
        from moneypulator.ai.contracts import CompletionResult, UsageMetadata

        prompt = " ".join(m.get("content", "") for m in request.messages)
        if "select which specialists" in prompt:
            # Planner call: a valid conversational plan (no specialists
            # -> the operator answers directly; both turns stay slow).
            text = '{"roles": [], "reasoning": "conversational"}'
        else:
            text = "slow analysis complete"
        return CompletionResult(
            text=text,
            provider="stub-slow",
            model_id=model.model_id,
            usage=UsageMetadata(prompt_tokens=1, completion_tokens=1),
            latency_ms=int(self.latency_s * 1000),
        )


class TestNoWriteLockDuringInference:
    def test_concurrent_ai_turns_with_long_provider_latency_hold_no_lock(
        self, tmp_path
    ):
        """Two concurrent agent turns whose 'model calls' take 1.5s each:
        while inference sleeps, independent writers and health probes
        must complete quickly - proving no DB write transaction remains
        open during provider latency (the Mission 04 fix holds under the
        Mission 05 AI runtime)."""
        from moneypulator.agents.ai_runtime import AgentRuntime
        from moneypulator.ai.contracts import ModelCapability, ModelDescriptor
        from moneypulator.ai.roster import Roster
        from moneypulator.ai.router import AIRouter
        from moneypulator.ai.service import AIService
        from moneypulator.memory.service import MemoryService

        with LiveServer(str(tmp_path)) as server:
            slow = SlowScriptedProvider(latency_s=1.5)
            model = ModelDescriptor(
                model_id="slow-stub",
                provider="stub",
                kind="zai_cli",
                capabilities=frozenset(
                    {ModelCapability.REASONING, ModelCapability.TOOL_CALLING}
                ),
                free_tier=True,
                source="test fixture",
                priority=1,
            )
            server.app.state.ai_router = AIRouter(
                Roster(models=[model]), {"zai_cli": slow}
            )
            server.app.state.ai_service = AIService(
                server.app.state.ai_router, server.app.state.bus
            )
            server.app.state.agent_runtime = AgentRuntime(
                settings=server.app.state.settings,
                ai_service=server.app.state.ai_service,
                tools=server.app.state.tools,
                memory=MemoryService(),
                bus=server.app.state.bus,
                session_factory=server.app.state.session_factory,
            )

            alice = server.seed_user("ai_lock_alice")
            bob = server.seed_user("ai_lock_bob")
            base = server.base
            alice_headers = auth(alice)
            bob_headers = auth(bob)

            conv_a = httpx.post(
                f"{base}/api/v1/conversations", headers=alice_headers,
                json={"title": "a"}, timeout=10,
            ).json()["id"]
            conv_b = httpx.post(
                f"{base}/api/v1/conversations", headers=bob_headers,
                json={"title": "b"}, timeout=10,
            ).json()["id"]

            # The planner + specialist + aggregator are all slow (1.5s
            # each) -> each turn spends ~4.5s inside "provider latency".
            turn_results: list = []
            writer_latencies: list = []
            probe_latencies: list = []
            start_barrier = threading.Barrier(4)

            def run_agent_turn(user_headers, conversation_id, out, index):
                start_barrier.wait()
                response = httpx.post(
                    f"{base}/api/v1/ai/conversations/{conversation_id}/agent-turn",
                    headers=user_headers,
                    json={"message": "analyze the current situation"},
                    timeout=60,
                )
                out.append((index, response.status_code))

            def independent_writer():
                start_barrier.wait()
                for _ in range(4):
                    t0 = time.monotonic()
                    response = httpx.post(
                        f"{base}/api/v1/memories", headers=alice_headers,
                        json={"title": "note", "content": "while ai runs"},
                        timeout=30,
                    )
                    writer_latencies.append(
                        (response.status_code, time.monotonic() - t0)
                    )

            def health_probe():
                start_barrier.wait()
                for _ in range(6):
                    t0 = time.monotonic()
                    httpx.get(f"{base}/health/live", timeout=30)
                    probe_latencies.append(time.monotonic() - t0)
                    time.sleep(0.3)

            threads = [
                threading.Thread(
                    target=run_agent_turn,
                    args=(alice_headers, conv_a, turn_results, 0),
                ),
                threading.Thread(
                    target=run_agent_turn,
                    args=(bob_headers, conv_b, turn_results, 1),
                ),
                threading.Thread(target=independent_writer),
                threading.Thread(target=health_probe),
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=90)

            # Both slow turns completed successfully.
            assert sorted(turn_results) == [(0, 201), (1, 201)], turn_results
            assert slow.calls >= 4  # planner + direct answer per turn
            # Independent writers were NOT blocked by inference: every
            # memory write finished fast (a held write transaction would
            # have serialized these behind the whole turn).
            assert writer_latencies, "writer thread produced no results"
            slow_writes = [
                (code, lat) for code, lat in writer_latencies
                if lat > 2.0
            ]
            assert not slow_writes, (
                f"independent writes blocked during inference: {slow_writes}"
            )
            assert all(code == 201 for code, _ in writer_latencies)
            # Health never froze.
            assert probe_latencies and max(probe_latencies) < 2.0, (
                f"health froze during inference: {probe_latencies}"
            )


# --------------------------------------------------------------------------- #
# Mission 08 B7: admin api-key revocation under a write storm
# --------------------------------------------------------------------------- #


class TestAdminRevokeUnderStorm:
    """B7 closure evidence: MORGÆN observed `DELETE /auth/api-keys/{id}`
    500ing for an admin principal on EURELIA's build (her branch predates
    the Mission 04 sync-route/committing deadlock fix). Reproduced on her
    actual exported tree: with an 8-writer storm her build yields 5x500
    and the admin revoke stalls ~25s (async routes busy-wait the SQLite
    lock ON the event loop). This test proves MY build - same scenario -
    completes the revoke fast, with zero 500s: the fix is the M04
    deadlock repair already on this branch, inherited by integration.
    """

    def test_admin_revoke_foreign_key_completes_fast_under_write_storm(
        self, tmp_path
    ):
        with LiveServer(str(tmp_path)) as server:
            admin = make_user(server.app, "b7_admin", role="admin")
            alice = make_user(server.app, "b7_alice")
            writers = [server.seed_user(f"b7_writer_{i}") for i in range(8)]
            base = server.base
            admin_headers = auth(admin)
            alice_key = httpx.get(
                f"{base}/api/v1/auth/api-keys", headers=auth(alice), timeout=10
            ).json()[0]["key_id"]

            results: dict = {}
            barrier = threading.Barrier(9)

            def writer(i: int) -> None:
                barrier.wait()
                t0 = time.monotonic()
                response = httpx.post(
                    f"{base}/api/v1/memories", headers=auth(writers[i]),
                    json={"title": "s", "content": "x"}, timeout=90,
                )
                results.setdefault("writes", []).append(
                    (response.status_code, time.monotonic() - t0)
                )

            def admin_revoke() -> None:
                barrier.wait()
                time.sleep(0.2)  # fire mid-storm
                t0 = time.monotonic()
                response = httpx.delete(
                    f"{base}/api/v1/auth/api-keys/{alice_key}",
                    headers=admin_headers, timeout=90,
                )
                results["revoke"] = (response.status_code, time.monotonic() - t0)

            threads = [
                threading.Thread(target=writer, args=(i,)) for i in range(8)
            ] + [threading.Thread(target=admin_revoke)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=120)

            codes = [c for c, _ in results["writes"]]
            # Zero 500s across the storm (Eurelia's build: 5 of 8 died).
            assert all(code == 201 for code in codes), codes
            # The admin revoke completed fast (her build: ~25s stall).
            status, latency = results["revoke"]
            assert status == 204, (status, latency)
            assert latency < 5.0, f"admin revoke stalled {latency:.1f}s"

            # Tenancy/audit evidence for the admin actor: the revocation
            # is recorded with BOTH the acting admin and the owning user.
            with server.app.state.session_factory() as db:
                from sqlalchemy import select

                from moneypulator.db.models import AuditEvent
                revocations = list(db.scalars(select(AuditEvent).where(
                    AuditEvent.action == "security.api_key.revoke",
                    AuditEvent.resource == f"api_key:{alice_key}",
                )))
                assert revocations, "admin revocation must be audited"
                assert revocations[-1].actor_user_id == admin["user_id"]
