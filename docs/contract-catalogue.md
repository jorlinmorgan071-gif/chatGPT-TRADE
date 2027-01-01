# Canonical API & Tool Contract Catalogue

**Owner of this catalogue:** Lin (`agent/lin-platform`)
**Machine-readable artifacts (guarded against drift by
`tests/test_integration_contracts.py`):** `docs/schemas/openapi-v1.json`
(36 HTTP paths) · `docs/schemas/tools-v1.json` (51 tools) — regenerate
with `python scripts/export_contracts.py`.
**Version:** v1.1 (additive on the Mission 03 checkpoint surface; the one
documented behavior change is `file.image.analyze.vision` defaulting to
`false` — explicit consent for external-model routing).
**Verified:** 2027-01-01 against live source on `agent/lin-platform`;
peer contracts verified READ-ONLY from source at the exact SHAs below.

## Conventions

- **Auth:** bearer token (session or API key). `POST /auth/sessions`
  exchanges an API key for a session token — that route IS the
  authentication step; every other route requires a valid principal.
- **Error envelope (all failures):**
  `{"error": {"code", "message", "details"?, "trace_id"}}` with
  HTTP 400/401/403/404/409/422/429/503. Codes are stable strings
  (`unauthenticated`, `forbidden`, `not_found`, `validation_failed`,
  `conflict`, `rate_limited`, `tool_unconfigured`,
  `tool_execution_failed`, `provider_failure`, `risk_limit_reached`,
  `unavailable`, `ai_*`).
- **Tool invocation:** all tools go through the ToolRegistry —
  schema validation → permission check → execution → durable
  `tool_executions` trace row + events; denials leave independent
  `audit_events` rows. Model-generated calls in agent turns use the
  same path (no bypass exists).
- **Version policy:** additive changes never break consumers;
  removals require a deprecated release + changelog + frontend note.

## 1. Platform contracts (owner: Lin, `agent/lin-platform`)

