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
| `test_mission_worker.py` | Async job queue: idempotent duplicate enqueue (per-user keys); exactly-once claim under 4 concurrent claimers; full worker execution lifecycle with real mission records; failed-mission terminal semantics; infrastructure-failure backoff + dead-letter; crash -> expired-lease recovery -> re-execution; heartbeat lease extension; cancel semantics; permissions + cross-user isolation + inactive-owner refusal; honest queue health; graceful shutdown mid-job. |
| `test_concurrency.py` | Deadlock regression (real uvicorn per test): concurrent memory writes, tool invocations, auth session cycles, parallel missions, mixed valid/invalid writes (rollback), two-user isolation, duplicate-enqueue idempotency — each asserts bounded completion (<15s), no health freeze (<2s; broken code froze 30s), durability and correctness. |
| `test_ai_router.py` | Free-tier hard gate (paid models never route), capability/context/health selection, deterministic fallback with recorded attempts, honest unavailable codes, roster honesty. |
| `test_files.py` | Signature validation (extension lies rejected both ways), size limits + events, ownership isolation, TTL purge lifecycle, real PDF embedded-text extraction, REAL OCR on an image-only PDF (pypdfium2+tesseract, ocr_used marked), DOCX/XLSX/CSV/TXT anchors, image facts + verbatim OCR + disclosed vision limitations. |
| `test_zai_cli_adapter.py` | Real subprocess lifecycle against a test-double CLI: process-group kill on timeout (orphan children die), 2 MiB output cap, adversarial response shapes, env allowlist (no MONEYPULATOR_* reaches the child), argv secret hygiene, concurrency without temp-file leaks. |
| `test_ai_governance.py` | Circuit breaker (open/skip/half-open recovery, longer rate-limit cooldown, success reset), bounded probes (cooldown, force, health effects), stale-roster flags, capability negotiation matrix + typed ai_capability_unavailable, probe endpoint contract. |
| `test_agent_evidence.py` | Typed specialist evidence (runtime-derived quality, never model-claimed), one turn mixing provider failure + timeout + malformed call + allowlist block with durable partials, risk-guardian veto, registry permission denial audit, prompt-injection resistance (document/tool-output injections blocked and recorded), numeric-conflict disagreement with source attribution. |
| `test_file_safety.py` | Decompression bombs (ratio/total/member caps from the ZIP directory), path traversal via declared names, cross-user isolation on every file tool, real mixed embedded/OCR PDF provenance, vision consent (default = zero AI calls) + routing disclosure, purge deletes physical bytes. |
| `test_metrics_redaction.py` | Metrics registry aggregation + bounded rings, /api/v1/metrics contract, live tool counters, file content never in logs, metrics carry no user content. |
| `test_integration_contracts.py` | Versioned integration contracts asserted against the real OpenAPI + tool registry; committed openapi-v1.json + tools-v1.json artifact drift guards (semantic projections). |
| `test_integration_harness.py` | Unified integration harness (marker `harness`): boots the real candidate (real migrations, auth, tools, file bytes), checks startup/migrations/health/auth/tools/stream-surface/failure paths, reports exact component SHAs. The critical-suite acceptance run is this file twice consecutively. |
| `test_migration_map.py` | Migration control plane: single intended head on this branch, the four-branch union graph (heads/branch point/shared prefix), synthetic conflict detection, head-merge reconciliation generator. |
| `test_tenancy.py` | Cross-user isolation for jobs, alert rules, paper accounts (indistinguishability - no existence oracle), nested tool-call permission propagation with independent audit, combined isolation sweep. |
| `test_agent_runtime.py` | With the clearly-named StubScriptedAI test double: plan parsing/dispatch, model tool calls executing through the registry (tool_executions + audit rows asserted), allowlist enforcement, duplicate-call loop detection, budget exhaustion as honest partial failure, malformed-plan retry, risk-guardian disagreement surfacing, permissions + cross-user isolation + user-scoped provenance. |
| `test_ai_live.py` | OPT-IN (`MONEYPULATOR_LIVE_TESTS=1`), never in the default gate: real completion with provenance, roster health, real agent turn whose model-generated math tool call executes through the registry, real vision turn reading an uploaded chart. |
| `test_postgres.py` | OPT-IN (needs `pgserver`): real-PostgreSQL migration upgrade + drift check, exactly-once multi-worker queue claims under row locks, concurrent cross-session writes. |
| `test_integration_acceptance.py` | Cross-module chains: session -> conversation -> strategy_research with truthful provenance limitations; market quote -> persisted observation -> MARKET_DATA_UPDATED -> alert rule -> ALERT_TRIGGERED event + notification (offline stub); opt-in live Binance candles -> real strategy mission. |
| `test_trading_instruments.py` | Impossible instrument specs rejected; pip/tick grid; volume snapping; conversion rules. |
| `test_trading_trade_math.py` | Hand-computed notional/margin/P&L/costs/compounding; Decimal exactness. |
| `test_trading_stats.py` | Known-value statistics; minimum samples; undefined measures are null, never NaN. |
| `test_trading_montecarlo.py` | Seed reproducibility; percentile ladders; Kelly cap + labels. |
| `test_trading_sizing.py` | Risk-derived volume, snapping, infeasible-budget rejection, caps. |
| `test_ta_ohlcv.py` | Candle model relations; ordering/duplicate/incomplete handling; volume honesty. |
| `test_ta_indicators.py` | Hand-computed indicator values; lookback enforcement; causality (no future leakage). |
| `test_ta_structure.py` | Exact swing indices; trend classification; zones; breakout/retest; regimes; MTF. |
| `test_ta_fibonacci.py` | Golden-ratio levels; auto-anchoring; anchor honesty. |
| `test_strategy_engine.py` | BUY/SELL/WAIT paths per baseline; evidence separation; determinism; no fabricated probabilities. |
| `test_backtest_engine.py` | Next-open fills; no-look-ahead mutation guard; pessimistic stops; gap fills; cost decomposition; rejections; signal exits. |
| `test_backtest_validation.py` | IS/OOS split; walk-forward folds; bounded sensitivity sweep. |
| `test_trading_tools.py` | HTTP contract: statuses, 422 envelopes, permissions (`demo:trade` tier), persistence, isolation, execution recording, lock-stall regression. |
| `test_zhimski_agent.py` | Agent registration/dispatch whitelist; ANALYSIS_COMPLETED events; mission routing. |
| `test_workflow_strategy_research.py` | `strategy_research` missions; deterministic consistency check; honest failed-mission semantics. |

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


