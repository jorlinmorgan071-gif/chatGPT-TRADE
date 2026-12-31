# Integration Guide for Feature Agents

This is the binding contract between the platform foundation (this repo,
branch `agent/lin-platform`) and the three feature agents. Everything
described here is **implemented and tested**; the endpoints, schemas,
permissions and error shapes are stable within `/api/v1`.

Shared conventions (read first):

- [API conventions](api-conventions.md) — auth, envelopes, rate limits.
- [Error handling](error-handling.md) — the single problem envelope.
- [Tool contract](tool-contract.md) and
  [agent contract](agent-contract.md).

General error schema (applies to every endpoint below):

```json
{"error": {"code": "<stable code>", "message": "…", "details": {…}, "trace_id": "req_…"}}
```

---

## Agent Zhimski — quantitative & trading intelligence

**You build:** mathematical/technical-analysis computation, strategy
registration and evaluation, backtesting, evidence records, risk
calculations. **You do not build:** market-data fetching (Eurelia), UI
(MORGÆN), or your own persistence for strategies/backtests (use the
platform schema).

### Path A (recommended): register tools + agents in-process

**DELIVERED on branch `agent/zhimski-intelligence`** — 19 trading tools
(`math.*`, `ta.*`, `strategy.*`, `backtest.run`, `risk.sizing`), the
`zhimski-quant` agent (capabilities `strategy` + `backtesting`) and the
`strategy_research` workflow. Full contract: `docs/trading-intelligence.md`.

1. Implement each capability as a `Tool[YourInputModel]` (see
   `docs/tool-contract.md` for the full pipeline the registry enforces).
   Suggested names: `ta.rsi`, `ta.macd`, `ta.atr`, `strategy.register`,
   `strategy.evaluate`, `backtest.run`, `risk.sizing`.
2. Register an agent with capabilities
   `[AgentCapability.STRATEGY, AgentCapability.BACKTESTING]` whose client
   dispatches task inputs to those tools.
3. Extend the orchestration engine's `WORKFLOWS` with quant workflows
   (e.g. `strategy_research`) — the engine is workflow-agnostic.

### Path B: consume the API remotely

| Need | Endpoint | Permission | Notes |
|---|---|---|---|
| Evaluate expressions deterministically | `POST /api/v1/tools/math.evaluate/invoke` | `tools:invoke` | Input `{"expression": str, "variables": {str: float}}` → `{"value": float}`. Safe evaluator; supports `sqrt/ln/log/exp/min/max/pow/…`, constants `pi/e/tau`. Use it for risk arithmetic instead of shipping a parser. |
| Persist a strategy | `strategies` table (write via a registered tool you implement, e.g. `strategy.register`) | `demo:trade` tier | Fields: `name`, `kind`, `parameters` JSON, `status` draft/active/archived, `evidence` JSON. |
| Record backtest evidence | `evidence` JSON on `strategies` rows + `tool_executions` (automatic) | — | Every tool call is recorded with trace/mission ids — cite those ids in evidence records. |
| Run a multi-step research mission | `POST /api/v1/missions` (synchronous) or `POST /api/v1/mission-jobs` (async, 202 + polling) | `orchestrator:run` | Workflow `research_question` today: `{"question", "expressions": [str], "variables"?, "cross_check"?, "memory_query"?}`. Response carries per-task outcomes + `summary.answers` and `cross_check_conflicts`. |
| Long-term research memory | `POST /api/v1/tools/memory.note/invoke` / `memory.recall` | `memory:write` / `memory:read` | User-scoped by the platform — you never see another user's memories. |

**Expected behaviour:** tools must be deterministic and honest —
`status()` returns `operational` only when the computation truly works;
raise `InvalidInputError` (422) for bad series/parameters, never return
fabricated numbers. Long computations: set `timeout_seconds` and stay
inside it (the registry records `timed_out`).

**Dependencies:** none external. Everything you need (validation,
permissions, recording, events, persistence) is provided by the registry
pipeline.

**Example — register a strategy tool result via mission:**