| # | Contract | Method & route / tool | Auth scope | Request → Response | Error semantics | Version |
|---|---|---|---|---|---|---|
| 1 | **AI agent turn** | `POST /api/v1/ai/conversations/{id}/agent-turn` | `conversations:write` | `{message(1..20000)}` → 201 `AgentTurnResponse{conversation_id, response, planner_reasoning, roles_used[], specialists[{role_id, status, answer, tool_calls[], error_code?, error_message?, model_id?, provider?, evidence?}], disagreement[], partial_failures[], trace_ids[], assistant_message_id, risk_veto?}` — **`evidence` is STRICTLY TYPED (v1.2, R8): `SpecialistEvidence{observed_facts[], deterministic_calculations[], interpretations[], hypotheses[], missing_inputs[], tool_references[], quality(tool_backed\|partial\|unstructured), veto?, veto_reason}` — unknown keys REJECTED (`extra=forbid`; Zhimski's native `calculations` never crosses this boundary — it is translated only by `moneypulator.integration.zhimski_evidence`, the clearly named adapter implementing Zhimski's producer-side spec `evidence-adapter/1.0` (`docs/evidence-adapter-spec.md` at his tip), never a global alias). Machine-verifiable pre-journey via `docs/schemas/openapi-v1.json`** | 404 other user's conversation; 422 invalid message; 429 per-user concurrency; 503 `ai_*` (typed, details carry routing attempts / negotiation) | v1.2 (strict evidence schema, Mission 10 R8) — **consumed by MORGÆN @ `f0840c3`** |
| 2 | **Conversation history** | `POST/GET /api/v1/conversations`; `GET/POST /api/v1/conversations/{id}/messages` | `conversations:read` / `conversations:write` | `{title}` → `Conversation`; message `{role, content(1..50000)}` → `Message` (assistant messages persist roles/evidence/veto metadata). **v1.2 (R8): client POSTed metadata carrying platform provenance keys (`specialist_evidence`, `roles_used`, `planner_reasoning`, `disagreement`, `partial_failures`, `trace_ids`, `risk_veto`) is rejected 422 (forgery protection); on read, a malformed persisted evidence row fails with the typed `evidence_schema_violation` error naming the role and field — never silently passed through** | 404 not owned; 422 invalid (incl. reserved metadata keys); 500 `evidence_schema_violation` (persisted-integrity) | v1.2 |
| 3 | **Model roster (governance)** | `GET /api/v1/ai/models` | `tools:read` | per model: `model_id, provider, kind, capabilities[], free_tier, context_limit_tokens, source, notes, verified_at, observed_quota, stale, provider_status, circuit_state, last_error_code, last_success_at, routing_eligible` | — (always 200; states are data, not errors) | v1.1 |
| 4 | **Provider probe** | `POST /api/v1/ai/probe?force=` | `tools:invoke` | → `{providers{kind: {status, error_code?, latency_ms, bounded?}}, note}` — cooldown-bounded (300 s), one minimal real request per provider | 503 propagated only on hard provider failure; cooldown results are cached data | v1.1 |
| 5 | **AI provenance** | `GET /api/v1/ai/turns?conversation_id=&limit=&offset=` | `tools:read` | caller-scoped turn history (provider, model, routing JSON, real usage tokens, request id, latency, status) | — | v1.1 — **consumed by MORGÆN** |
| 6 | **Agent activity** | `GET/POST/DELETE /api/v1/agents`, `POST /api/v1/agents/{id}/heartbeat` | `agents:read` / `agents:write` | `AgentStatus[]` / register → 201, deregister → 204, heartbeat → 204 | 404 unknown agent; 403 without `agents:write` | v1 |
| 7 | **Mission timeline** | `GET /api/v1/missions/workflows`; `POST /api/v1/missions`; `GET /api/v1/missions[/{id}]` | `orchestrator:run` | `{workflow, input}` → `MissionOut` incl. `tasks[]` (task_key, status, assigned_agent, duration_ms, error) — the surface MORGÆN's AgentTimeline renders | 422 invalid input; 404 other user's mission | v1 |
| 8 | **Tool invocation & traces** | `GET /api/v1/tools`; `POST /api/v1/tools/{name}/invoke` | `tools:read` / `tools:invoke` (+ per-tool tiers below) | `{input}` → `{tool, status, output}`; durable trace in `tool_executions` (input/output/error/trace_id/principal) + `GET /api/v1/events` (`events:read`) + audit (`admin:audit`) | 404 unknown tool; 403 `forbidden` (audit row); 422 schema; 503 `tool_unconfigured` / `provider_failure` | v1 |
| 9 | **File intake** | `POST /api/v1/files` (multipart); `GET /api/v1/files`; `DELETE /api/v1/files/{id}` | `files:write` / `files:read` | signature-validated upload (magic bytes; bomb caps 512 members / 64 MiB / 200:1) → 201 `{file_id, name, mime_type, size_bytes, sha256, expires_at}`; TTL purge (24 h) + explicit DELETE → 204, bytes gone | 413/422 oversize or signature mismatch (`FILE_INTAKE_REJECTED` audited); 404 other user's file | v1.1 |
| 10 | **File extraction tools** | `file.pdf.extract`, `file.document.extract`, `file.image.analyze`, `file.list` | `tools:invoke` + `files:read` | PDF → page anchors + per-page `ocr_used` + `ocr_available`; DOCX/XLSX/CSV/TXT → paragraph/sheet/row/line anchors; image → facts + verbatim OCR + optional vision (`vision=false` default, explicit consent) + `routing_disclosure` | 404 not owned; 422 corrupt/encrypted/oversized pages; honest unavailable states | v1.1 (consent default) |
| 11 | **Memory** | `GET/POST /api/v1/memories`, `GET /memories/export`, `PATCH/DELETE /api/v1/memories/{id}` | `memory:read` / `memory:write` | note CRUD + export, per-user | 404 not owned | v1 |
| 12 | **Background jobs** | `POST /api/v1/mission-jobs`; `GET /api/v1/mission-jobs[/{id}]`; `POST /{id}/cancel` | `orchestrator:run` | `{workflow, input={}, idempotency_key?, max_attempts?}` → 202 `MissionJobOut` (async, worker-executed; cancel only while `queued`) | 409 cancel of started job; duplicate idempotency key returns the same job | v1 |
| 13 | **Paper missions** | tools `demo.mission.create/get/list/pause/resume/cancel/tick`, `demo.account.create/list`, `demo.order.submit/status/cancel`, `demo.orders.list`, `demo.positions.list` | `demo:trade` (+ `tools:invoke` for orders) | SIMULATED venue only; order submission broker-gated and honestly `unconfigured` without a driver | 409 `risk_limit_reached` (server-side guardian + event + notification); 503 `tool_unconfigured` | v1 |
| 14 | **Risk summaries** | tools `risk.limits.get`, `risk.limits.set`, `risk.emergency_stop`, `risk.sizing`, `math.kelly`, `math.montecarlo` | `demo:trade` (limits/emergency) / `tools:invoke` (sizing/math) | real limit values; emergency stop is an honest control with audit + events | 422 invalid limits; 403 without tier | v1 |
| 15 | **Market data** | tools `market.quote`, `market.candles`, `market.health`, `market.observations` | `market:read` | REAL provider data only (Binance public); validated, persisted, evented | 503 `tool_unconfigured` (no provider) / `provider_failure` (upstream down) — never fabricated prices | v1 |
| 16 | **Price alert rules** (watchlist-adjacent; **no named "watchlist" surface exists in the codebase**) | tools `alerts.rule.set`, `alerts.rules.list`, `alerts.evaluate` | `market:read` | threshold rules over persisted observations; strict comparisons | 422 invalid rule | v1 |
| 17 | **Research tools** | tools `strategy.list`, `strategy.evaluate`, `strategy.register`, `backtest.run`, `math.evaluate/pips/trade/stats`, `ta.*` | `tools:invoke` | deterministic engines; every number from a tool | 422 invalid input; honest unavailable states | v1 |
| 18 | **Process metrics** | `GET /api/v1/metrics` | `tools:read` | counters + latency rings + worker-lag gauges; counts/timings only, never content | — | v1.1 |
| 19 | **Notifications** | `GET /api/v1/notifications`; `POST /{id}/read` | `notifications:read` / `notifications:write` | user-scoped | 404 not owned | v1 |
| 20 | **Health** | `GET /health/live`, `GET /health/ready` | none | per-component honest states (DB, market, AI providers, queue, auth) — readiness reflects truth, not process-up | 503 when DB down | v1 |
| 21 | **Auth** | `GET /auth/whoami`; `POST /auth/sessions`; `DELETE /auth/sessions/{id}`; `POST/GET/DELETE /auth/users` + `/auth/api-keys` | self / `admin:users` for admin routes | session exchange, revocation, key management; secrets sha-256 only | 401 `unauthenticated`; 403 `forbidden` | v1 |