## Bootstrap / environment doctor (Mission 07)

    python scripts/doctor.py

Checks Python >= 3.12, the editable install of THIS checkout (a stray
installed copy runs instead of your changes), the gate tools, alembic
and optional capabilities - each missing piece printed with its exact
repair command. Exit 0 = the default backend gate can run.

## Integration harness (Mission 06)

Run the unified integration harness against the current tree:

    python scripts/integration_harness.py          # human report
    python scripts/integration_harness.py --json   # machine report

It boots the REAL candidate on a fresh database (real migrations from
clean, real auth, real tool executions, real file bytes) and reports
exact component identity (branch, commit, dirty state, dependency
versions). Absent surfaces are recorded honestly - e.g. the SSE market
stream is a peer contract (Eurelia) and is reported `absent` with the
reason on this branch. The critical-suite acceptance gate:

    python -m pytest tests/test_integration_harness.py tests/test_integration_contracts.py -q
    python -m pytest tests/test_integration_harness.py tests/test_integration_contracts.py -q

(twice consecutively; both runs must be green).

The harness accepts an explicit candidate checkout and reports exact
identity, migration head count, registered tools + permission map,
provider capabilities (five-state roster) and frontend/E2E presence:

    python scripts/integration_harness.py --candidate /path/to/candidate

## Single-command deterministic gates (Mission 07)

    python scripts/integration_gates.py [--candidate PATH]

One command running the deterministic gate battery against the
candidate: doctor, ruff, mypy, default pytest, migration single-head,
contract drift, and the integration harness TWICE with identical
results required; the PostgreSQL suite runs when pgserver is installed
(a missing install is reported as a skip - never as a pass). Live
provider checks, frontend gates and E2E are explicitly labelled
OPT-IN / NOT RUN - the gates never silently substitute a fixture for a
live provider. Exit 0 only when every required gate is green. The gates are
candidate-aware: the candidate must carry all required modules
(src/moneypulator, alembic/versions, scripts/integration_harness.py,
tests, pyproject.toml) and is identified by ONE full SHA with one
throwaway database per gate; an invalid candidate FAILS CLOSED - no
gates run, the exact missing modules are reported, nothing is
fabricated. The blocker register (docs/schemas/blocker-register.json)
is validated by tests/test_blockers_gates.py, including that B7's
acceptance test is executable and green.

## Migration control plane (Mission 06)

    python scripts/migration_map.py                # four-branch union graph
    python scripts/migration_map.py --markdown docs/migration-map.md
    python scripts/migration_map.py --emit-reconciliation alembic/versions

The map inspects every branch read-only (duplicate revisions, divergent
heads, conflicting table/column changes, downgrade data-loss risks).
`--emit-reconciliation` generates the head-merge revision for the lead
architect to run AFTER merging peer branches - it refuses when the graph
already has one head.
