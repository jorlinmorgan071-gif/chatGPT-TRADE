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
| Run a multi-step research mission | `POST /api/v1/missions` | `orchestrator:run` | Workflow `research_question` today: `{"question", "expressions": [str], "variables"?, "cross_check"?, "memory_query"?}`. Response carries per-task outcomes + `summary.answers` and `cross_check_conflicts`. |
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

### Market data — the provider seam

`tools/builtin/market_data.py` registers `market.quote` and
`market.candles` with `required_permissions = {market:read}` and an
honest status policy:

- No `MONEYPULATOR_MARKET_DATA_PROVIDER` / `…_API_KEY` ⇒ `unconfigured`
  (HTTP 503 `tool_unconfigured`). **Currently the default state.**
- Provider configured, no driver ⇒ `unavailable` (also 503).

**Your task:** implement the driver in that module (or replace the tools
with your own while keeping the names/permissions), translating provider
responses into the documented outputs:

```json
market.quote   {"instrument": "EURUSD"}
→ {"instrument": "EURUSD", "bid": 1.0842, "ask": 1.0844,
   "mid": 1.0843, "timestamp": "…Z", "provider": "…"}

market.candles {"instrument": "EURUSD", "timeframe": "1h", "limit": 100}
→ {"instrument": "…", "timeframe": "…", "candles": [
     {"opened_at": "…Z", "open": f, "high": f, "low": f, "close": f, "volume": f}]}
```

Rules: set `external=True` and a `timeout_seconds`; cache as needed but
**never return stale/fabricated data as fresh** — on provider failure
raise `AppError` (`provider_failure`) and let the registry record it;
persist observations you fetch into `market_observations` (provider,
instrument, timeframe, observed_at, payload) and emit
`MARKET_DATA_UPDATED` via the bus. Quote/candle timestamps must be
provider-truthful.

### Demo trading

Schema ready for you (see `docs/database-schema.md`): `demo_accounts`,
`orders`, `positions` (+ `missions` for trading missions). Event
contracts ready: `DEMO_ORDER_SUBMITTED`, `DEMO_ORDER_CONFIRMED`,
`RISK_LIMIT_REACHED` (emitting `RISK_LIMIT_REACHED` fans out a user
notification automatically).

Implement order flow as **tools** (e.g. `demo.order.submit`,
`demo.positions.list`) so every submission is permission-checked
(`demo:trade` — already in the default user role), recorded, evented and
auditable. Broker adapters belong behind a `Tool`/agent pair, exactly
like the market-data seam. **Real-money operations are forbidden in your
scope**: the `real:trade` permission is runtime-gated off by
configuration; do not build against it in this milestone.

**Dependencies:** provider/broker credentials via env (never in code);
HTTP client of your choice; the platform provides validation,
permissions, persistence, events, audit and notifications.

**Order lifecycle target:**

```
POST /api/v1/tools/demo.order.submit/invoke  (permission demo:trade)
  → tool validates → broker adapter submits → record order (status pending)
  → emit DEMO_ORDER_SUBMITTED → on confirmation: update row, emit
    DEMO_ORDER_CONFIRMED → position updated. All rows carry user_id +
    demo_account_id; cross-user access stays impossible.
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
