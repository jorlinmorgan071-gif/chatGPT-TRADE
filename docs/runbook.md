# Runbook: API server, mission worker, market data, troubleshooting

Operational guide for the integrated platform (Mission 03). All commands
assume the repository root unless stated otherwise.

## Starting the platform

### 1. Install (once per environment)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cd frontend && npm ci --no-fund --no-audit && cd ..   # only if you run the UI
cp .env.example .env                                   # adjust; safe defaults
```

### 2. API server

```bash
moneypulator            # or: python -m moneypulator
# serves http://127.0.0.1:8000  (docs at /docs, health at /health/*)
```

Runs `alembic upgrade head` on startup (disable with
`MONEYPULATOR_RUN_MIGRATIONS=false`). Set
`MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN=<long-random-secret>` before first
start to ensure an admin credential.

### 3. Mission worker (required for async mission jobs)

```bash
moneypulator-worker     # or: python -m moneypulator.worker
```

The worker process shares the same database and configuration as the API.
It recovers expired leases on startup, then polls for queued jobs.

- **Enqueue jobs:** `POST /api/v1/mission-jobs` (HTTP 202, non-blocking;
  returns `job_id`; see docs/api-conventions.md).
- **Poll:** `GET /api/v1/mission-jobs/{job_id}` - includes the linked
  mission (summary, error count) once the worker executed it.
- **Graceful shutdown:** `SIGTERM`/`SIGINT` - the worker stops claiming,
  finishes the job in flight, exits 0.
- **Worker liveness:** per job, `leased_by` + `lease_expires_at` show who
  holds it; a `running` job whose lease is long expired means a dead
  worker - recovery requeues it automatically.

Multiple workers may run against one database. On SQLite, exactly-once
claiming is guaranteed (single-writer serialization) but throughput is
bounded by that single writer; for production multi-worker deployments
point `MONEYPULATOR_DATABASE_URL` at PostgreSQL - the claim is plain
SQLAlchemy Core and runs on both dialects unchanged.


### 4. Demo missions on the worker (Eurelia paper practice)

- Configure the internal PAPER venue: `MONEYPULATOR_DEMO_BROKER=paper-simulated`
  (SIMULATED execution; deterministic fill assumptions via
  `MONEYPULATOR_PAPER_*`; every fill labelled `paper_simulated_fill`).
- Keep the market-data provider configured (`MONEYPULATOR_MARKET_DATA_PROVIDER=binance`):
  mission ticks price and decide on REAL provider observations only.
- Start a mission (`demo.mission.start`): the worker executes its ticks via the
  `demo_mission_tick` workflow (orchestrator -> mission-runner agent ->
  `demo.mission.tick` tool). One queued job per running mission; each completed
  tick schedules the next (data-driven cadence or `cadence_seconds`).
- `demo.mission.get` shows the runner state: `next_run_at`, an honest
  `overdue` flag when a due job sits unclaimed (start the worker), and the
  exact prerequisites. Pause/cancel remove scheduled jobs; the emergency stop
  (`risk.emergency_stop`) halts the runner.
- Reconciliation (Mission 04): the runner state carries a
  `reconciliation` block — the executing worker and its lease (= the worker
  heartbeat, renewed while a tick executes; an expired lease on a running
  job means the worker died and lease recovery will requeue the tick),
  the last successful tick, tick counters and the exact state reason.
  Everything needed to judge a mission after a crash, restart or host
  sleep — without guessing.
- Skipped tick outcomes (risk refusal, sizing rejection, venue gap) are
  honest results, not failures: the mission keeps its cadence. Only
  state-changing problems (provider failure, data validation, engine
  error) pause it — with the precise reason.
- No in-process scheduler exists: no ticks run while the worker process (or
  the host) is down. Nothing promises overnight autonomy.
- Paper performance: `demo.mission.performance` (SIMULATED; never predicts
  live returns).

Troubleshooting: jobs stuck `queued` -> worker not running; `overdue` on a
mission -> same cause; mission `paused` with `market data ...` reason ->
provider unconfigured/unavailable; order tools `unconfigured` ->
`MONEYPULATOR_DEMO_BROKER` not set to `paper-simulated`.

### 4. Frontend workstation

```bash
cd frontend
npm run dev             # dev server; or: npm run build && npm run preview
```

For a browser UI served from a different origin than the API, set
`MONEYPULATOR_CORS_ORIGINS` on the API (comma-separated exact origins;
credentials/cookies are never enabled - the UI uses bearer tokens).

## Configuring Binance market data

```bash
# .env
MONEYPULATOR_MARKET_DATA_PROVIDER=binance
# Binance PUBLIC spot data needs NO API key. Optionally pin a mirror:
# MONEYPULATOR_MARKET_DATA_BASE_URL=https://api.binance.com
```

Then `market.quote` / `market.candles` fetch REAL data: every fetch is
validated, persisted to `market_observations` (bounded retention via
`MONEYPULATOR_MARKET_OBSERVATIONS_RETENTION`), and emits
`MARKET_DATA_UPDATED`. Any other provider value (or empty) keeps the
tools honestly `unconfigured`/`unavailable` - the platform never
fabricates prices.

## Interpreting provider health

`GET /health/ready` reports per-component truth:

| Component state shown | Meaning | Action |
|---|---|---|
| `market_data: operational` | Provider configured AND a real fetch/health probe succeeds | none |
| `market_data: unconfigured` | No provider set | set `MONEYPULATOR_MARKET_DATA_PROVIDER=binance` |
| `market_data: provider_failure` | Configured provider failing (network/5xx/rate limit/stale) | check provider status; the tool returns 503 `provider_failure`, never fake data |
| `mission_queue: operational` | Queue table reachable; detail lists pending jobs and depth by state | none |
| `auth: degraded` | Ephemeral secret key (dev/test only) | set `MONEYPULATOR_SECRET_KEY` |
| `database: unavailable` → HTTP 503 | DB down - readiness is honest, not just "process up" | restore the database |

Circuit breaking: after repeated provider failures the market tools go
`degraded`/`unavailable` with the reason until a successful probe
recovers them; tool listings (`GET /api/v1/tools`) show the same truth.

### Provider self-test (redacted)

```bash
.venv/bin/python -m moneypulator.market_data.selftest          # offline
.venv/bin/python -m moneypulator.market_data.selftest --live    # real checks
```

Prints the redacted configuration (never token values), the full
capability matrix (quote semantics, executable pricing, intraday,
streaming per provider) and — with `--live` — one honest connectivity
attempt per surface. Exit code 0/1.

### Environment doctor (bootstrap/verify)

```bash
.venv/bin/python -m moneypulator.market_data.doctor
```

Checks everything the CLI gates need (editable install, ruff/mypy/
pytest on PATH, suite collectability, alembic) plus the optional
PostgreSQL (`pgserver` + `psycopg`) and live-test markers, printing the
EXACT repair command for anything missing — a missing tool is an
environment failure to repair, never a reason to alter tests. Exit 0 =
environment complete for the default gates; exit 1 = repairs required
(each printed with its fix). If ruff/mypy show MISSING, activate the
project venv first (`source .venv/bin/activate`) or invoke them via
`.venv/bin/<tool>`.

### Market + stream health dashboard (Mission 05/06)

`market.health` is one honest view of BOTH layers:

- **provider**: state, last success/attempt, consecutive failures,
  circuit breaker, clock drift, **request latency of the last successful
  call** (`last_latency_seconds`), capability matrix, **credential state
  split by access class** (`credential_state`: market_data connectivity
  vs account access vs order execution — presence truth only, never
  values), failover count + candidate list (visible substitutions);
- **stream** (when the stream layer runs): connection status,
  `last_message_at` (quote age), message/quotes/candles counters,
  `sequence_gaps`, `reconnects`, `backfills`, `dropped_events` (queue
  backpressure) and `listener_drops` (slow consumers), plus the last
  error.

The versioned contract for all these fields is
`docs/market-stream-contracts.md` (market-v1.2 / stream-sse-v2).

Failover note: with `MONEYPULATOR_MARKET_DATA_FAILOVER_PROVIDERS`
configured, a primary transport/HTTP failure is served by the first
SEMANTICALLY compatible candidate — the observation `provider` field
always names the server that actually served (no silent substitution;
daily reference rates can never substitute intraday quotes).

## Demo trading and the real-money boundary

- Demo accounts, orders, positions and risk limits work WITHOUT a broker
  driver: order SUBMISSION is broker-gated and honestly `unconfigured`
  until a verified adapter + credentials exist (`MONEYPULATOR_DEMO_BROKER`).
- The RiskGuardian enforces limits server-side on every submission
  (409 `risk_limit_reached` + event + notification; emergency stop:
  `risk.emergency_stop` tool).
- **Real-money trading is disabled by default and nothing in the
  integrated platform activates it.** `MONEYPULATOR_REAL_TRADING_ENABLED`
  requires the exact acknowledgement string, and no live-account pathway
  exists in the codebase.

## Troubleshooting

| Symptom | Diagnosis | Fix |
|---|---|---|
| Async job stuck `queued` | No worker process running | start `moneypulator-worker` |
| Job `running` forever, lease expired | Worker crashed mid-job | automatic recovery requeues it after the lease window; check worker logs |
| Job `dead` | Infrastructure failure exhausted `max_attempts` | read `failure` field (code/message/attempts); fix the cause, re-enqueue with a new idempotency key |
| `429 rate_limited` bursts | Token bucket per credential exhausted | raise `MONEYPULATOR_RATE_LIMIT_*` or slow the client; respect `Retry-After` |
| SQLite `database is locked` in logs | Multiple writers on SQLite under heavy load | expected ceiling of the dev default; move to PostgreSQL |
| Market tool 503 `tool_unconfigured` | Provider not configured | see "Configuring Binance" above |
| Market tool 503 `provider_failure` | Upstream failing/rate-limiting | transient; circuit breaker recovers on success |
| Alert did not fire | Rule thresholds are strict comparisons; observation must exist first | fetch a quote first (alerts evaluate persisted observations) |

## Log format

One JSON line per event: `ts`, `level`, `logger`, `message`, plus
correlation (`request_id`/`trace_id`), agent/worker ids and redacted
extras. Sensitive keys are replaced with `[redacted]` - never log
credentials yourself.
