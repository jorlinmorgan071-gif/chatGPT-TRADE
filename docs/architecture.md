# Architecture Overview

Moneypulator's foundation is a modular monolith: one deployable process,
strictly separated modules, explicit dependency direction. Microservices are
deliberately avoided until real workload demands them (Mission 01 directive,
Part 9).

```
                    ┌───────────────────────────────────────────┐
                    │                 HTTP API                  │
                    │  (FastAPI, auth, rate limit, problem errs)│
                    └──────────────┬────────────────────────────┘
                                   │
      ┌──────────────┬─────────────┼──────────────┬─────────────┐
      ▼              ▼             ▼              ▼             ▼
┌───────────┐ ┌────────────┐ ┌───────────┐ ┌───────────┐ ┌────────────┐
│ Security  │ │   Memory   │ │Orchestration│ │  Agents   │ │  Tools     │
│ auth,     │ │conversations│ │ engine     │ │ registry  │ │ registry   │
│ sessions, │ │ messages,  │ │ workflows  │ │ lifecycle  │ │ built-ins  │
│ perms,    │ │ memories   │ │ missions   │ │ health     │ │            │
│ audit     │ │            │ │            │ │            │ │            │
└─────┬─────┘ └─────┬──────┘ └─────┬─────┘ └─────┬─────┘ └──────┬─────┘
      │             │              │              │             │
      ▼             ▼              ▼              ▼             ▼
┌─────────────────────────────────────────────────────────────────────┐
│      Events (bus, contracts, persistence, notification fan-out)     │
├─────────────────────────────────────────────────────────────────────┤
│      Data layer (SQLAlchemy models + Alembic migrations)            │
├─────────────────────────────────────────────────────────────────────┤
│      Config · Logging (JSON, redaction) · Errors · Observability    │
└─────────────────────────────────────────────────────────────────────┘
```

## Modules and responsibilities