```json
POST /api/v1/missions
{"workflow": "research_question",
 "input": {"question": "EMA20/50 spread on EURUSD daily",
           "expressions": ["(ema20 - ema50) / atr14 * risk_pct"],
           "variables": {"ema20": 1.0842, "ema50": 1.0791, "atr14": 0.0034, "risk_pct": 0.01}}}
→ 200 {"status": "succeeded",
       "summary": {"answers": {"(ema20 - ema50) / atr14 * risk_pct": 0.15}, …}}
```

---

## Agent MORGÆN — frontend & user experience

**You build:** desktop, web and Android clients. **You do not build:**
your own auth store, your own memory store, or direct DB access — the API
is the only contract.

### Authentication & identity

| Step | Call | Notes |
|---|---|---|
| Bootstrap (dev/admin) | `MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN` env | Server ensures the admin token works. |
| Create user | `POST /api/v1/users` `{"username", "role", "display_name"?}` | `admin:users`. |
| Mint API key | `POST /api/v1/auth/api-keys` `{"user_id", "label", "scopes"?}` | `admin:users`. **Token shown once** — store it client-side encrypted. |
| Login (interactive) | `POST /api/v1/auth/sessions` (bearer = api key) → `{"session_id", "token", "expires_at"}` | Use the `mps_…` token as the browser/app credential. |
| Logout | `DELETE /api/v1/auth/sessions/{id}` | Immediate revocation. |
| Who am I | `GET /api/v1/auth/whoami` → user, role, permissions, via | Cheap call for session hydration. |

Google sign-in: the platform reserves `auth_identities` for it; until the
OIDC flow ships, **do not fake a Google button** — ship key/session auth.

### Conversations, memory & notifications

| Need | Endpoint |
|---|---|
| Chat threads | `POST /api/v1/conversations` `{"title"}` · `GET /api/v1/conversations` · `GET /conversations/{id}` |
| Messages | `POST /conversations/{id}/messages` `{"role": "user|assistant|system|tool", "content", "metadata"?}` · `GET …/messages` (chronological) |
| Long-term memory UI | `GET /api/v1/memories?q=&kind=&tag=` · `POST /memories` · `PATCH /memories/{id}` (correction) · `DELETE /memories/{id}` · `GET /memories/export` (user data portability) |
| Notifications | `GET /api/v1/notifications` (own only) · `POST /notifications/{id}/read` — created automatically on mission completion / risk limit |
| Mission status & history | `GET /api/v1/missions` · `GET /missions/{id}` → tasks with statuses, agents, durations, errors |

**Agent activity / tool status for your activity feed:** poll
`GET /api/v1/agents` (statuses, execution/failure counters) and
`GET /api/v1/tools` (honest operational/unconfigured states). Render
`unconfigured` truthfully ("Market data not connected") — never as
"working".

**Error handling for UI:** map `error.code` → user message; show
`trace_id` on unexpected errors for support; treat `404` on resources as
"not yours or not there" identically. Respect `429` + `Retry-After`.

**Trading reports:** performance data lands via Zhimski/Eurelia tools;
read it through the API (performance endpoints will be added with their
missions — the schema `performance_metrics`/`journal_entries` is ready).

**Dependencies:** HTTP + JSON; bearer token storage; no SDK required.
OpenAPI schema at `/openapi.json` (generate clients from it).

---

## Agent Eurelia — market infrastructure & demo trading

**You build:** market-data providers, broker adapters (demo accounts),
order/position lifecycle, trading missions. **You do not build:** your
own storage (schema is ready), permissions model, or event plumbing.

### Market data — implemented (Eurelia; Missions 02–04)

Two genuine keyless providers ship (capability matrix:
`docs/market-data-providers.md`): **`binance`** (crypto spot REST, live
quality) and **`frankfurter`** (official ECB-blended FX reference rates —
majors/minors/crosses and XAU/XAG; daily; quality `delayed`, declared
`reference_rate` with bid==ask==mid; per the provider's own FAQ these are
reference middle rates, not live-trading prices). FX paper practice on
frankfurter runs at 1d cadence; intraday market orders on reference data
are refused by the risk guardian's freshness gate by design.

