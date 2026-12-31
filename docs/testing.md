# Testing

## Philosophy

- **Integration-first.** Tests exercise the real application: real HTTP
  via `TestClient`, real SQLite file database per test, real Alembic
  migrations (every fixture DB is created by `alembic upgrade head`),
  real registries and engine. No production code paths are mocked.
- **Mocks only where the directive allows** — for absent external
  infrastructure the platform *reports* unconfigured states instead of
  mocking them; tests assert that honesty (e.g. `market.quote` ⇒ 503
  `tool_unconfigured`), they do not fake market data.
- **Isolation by fresh state.** Each test gets its own database
  (`tmp_path`) and its own seeded users, so tests cannot interfere.

## Running

```bash
pytest                      # full suite (~100 tests)
pytest tests/test_tools.py -v
pytest -k isolation         # keyword selection
```

Requirements: `pip install -e ".[dev]"`. Python 3.12.

## Coverage map

| File | Verifies |
|---|---|
| `test_config.py` | Validation invariants: production secret required, real-trading acknowledgement gate, ephemeral keys, summaries never leak secrets. |
| `test_migrations.py` | Fresh upgrade creates all tables; persistence round-trip; FK constraints enforced; **migration ↔ models parity** (drift test). |
| `test_health.py` | Liveness; readiness with per-component truth; degraded auth (ephemeral key); broken DB ⇒ 503 `not_ready`. |
| `test_auth.py` | 401s; whoami; user creation (admin-only); API-key lifecycle (hash-only storage, revocation, scopes narrowing); session issuance/revoke; bootstrap admin; auth-failure auditing. |
| `test_isolation.py` | Cross-user access impossible: conversations/messages/memories/missions/notifications all 404 or empty for other users; tamper attempts fail. |
| `test_memory.py` | Conversation + message CRUD with ordering; memory save/search (text/kind/tag)/correct/delete/export; invalid kinds rejected. |
| `test_agents.py` | Builtins operational with capabilities; descriptor-only agent honestly `unavailable`; registration permission; heartbeat; deregister; execution counters. |
| `test_tools.py` | Calculator precedence/functions/variables, division-by-zero and malformed input 422s, **code-injection attempts cannot execute**; execution recording; honest tool listing; unknown tool 404; permission denial audited; unconfigured + no-driver market states; timezone handling; slow-tool timeout recorded as `timed_out`. |
| `test_orchestration.py` | Workflow listing; unknown workflow 404; invalid input 422; success persists mission/tasks/events; partial and failed mission semantics; cross-check consistency; history/detail; conflict-detection unit tests on the aggregation contract. |
| `test_events.py` | Envelope validation (unknown names/extra fields rejected); START/COMPLETED/FAILED events persisted; bus isolates failing subscribers; events API admin-only; audit API admin-only; mission → notification fan-out + mark-read. |
| `test_rate_limit.py` | 429 with `Retry-After` after burst; liveness exempt; buckets per credential. |

## Conventions for new tests

1. Use the fixtures: `client` (app + TestClient), `alice`/`bob`/`admin`
   (seeded principals), `session_factory` (direct DB assertions).
2. Prefer going through the HTTP API — that is the contract.
3. Assert the error envelope (`error.code`, `error.details`), not just
   status codes.
4. Any model change must come with a migration; the parity test will
   fail otherwise.
5. Never weaken an assertion to get green — fix the code or document the
   deviation honestly.

## CI

`.github/workflows/ci.yml` runs on every push and pull request:
`ruff check src tests alembic` → `mypy` → `pytest tests/ -q`.
