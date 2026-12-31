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

### Market data — implemented (Eurelia, Mission 02)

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
recorded, evented, auditable). Every submission passes the SERVER-SIDE
RiskGuardian immediately before routing (per-trade risk, position value,
aggregate exposure, open positions, daily loss, drawdown, frequency,
allowed instruments, stale-data/provider-health refusal, emergency
stop); denials return `409 risk_limit_reached` and emit
`RISK_LIMIT_REACHED` + a user notification. Orders carry idempotency keys
(duplicate submissions return the original order); broker-confirmed
reconciliation — never the submission response — moves positions, costs
and balances. The provider-neutral `BrokerAdapter` contract exists in
`trading/broker.py`; **no demo-broker driver ships yet**, so order tools
honestly report `unconfigured` and refuse to trade (no simulated broker,
no fake fills). Register a real demo adapter + credentials there to light
them up. **Real-money operations are forbidden in this scope**: the
`real:trade` permission is runtime-gated off by configuration; do not
build against it in this milestone.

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

## AI core and file tools (Mission 04 additions)

Free-model routing (all agents): route inference through the
AIService contract - never paid APIs. Capabilities are requested per
call (reasoning, tool_calling, vision); the router selects eligible
FREE models by capability, verified context fit and health, with
deterministic fallback among free models only. Roster additions go
through MONEYPULATOR_AI_ROSTER_FILE with primary-source provenance.
Every call persists provenance (provider/model, routing attempts,
usage) to ai_turns - read via GET /api/v1/ai/turns.

Agent runtime: specialist roles live in
src/moneypulator/agents/ai_runtime.py (SPECIALIST_ROLES). Extend a
role for your scope with a charter (anti-hallucination rules
mandatory) and a tool allowlist - model tool calls execute ONLY
through ToolRegistry, so permissions, audit and events are enforced
automatically. Consume turns via
POST /api/v1/ai/conversations/{id}/agent-turn (201): the response
carries per-specialist answers, tool-call evidence, disagreement notes
and partial failures - render them honestly.

File intelligence: upload via POST /api/v1/files, then extract via
the file.* tools (PDF incl. scanned-page OCR, DOCX/XLSX/CSV/TXT,
image analysis with OCR + optional free vision). All outputs carry
source anchors (page/line/sheet/row) - cite them in agent answers.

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
