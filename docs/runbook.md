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

## AI providers and agent turns (Mission 04)

The platform routes AI through a free-model router with a hard
`free_tier` gate - paid models cannot be routed and no paid fallback
exists. The default roster contains the two models OBSERVED LIVE via
the environment's z-ai CLI (chat: glm-4-plus, vision: glm-5.3-flash).

- Health: GET /health/ready reports ai_providers
  (operational/degraded/unconfigured). A dead provider degrades AI
  turns honestly - it never takes the API down.
- Provenance: every AI turn persists provider/model, the routing
  decision with full fallback history, REAL usage tokens and the
  provider request id to ai_turns; users inspect their own via
  GET /api/v1/ai/turns.
- Adding models: point MONEYPULATOR_AI_ROSTER_FILE at a JSON roster
  with entries you have VERIFIED as free from primary sources. The
  router still refuses anything declared non-free.
- Rate limits: the z-ai service can return 429 under load; the
  platform classifies it as rate_limited and the router falls back to
  the next free model or fails honestly - never fabrication.
- Agent turns: POST /api/v1/ai/conversations/{id}/agent-turn (201)
  runs plan -> specialists -> tools -> evidence-aware answer with
  per-user concurrency limits (429 above the configured cap).
- Circuit breaker: consecutive model failures (threshold 3, see env
  table) open a per-model circuit for a bounded cooldown - rate-limited
  models get the longer observed backoff. Open circuits are skipped by
  routing; GET /api/v1/ai/models shows circuit_state, last_error_code
  and last_success_at per model.
- Active probes (recovery): POST /api/v1/ai/probe runs ONE minimal
  real request per provider, server-side cooldown-bounded (300s
  default) - within the window the cached result returns and NO quota
  is consumed. Probe success closes circuits, failures open them with
  classified codes.
- Stale roster: models not live-verified within the configured window
  show stale: true in the roster view - staleness never blocks routing,
  it flags verification debt.
- Capability negotiation: task kinds (planner, tool_calling, vision,
  long_context, document_synthesis) are negotiated BEFORE any provider
  call; unsatisfiable tasks fail fast with the typed
  ai_capability_unavailable error whose details carry the sanctioned
  fallback (local extraction / deterministic tools - never a paid
  model).

## File intake (Mission 04)

POST /api/v1/files (multipart) validates by magic-byte signature -
extensions are never trusted (text bytes named .png are rejected as a
disguise; PNG bytes named .txt are detected as PNG). Files live in
per-user directories under MONEYPULATOR_FILES_ROOT with a TTL
(default 24h, lazy purge). Extraction tools (file.pdf.extract,
file.document.extract, file.image.analyze, file.list) enforce
ownership and permissions; scanned PDFs are OCR'd (pypdfium2 +
tesseract) and explicitly marked ocr_used; image vision analysis uses
the free vision model with anti-hallucination prompting and disclosed
uncertainty when unavailable.

## Database concurrency: SQLite limits and the PostgreSQL path

SQLite (default) is single-writer: after the Mission 04 deadlock fix,
write transactions commit inside the route (before response send) and
all DB work runs in the threadpool, so correctness holds and health
never freezes - measured 32 concurrent writers completing in 0.30s.
Sustained multi-WORKER throughput is still bounded by that single
writer: for production multi-worker deployments point
MONEYPULATOR_DATABASE_URL at PostgreSQL. The full Alembic chain, the
mission queue's exactly-once claim (3 workers, 10/10 unique claims)
and concurrent cross-session writes are verified against real
PostgreSQL by tests/test_postgres.py (opt-in via
pip install pgserver "psycopg[binary]").

## Metrics and traces

GET /api/v1/metrics (TOOLS_READ) reports per-process structured
metrics: AI provider attempts/outcomes/latency per model, model
selections, tool executions/failures per tool, and (worker process)
queue depth by state + oldest queued job age (worker lag). Counts and
timings only - never user content, prompts or secrets. Trace
correlation: request_id/trace_id propagate through API -> agent turns
-> tool executions -> ai_turns -> events; agent-turn responses return
trace_ids[].

## Worker: executable vs DEPLOYED (honest operation boundary)

`moneypulator-worker` is the worker EXECUTABLE; nothing in this
repository deploys or supervises it. A worker that is not running
means queued jobs stay queued - and the API reports OBSERVABLE truth
in `GET /health/ready` (mission_queue detail): active leases with
unexpired `lease_expires_at`, the timestamp of the last completed job,
or "no worker activity observed" - never a deployment claim. Overnight
autonomy additionally requires a persistent deployment AND observed
heartbeats over that window; the health detail gives you the evidence
to check both. Overnight
autonomy requires a persistent deployment (systemd/supervisor/container
with restart policy) AND observed heartbeats: each held job shows
`leased_by` + `lease_expires_at`, and the worker's polls are visible
in its metrics (`worker.polls` gauge increments per cycle) and its
JSON logs. Example systemd unit (DOCUMENTED EXAMPLE - not a claim of
deployment):

    [Unit]
    Description=Moneypulator mission worker
    After=network.target
    [Service]
    ExecStart=/opt/moneypulator/.venv/bin/moneypulator-worker
    Environment=MONEYPULATOR_DATABASE_URL=postgresql://...
    Restart=always
    RestartSec=5
    [Install]
    WantedBy=multi-user.target

## Incident response quick reference

| Symptom | First response |
|---|---|
| Health freezes under load | confirm the M04 deadlock fix is deployed (sync routes + committing writes); tests/test_concurrency.py must pass |
| ai_provider_failure bursts | check ai_providers in /health/ready; provider may be rate-limiting or down - turns fail honestly |
| model circuit stuck open | GET /api/v1/ai/models shows circuit_state; wait out the cooldown or POST /api/v1/ai/probe?force=true to trial recovery now |
| `ai_capability_unavailable` on agent turns | no free model satisfies the task kind (e.g. long_context with unverified windows) - the typed error names the sanctioned local fallback |
| worker seems idle | check /api/v1/metrics worker gauges + job leased_by/lease_expires_at; a `queued` job with no lease means NO worker process is deployed - start one (see the systemd example) |
| Agent turns 429 for one user | per-user concurrency cap reached; finish in-flight turns first |
| File upload 422 signature mismatch | content does not match its declared type - by design |
| tool_budget_exhausted in answers | specialist exceeded its per-turn tool budget; the partial failure is already exposed in the response |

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