`tools/builtin/market_data.py` + the `market_data/` package implement the
seam for real. `market.quote`, `market.candles`, `market.health` and
`market.observations` are live tools with `required_permissions =
{market:read}` and an honest status policy:

- No `MONEYPULATOR_MARKET_DATA_PROVIDER` ⇒ `unconfigured`
  (HTTP 503 `tool_unconfigured`). **Default state.**
- Provider name with a driver but lacking a required key ⇒ `unconfigured`;
  unknown provider name ⇒ `unavailable`; repeated provider failures ⇒
  `degraded` (circuit breaker, fast-fail, no fake data).
- **`binance` works today, keyless** (public spot REST: time,
  bookTicker, klines only). Every quote/candle is validated, persisted
  (idempotent, bounded retention) and emits `MARKET_DATA_UPDATED`.
  Timestamps are provider-truthful; the developing candle is explicitly
  `complete=false`; transport is REST polling — never called a stream.

Documented outputs (stable):

```json
market.quote   {"instrument": "EURUSD"}
→ {"instrument": "EURUSD", "bid": 1.0842, "ask": 1.0844,
   "mid": 1.0843, "timestamp": "…Z", "provider": "…"}

market.candles {"instrument": "EURUSD", "timeframe": "1h", "limit": 100}
→ {"instrument": "…", "timeframe": "…", "candles": [
     {"opened_at": "…Z", "open": f, "high": f, "low": f, "close": f, "volume": f}]}
```

Rules honoured by the implementation: `external=True` and
`timeout_seconds` are set; stale/malformed/crossed observations are
rejected as `provider_failure` (503) and recorded by the registry;
fetched observations persist into `market_observations` idempotently with
bounded retention, and `MARKET_DATA_UPDATED` is emitted on the bus with
actor/correlation scoping. Quote/candle timestamps are provider-truthful.

### Demo trading

Schema ready for you (see `docs/database-schema.md`): `demo_accounts`,
`orders`, `positions` (+ `missions` for trading missions). Event
contracts ready: `DEMO_ORDER_SUBMITTED`, `DEMO_ORDER_CONFIRMED`,
`RISK_LIMIT_REACHED` (emitting `RISK_LIMIT_REACHED` fans out a user
notification automatically).

Implemented as tools: `demo.order.submit` / `.status` / `.cancel`,
`demo.orders.list`, `demo.positions.list`, `demo.account.create/.list`,
`risk.limits.get/.set`, `risk.emergency_stop` (all `demo:trade`;
recorded, evented, auditable). Risk limits are per-user by construction
(one row per user) and every change is VERSIONED: `risk.limits.set`
returns the exact before/after (`change` block) and writes an
`audit_events` row (`risk.limits.set` with before/after + changed
fields); emergency stop set/clear are audited the same way. Every submission passes the SERVER-SIDE
RiskGuardian immediately before routing (per-trade risk — stop-based for
strategy-sized orders, position value, aggregate exposure, open
positions, daily loss, drawdown, frequency, allowed instruments,
stale-data/provider-health refusal, emergency stop); denials return
`409 risk_limit_reached` and emit `RISK_LIMIT_REACHED` + a user
notification. Orders carry idempotency keys (duplicate submissions return
the original order); venue-confirmed reconciliation — never the
submission response — moves positions, costs and balances.