| Module | Responsibility |
|---|---|
| `config` | Validated environment settings; security invariants (production secret required, real-trading acknowledgement gate). |
| `common` | Ids (`usr_...`, `trc_...`), UTC clock, hashing, secret redaction, URL masking. |
| `logging` | JSON lines to stdout; request/trace correlation via contextvars; sensitive keys redacted. |
| `errors` | Central `AppError` taxonomy with stable codes; every failure maps to one problem envelope. |
| `db` | 26-table schema covering identity, memory, orchestration, events, audit, notifications and the trading domain (incl. risk_limits, demo_missions, demo_mission_events, alert_rules from Eurelia's mission); SQLite hardened (WAL, FKs on, busy timeout). |
| `events` | Closed event-name catalogue (incl. MARKET_DATA_UPDATED, DEMO_ORDER_*, RISK_LIMIT_REACHED, ALERT_TRIGGERED), Pydantic-validated envelopes, in-process bus with subscriber isolation, transactional persistence, user notification fan-out. The `zhimski-quant` agent emits the catalogue's `ANALYSIS_COMPLETED` (producer `agent:zhimski-quant`) on analysis dispatches. |
| `market_data` (Eurelia) | Provider-independent spine: validated Quote/Candle contracts, health-tracked providers with circuit breaking, idempotent `market_observations` persistence with bounded retention; genuine Binance public provider (keyless). |
| `trading` | Zhimski quant engines (instruments/units/trade_math/stats/montecarlo/risk sizing, ta, strategy catalog, backtest with costs + walk-forward) and Eurelia's market/demo infrastructure: RiskGuardian (server-enforced limits, stop-based per-trade risk for strategy-sized orders, emergency stop), demo account ledgers, order lifecycle with idempotency keys and venue-confirmed reconciliation, the internal PAPER venue (deterministic SIMULATED fills priced from real observations, append-only paper_fills), mission ticks wired to Zhimski's real engine (idempotent per closed candle), the worker-scheduled mission runner (`trading/runner.py`), and observation-based alerts. |
| `security` | API keys and sessions (hash-only storage), fail-closed authentication, roles/permissions/scopes, independent-transaction audit trail, token-bucket rate limiting, bootstrap admin. |
| `memory` | User-isolated conversations, messages and long-term memories (inspect/correct/delete/export). |
| `tools` | Registry enforcing validation → permission → honest-status → timeout → recording; built-in deterministic tools. |
| `agents` | Capability-based registry, lifecycle (register/deregister/heartbeat), health degradation, deterministic built-in executors. |
| `orchestration` | Mission execution: validate → plan → parallel tasks → capability routing → aggregate with conflict detection → persist; per-task transactions. |
| `worker` (Mission 03) | Durable async mission queue + worker process: idempotent enqueue, exactly-once select-then-CAS claim, lease heartbeat, crash recovery of expired leases, bounded exponential backoff with a terminal dead-letter state; non-blocking `POST /api/v1/mission-jobs` with reliable polling; CLI `moneypulator-worker` with graceful shutdown. |
| `observability` | Honest component health: operational / degraded / unavailable / unconfigured / auth-failure / provider-failure / disabled. |
| `api` | HTTP surface: bearer auth, permission-enforced routes, request correlation, problem-envelope errors, graceful lifecycle. |

## Key design decisions

1. **Honesty over appearance.** Tools report real statuses; unconfigured
   market data refuses to serve (HTTP 503 `tool_unconfigured`); health
   distinguishes degraded from down; descriptor-only agents are never
   advertised as executable. No fabricated data anywhere.

2. **Isolation by construction.** Every user-owned row carries `user_id`;
   every memory/conversation query filters by the authenticated principal.
   Another user's resource is indistinguishable from a missing one (404).

3. **Transactional event writing.** Events join the transaction of the
   action they describe via the ambient-session binding
   (`events/ambient.py`). This gives exact atomicity (an event exists iff
   its action committed) and avoids SQLite write-lock deadlocks between
   connections. Security *denials* are the deliberate exception: they are
   persisted in an independent transaction so they survive the doomed
   request.

4. **Per-task transactions in the orchestrator.** Each mission task owns
   its session and commits its outcome, tool executions and events
   atomically. Concurrent tasks cannot corrupt shared state; a failed task
   can never fail the mission process.

5. **Deterministic built-ins, intelligent agents later.** Built-in agents
   (analyst, archivist) are honest deterministic executors around tested
   tools. The orchestration engine routes by capability, so future agents
   (Zhimski's quant intelligence, Eurelia's market infra) plug in without
   engine changes.

6. **Real trading is structurally off.** The `real:trade` permission
   exists but the runtime gate requires explicit configuration
   acknowledgement. Demo/market-read/real tiers are separate permissions.

## Request flow example

`POST /api/v1/missions` (workflow `research_question`):

1. Middleware assigns request id; rate limiter admits the caller.
2. Dependency resolves the principal (hashed credential lookup) and
   enforces `orchestrator:run`.
3. Engine validates input against the workflow's Pydantic model, persists
   a `missions` row, emits `MISSION_STARTED`.
4. Planner emits `TaskSpec`s; a bounded thread pool executes them in
   parallel, each with its own session: agent discovery by capability →
   round-robin pick → tool invocation (validated, permission-checked,
   recorded, events emitted) → task outcome committed.
5. Aggregator combines answers, runs cross-check conflict detection, and
   the mission state is finalized; `MISSION_COMPLETED` fans out a
   notification to the requesting user.
6. Response: full `MissionRecord` with per-task outcomes, timings and the
   trace id.

## What is intentionally NOT here (yet)

- LLM-backed conversational intelligence (AI Core integration point is the
  agent registry + tools).
- ~~Broker/market-data drivers~~ Market data IS here (keyless Binance
  public provider behind market.quote/candles/health/observations). The
  internal PAPER venue is here too (Mission 03):
  `MONEYPULATOR_DEMO_BROKER=paper-simulated` enables a genuine
  deterministic SIMULATED execution environment (labels everywhere;
  fills `paper_simulated_fill`, never broker-confirmed). EXTERNAL broker
  drivers are still not here: the provider-neutral `BrokerAdapter`
  contract exists, the external registry ships EMPTY, and any configured
  external name honestly reports `unavailable` (HFM/FxPro have no
  official public/demo REST API — prerequisite recorded in the
  integration guide).
- ~~Strategy engines for demo missions~~ Zhimski's versioned CATALOG and
  deterministic `evaluate_strategy` ARE wired into mission ticks; paper
  performance feeds `performance_metrics` through Zhimski's stats
  module (source `eurelia:paper`).
- Google OIDC login (`auth_identities` schema reserved; provider flow not
  implemented — honest status).
- WebSocket/streaming UI transport (market data is REST polling only —
  never called a stream).