## 2. Peer contracts (read-only verified from source; NOT on this branch)

| Contract | Method & route / tools | Auth scope | Owner & verified SHA | Notes |
|---|---|---|---|---|
| **Market stream (SSE)** | `GET /api/v1/market/stream?instrument=&timeframe=` + tools `market.stream.subscribe/unsubscribe/status` | bearer auth; machine `schema_version: 2`; human contract **v1.2** adds the lowercase `connected=true/false` flag + latency/credential health + replay injection; mid-stream re-auth supported | Eurelia `agent/eurelia-market@494dad4cb45ecab6fba6131a96e17f406113c1f3` | additive keys; consumed by MORGÆN's live SSE workstation |
| **Chart analysis** | tools `chart.parse`, `chart.analyze` | `tools:invoke` | Zhimski `agent/zhimski-intelligence@6d2bc18c7c3cdd4ef99f47af702dc6cba5fb67e5` | real OCR pipeline |
| **Chart research vertical** | tool `research.chart` (chart-research-v1): stored image via **Lin's file intake** (`file_id`), `vision_consent` default **false** (aligned to Lin `7a33d94`), `routing_disclosure` passthrough | `tools:invoke` | Zhimski @ `6d2bc18` | consumes Lin contracts; consumed by MORGÆN's ChartIntake |
| **Document research** | tool `documents.research`: stored document by `file_id`, optional `file_sha256` (64 hex), `verify` flag chaining `documents.verify` | `tools:invoke` | Zhimski @ `6d2bc18` | consumes Lin's file intake |
| **Dataset import & document claims** | tools `dataset.csv`, `dataset.xlsx`, `documents.verify` | `tools:invoke` | Zhimski @ `25eca0b` | M05 added a deterministic formula verification engine; **coordination rule:** extracted claims stay untrusted candidates; only an authoritative InstrumentSpec drives sizing |
| **Forward research** | tools `forward.observe/evaluate/stats/export` | `tools:invoke` (+ `demo:trade` for observe/evaluate) | Zhimski @ `25eca0b` | pre-registered forward evaluation |
| **Portfolio risk** | tool `portfolio.analyze` | `tools:invoke` | Zhimski @ `25eca0b` | instrument-aware currency exposure, labelled correlations, risk-summary schema |

