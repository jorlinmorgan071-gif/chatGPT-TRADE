# MORGÆN — Mission 10 §2 · Single-Backend Acceptance Matrix (authored BEFORE the candidate exists)

Branch `agent/morgaen-experience` · 2027-01-02 · Control boundary honoured: **no branch creation, merge, cherry-pick, rebase, force-push, deletion, or main modification.** This document defines what a unified candidate must satisfy; it performs none of the assembly. Owner approval for assembly has not been given and is not inferred.

Peer SHAs inspected (read-only, fresh fetch 2027-01-01T21:41:24Z; worktrees re-pinned for this enumeration):
Lin `1e135a708c8c31799a227fa91c8109446bdccc37` · Eurelia `60830a5c343294d631dfb8e30e2e1747ddd714e4` · Zhimski `a1c409e7253b0cb90c8942d2bbc60503553ca736` · main `667a7a53966e8aae8847cb0856a1cefedeec502e` (initial commit — **no authorised candidate exists**).

Every fact below was enumerated from the peers' live registries/config/source (not from reports): each backend was booted via `create_app(Settings(..., run_migrations=True))` and its tool registry, migration head and table set read back from the running app.

---

## A. Candidate identity prerequisites (the single-backend proof)

| # | Requirement | Verified by |
|---|---|---|
| A1 | ONE process serves every workflow below — no split API base URLs, no hidden second backend | E2E unified profile: single `E2E_BACKEND_DIR`, one spawned process, all journeys through it |
| A2 | ONE database (the candidate's `MONEYPULATOR_DATABASE_URL`); the run DB's `alembic_version` == the candidate worktree's head | E2E unified preflight (refuses otherwise, exit 2) |
| A3 | No browser-local substitute, no mock provider, no independently seeded test DB | E2E machine JSON classifies every step live / local-integration / simulated-paper / fixture / historical / unavailable |
| A4 | The frontend is relative-path-only (`/api/v1`, `/health`) behind a single proxy — no second base URL exists in the client, so any split is a backend-side defect | `frontend/vite.config.ts` (dev + preview proxy); `src/api/client.ts` |

## B. Required tool registry — the 70-tool union

**Shared core (47 tools, registered on all three builds; the candidate must register them once):**
`alerts.evaluate`, `alerts.rule.set`, `alerts.rules.list`, `backtest.run`, `demo.account.create`, `demo.account.list`, `demo.mission.cancel`, `demo.mission.create`, `demo.mission.get`, `demo.mission.list`, `demo.mission.pause`, `demo.mission.resume`, `demo.mission.tick`, `demo.order.cancel`, `demo.order.status`, `demo.order.submit`, `demo.orders.list`, `demo.positions.list`, `market.candles`, `market.health`, `market.observations`, `market.quote`, `math.evaluate`, `math.kelly`, `math.montecarlo`, `math.pips`, `math.stats`, `math.trade`, `memory.note`, `memory.recall`, `risk.emergency_stop`, `risk.limits.get`, `risk.limits.set`, `risk.sizing`, `strategy.evaluate`, `strategy.list`, `strategy.register`, `ta.atr`, `ta.bollinger`, `ta.ema`, `ta.fibonacci`, `ta.macd`, `ta.ohlcv`, `ta.rsi`, `ta.sma`, `ta.structure`, `time.now`.

**Lin-only (4 — file intake layer):** `file.list`, `file.pdf.extract`, `file.document.extract`, `file.image.analyze`.

**Eurelia-only (5 — streaming + paper runner):** `market.stream.subscribe`, `market.stream.unsubscribe`, `market.stream.status`, `demo.mission.start`, `demo.mission.performance`.

**Zhimski-only (14 — research/dataset/document stack):** `research.chart`, `research.strategies`, `research.strategy`, `dataset.csv`, `dataset.xlsx`, `documents.research`, `documents.verify`, `chart.parse`, `chart.analyze`, `forward.evaluate`, `forward.observe`, `forward.stats`, `forward.export`, `portfolio.analyze`.

No build registers the union (Lin 51, Eurelia 52, Zhimski 61 of 70) — this is blocker B0/B1 restated exactly. The candidate registry must contain **all 70** for the full journey set; anything absent is reported by the unified preflight with the exact missing list (refusal, exit 2), never as a skip-turned-pass.

## C. REST + SSE endpoint paths (the frontend's whole wire contract, single-root)

| Method + path | Serves | Currently on |
|---|---|---|
| `POST /api/v1/auth/sessions` · `GET /auth/whoami` · `GET/DELETE /auth/sessions[/{id}]` · `GET/DELETE /auth/api-keys[/{id}]` | session sign-in, isolation, key mgmt | all |
| `GET/POST /api/v1/conversations` · `GET /conversations/{id}` · `GET/POST /conversations/{id}/messages` | conversations, historical reload, evidence persistence | all |
| `GET /api/v1/ai/models` · `GET /ai/turns` · `POST /ai/conversations/{id}/agent-turn` | model roster (free-tier governance), provenance, specialist turns | Lin only |
| `POST/GET/DELETE /api/v1/files` | consented uploads (charts, PDFs, datasets) — mints `fil_…` ids | Lin only |
| `GET/POST/PATCH/DELETE /api/v1/memories[...]` · `GET /memories/export` | memory | all |
| `GET /api/v1/agents` · `GET /tools` · `POST /tools/{name}/invoke` | registry + every tool call above | all |
| `GET /api/v1/missions/workflows` · `POST/GET /missions[...]` · `GET/POST /mission-jobs[...]` | strategy_research mission, durable queue | all |
| `GET /api/v1/market/stream?instrument=…[&timeframe=…]` (**SSE**, schema v2; no `timeframe` ⇒ bookTicker quotes-only) | live quote + candle streams | Eurelia only |
| `GET /api/v1/notifications[...]` · `GET /health/ready` | telemetry, readiness | all |

## D. Provider / config variables (exact names)

**AI stack (Lin's module):** `MONEYPULATOR_AI_ENABLED`, `MONEYPULATOR_AI_ROSTER_FILE`, `MONEYPULATOR_AI_OPENAI_COMPAT_BASE_URL` / `_API_KEY` (free-model-only routing; no paid fallback exists in code), `MONEYPULATOR_AI_PROBE_COOLDOWN_SECONDS`, roster-governance settings (`AI_CIRCUIT_*`, `AI_RATE_LIMIT_COOLDOWN_SECONDS`, `AI_ROSTER_STALE_DAYS`).
**Market data (all builds; provider-gated):** `MONEYPULATOR_MARKET_DATA_PROVIDER`, `MONEYPULATOR_MARKET_DATA_API_KEY`, `MONEYPULATOR_MARKET_DATA_BASE_URL` (mirror/proxy override — Binance REST is IP-banned from this sandbox; SSE is not), `MONEYPULATOR_MARKET_DATA_FAILOVER_PROVIDERS` (Eurelia's module).
**OANDA (Eurelia's module):** `MONEYPULATOR_OANDA_ACCOUNT_ID` + the market-data API key — practice, unverified, read-only; the UI must never label it generic "live Forex".
**Demo venue (paper only):** `MONEYPULATOR_DEMO_BROKER` (the paper-simulated adapter) + `MONEYPULATOR_DEMO_BROKER_API_KEY` / `_API_SECRET`. Real trading stays hard-off: `MONEYPULATOR_REAL_TRADING_ENABLED=false` (ack-string invariant enforced in Settings).
**Security:** `MONEYPULATOR_SECRET_KEY`, `MONEYPULATOR_ENVIRONMENT`, `MONEYPULATOR_DATABASE_URL`, files root/limits (`files_root`, 10 MiB / 200 pages / 24 h TTL).

## E. Worker environment variables

The mission worker is a **second process on the same DB**; without the same provider config it pauses market-data missions with the platform's honest `market data is unconfigured` (root-caused in M09 from a kept run DB). The candidate's worker env must carry: `MONEYPULATOR_MARKET_DATA_PROVIDER` + `_BASE_URL` + `_API_KEY`, `MONEYPULATOR_DEMO_BROKER(+_API_KEY/_API_SECRET)`, `MONEYPULATOR_DATABASE_URL`, `MONEYPULATOR_SECRET_KEY`. The UI's Start (worker) control is probe-gated on `demo.mission.start` being registered — it appears only when the backend actually supports the real worker.

## F. Database tables (32-table union)

Shared core (26 tables + `alembic_version`, present on all builds): `agents`, `alert_rules`, `api_keys`, `audit_events`, `auth_identities`, `conversations`, `demo_accounts`, `demo_mission_events`, `demo_missions`, `events`, `journal_entries`, `market_observations`, `memories`, `messages`, `mission_jobs`, `mission_tasks`, `missions`, `notifications`, `orders`, `performance_metrics`, `positions`, `risk_limits`, `sessions`, `strategies`, `tool_executions`, `users`.
Owner deltas: **Lin** `stored_files` (+`ai_turns` — AI provenance); **Eurelia** `paper_fills` (the paper-simulated venue's fill ledger); **Zhimski** `forward_decisions`, `forward_evaluations`.
The candidate must hold all 32 in ONE database. (Noted: Eurelia's and Zhimski's builds currently lack `stored_files` even though Zhimski's tools consume `file_id`s — see §H.)

## G. Migration revisions (the exact collision)

All three chains share the trunk `7ea7be7dc5ee → fdd0a4f2b791 → 1c9198287f6e → f9897e0e42ab`, then diverge:

| Branch | Additional revisions | Head |
|---|---|---|
| Lin `1e135a7` | `ffc887dbbea6` → `a7c94e2bd301` (widen `stored_files.mime_type`) | `a7c94e2bd301` |
| Eurelia `60830a5` | `be943b9f6cd8` → `a1f2c4d7e8b9` → `b2d3e4f5a6c7` (streaming/paper tables incl. `paper_fills`) | `b2d3e4f5a6c7` |
| Zhimski `a1c409e` | `55a0b68f279a` (forward tables) | `55a0b68f279a` |

**Three divergent heads = the blocking collision.** A candidate needs ONE linear head covering all 11 post-trunk revisions (2 + 3 + 1 + the shared 5-trunk); that reconciliation is assembly work only the owner can authorise. The unified preflight verifies the run DB's `alembic_version` equals the candidate worktree's head — a DB stamped with any single peer's head today would be missing the other two peers' tables.

## H. Cross-peer dependencies (must hold in the single backend)

1. **Zhimski's tools consume Lin's file ids**: `research.chart`, `dataset.csv`, `dataset.xlsx`, `documents.research` take `file_id` values minted by Lin's `POST /api/v1/files` and resolve them against the `stored_files` store (his source: "stored chart image (Lin's secure file intake, by `file_id`)", error `file not found: {file_id}`) — the candidate needs Lin's routes + table + `file.*` tools for any dataset/document/chart journey.
2. **Eurelia's `demo.mission.start` schedules into Lin's durable queue**: her runner writes `mission_jobs` rows (`MISSION_TICK_WORKFLOW`) consumed by the worker process — the candidate needs the queue table, the worker, and its env (§E).
3. **`paper_fills` belongs to Eurelia's paper-simulated venue**: orders submitted by the shared `demo.order.submit` on the candidate must route to that adapter when `MONEYPULATOR_DEMO_BROKER=paper-simulated`; without a broker config the tool stays honestly unconfigured (all builds already agree on this gate).
4. **Evidence key naming is deliberately NOT unified**: Lin's specialists emit `observed_facts` / `deterministic_calculations` (persisted as `metadata.specialist_evidence`); Zhimski's research/chart evidence uses `observed_facts` / `calculations`. The frontend renders both verbatim — the candidate must preserve both spellings; aliasing either would falsify the wire contract the E2E asserts.

## I. Expected capability states (honest unavailable semantics — never faked)

| Capability | State when prerequisite missing | Exact prerequisite |
|---|---|---|
| `market.quote` / `market.candles` / SSE | `unconfigured` | `MONEYPULATOR_MARKET_DATA_PROVIDER` (+key) |
| `demo.order.*` execution | honest unconfigured refusal | `MONEYPULATOR_DEMO_BROKER` adapter + credentials (paper-simulated in acceptance runs) |
| `file.image.analyze` / `research.chart` vision | consent-gated + vision-capable roster entry | explicit vision consent + roster vision model |
| AI turns | `rate_limited` envelope naming the free models; composer released after bounded cancel | z-ai free roster reachable (no paid fallback exists) |
| OANDA | practice · unverified · read-only | `MONEYPULATOR_OANDA_ACCOUNT_ID` — labels must say exactly this |
| `demo.mission.start` (UI) | button hidden (tool absent) | tool registered = worker queue supported |
| Watchlists | browser-local, labelled | no server API exists (R1 to Lin) |
| Specialist answer history | summary-only note | per-answer persistence not built (R2) |

## J. Acceptance procedure (one command, twice, on the exact final tree)

`E2E_PROFILE=unified E2E_BACKEND_DIR=<candidate> E2E_PYTHON=<candidate>/.venv/bin/python E2E_CANDIDATE_SHA=<full-sha> node e2e/smoke.mjs`

Refuses (exit 2) with the machine-readable report until every row above holds; then runs the complete journey set (sign-in + isolation, AI specialist turns with wire-level evidence checks, historical reload, consented chart upload → chart research, PDF-anchored Q&A, CSV/XLSX import, strategy research incl. unavailable cost metrics, quote-SSE and candle-SSE separately, paper mission create → start(worker) → tick → WAIT → emergency-stop halt → clear → resume → duplicate/idempotency → pause/cancel → restart recovery, cancellation recovery, stale-data negative, cross-user tenancy negative). Two consecutive green runs = acceptance. Branch-local supplemental runs against single peers remain labelled SUPPLEMENTAL and are never integrated proof.

## K. Explicit owner decisions required before assembly

1. Authorise the candidate branch + the merge/reconciliation of the three alembic heads (§G) with an exact operation sequence naming the frozen SHAs — per the directive, this packet does not authorise it.
2. Confirm the evidence-key non-aliasing (§H.4) as the intended contract (or mandate an alias — a wire change the E2E and UI would then re-bind to).
3. R8 (carried): type `SpecialistOut.evidence` at the API boundary so §H.4 becomes machine-verifiable pre-journey.
4. Decide the demo-broker configuration for acceptance runs (recommendation: `paper-simulated`, as used by all M09/M10 supplemental evidence).