**Mission 03 — the internal PAPER venue.** Set
`MONEYPULATOR_DEMO_BROKER=paper-simulated` for Eurelia's first-party
deterministic simulator (NOT an external broker, NOT a test double):
fills are priced from REAL persisted observations (fresh quote mid, else
the latest closed candle close; stale/missing data rejects the order with
the precise reason), fill assumptions (spread, slippage, commission,
deterministic_immediate latency policy, session rule, versioned fill
model — `MONEYPULATOR_PAPER_*`) are persisted with EVERY fill for
reproducibility, fills land in the append-only `paper_fills` table and
apply to the side-aware position ledger exactly once (realised P&L with
instrument-spec conversion, position flips, commission debits). Every
account/order/fill/event/view is labelled SIMULATED; fill status is the
distinct `paper_simulated_fill` — never "broker-confirmed". The EXTERNAL
`BROKER_ADAPTERS` registry stays separate and EMPTY; the broker
research was RE-VERIFIED from official primary sources on 2026-12-31
(see `docs/broker-research.md`): HFM and FxPro document no first-party
public REST API (MT terminals / cTrader Automate only), OANDA's REST-v20
has a genuine practice environment and is the recommended first verified
target should demo execution move beyond the internal simulator, IBKR
has official TWS/Web/FIX APIs — each entry records its exact
credential prerequisites. The Binance market-data driver remains read-only
and is never used as a broker. **Real-money operations are forbidden in
this scope**: the `real:trade` permission is runtime-gated off by
configuration; do not build against it in this milestone.

**Missions (Mission 03 — real strategy execution).** Missions reference
Zhimski's versioned CATALOG kinds (unknown kinds are rejected at
creation) with validated configs (instrument, timeframe, candle window,
risk_pct, InstrumentSpec, optional cadence/session-hours/stop_at/
max_runtime). `demo.mission.tick` runs the honest pipeline end-to-end:
fresh provider candles (developing candle excluded) →
`evaluate_strategy` → Zhimski stop-based sizing → RiskGuardian →
SIMULATED paper order → journal; ticks are IDEMPOTENT per closed candle;
WAIT creates no order; engine/provider failures pause the mission with
the precise error. `demo.mission.start` schedules ticks on Lin's
durable worker queue (`demo_mission_tick` workflow via the mission-runner
agent): one queued job per running mission, data-driven cadence,
stop_at/max_runtime, emergency-stop halt, honest overdue reporting —
prerequisites (worker process, provider, account, no halt) are stated,
and no in-process scheduler or overnight autonomy is ever claimed.
`demo.mission.performance` reports SIMULATED performance (realised/
unrealised P&L, equity curve, drawdown, costs, WAIT count, rejection
reasons) computed with Zhimski's deterministic stats and persisted to
`performance_metrics` (source `eurelia:paper`).

**Dependencies:** provider/broker credentials via env (never in code);
HTTP client of your choice; the platform provides validation,
permissions, persistence, events, audit and notifications.

**Order lifecycle (implemented):**

```
POST /api/v1/tools/demo.order.submit/invoke  (permission demo:trade)
  → validate input → idempotency-key dedup → RiskGuardian (server-side)
  → broker adapter submits → order row SUBMITTED (+ broker id)
  → emit DEMO_ORDER_SUBMITTED
demo.order.status → broker-confirmed status/fills reconciled (idempotent)
  → on fill: emit DEMO_ORDER_CONFIRMED, position upserted, costs debited
All rows carry user_id + demo_account_id; cross-user access stays
impossible. Missions: demo.mission.create/get/list/pause/resume/cancel/
tick (tick-driven only; strategy engine seam awaits Zhimski — missions
honestly stay paused without one). Alerts: alerts.rule.set/rules.list/
evaluate evaluate persisted observations only; triggers emit
ALERT_TRIGGERED + notification with cooldown dedup.
```

---

## Mutual rules for all three agents

1. **Branch discipline:** work only on your assigned branch; never merge
   to `main`; the lead architect integrates.
2. **Contracts before code:** propose schema/endpoint additions as PRs
   against the docs in this folder first.
3. **Honesty:** never fabricate data, never advertise unavailable
   features, never fake success responses. The tests enforce this for
   the foundation; keep it enforced for your parts.
4. **No secrets in code/logs/commits.** Use env vars; the logger redacts
   sensitive keys, but do not rely on redaction alone.
5. **Keep the checks green:** `ruff check src tests alembic`, `mypy`,
   `pytest` must pass with your changes; add tests for every feature.
6. **User isolation is absolute:** identity comes from the authenticated
   principal (`ToolContext.user_id`), never from request payloads.