## 3. Frontend consumption (MORGÆN `agent/morgaen-experience@f0840c35ca67bdb9e42564b5b810683960914143`)

Consumes contracts #1, 2, 5 (AI turns — pinned to Lin `7a33d94` in
`frontend/src/api/ai.ts`), #6, 7 (agent timeline), #8 (tools), #9/10
(file intelligence), #11 (memories), #12 (jobs), #13/14 (paper/risk),
#15/16 (market/alerts), #19 (notifications), #20 (health) plus Eurelia's
SSE. **No consumer of a contract that does not exist** — this catalogue
lists only verified surfaces.

## Recorded findings (machine-readable mirror: docs/schemas/integration-manifest.json)

- **F1 — evidence field naming (RESOLVED BY PEER, MORGÆN `810e616`):**
  his `frontend/src/api/ai.ts` typed specialist evidence as
  `observed`/`calculations`; BOTH producers emit `observed_facts` (Lin
  agent turns; Zhimski research.chart), with the second field
  `deterministic_calculations` (Lin) / `calculations` (Zhimski). At his
  Mission 09 tip he renamed the keys to the canonical
  `observed_facts`/`deterministic_calculations` on the Lin contract
  and deliberately left Zhimski's `calculations` consumers untouched
  (correct). Pinned by `tests/test_peer_compatibility.py`.
- **F2 — market regression runner head assertion (RESOLVED BY PEER,
  EURELIA `b37b6b0`, Mission 10):** her `scripts/market_regression.py`
  previously hard-asserted the candidate's migration head equals her
  branch head `b2d3e4f5a6c7`; at the re-frozen tip it validates the
  candidate's OWN ancestry instead (graph-walked: exactly one
  effective head; `b2d3e4f5a6c7` present AND ancestral with distance
  proof; the actual database checked — market tables, the partial
  unique index `uq_orders_user_idempotency`, `risk_limits` precision;
  `alembic check` drift). 16 regression tests cover all five
  mandatory scenarios. Pinned by
  `tests/test_peer_compatibility.py::test_f2_fix_is_pinned_at_the_peer_tip`.
- **R3 — demo.mission.create optionality (RESOLVED BY PEER,
  MORGÆN `5490df5`):** his TypeScript marked `strategy_name` optional
  while the live tool requires it; at his Mission 08 tip the type is
  required, matching the live tool schema. Pinned by
  `tests/test_peer_compatibility.py`.
