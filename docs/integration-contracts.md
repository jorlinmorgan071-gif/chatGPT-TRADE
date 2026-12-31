# Integration Contracts — versioned API and tool surface

**Contract owner:** Lin (platform principal), `agent/lin-platform`
**Canonical catalogue:** `docs/contract-catalogue.md` (per-contract
method, auth scope, schema, error semantics, version and owner).
**Schema artifacts:** `docs/schemas/openapi-v1.json` (HTTP) +
`docs/schemas/tools-v1.json` (tools) — regenerate with
`python scripts/export_contracts.py`; `tests/test_integration_contracts.py`
fails CI if a committed artifact drifts from the live app.
**Verification date:** 2026-12-31 (Mission 05)

## Versioning policy

- **v1** — the Mission 03 integration checkpoint surface (`0f9b89c`).
- **v1.1** — Mission 04/05 additive changes plus the one documented
  behavior change below. Everything v1 remains wire-compatible unless
  explicitly noted.
- Additive changes (new optional fields, new endpoints, new tools) bump
  nothing and never break consumers.
- Removals/narrowing require: one release marked `deprecated` in this
  document, changelog entry, and a migration note for the frontend.
- **v1.1 behavior change (documented):** `file.image.analyze` input
  `vision` now defaults to `false` (explicit consent for external-model
  routing). Previously `true`. Every known caller passes the field
  explicitly; the response now always carries `routing_disclosure`.

## Contracts (all verified against live source on this branch)

### 1. AI agent-turn — `POST /api/v1/ai/conversations/{id}/agent-turn`
Request `{message: string (1..20000)}` → 201
`AgentTurnResponse {conversation_id, response, planner_reasoning,
roles_used[], specialists[{role_id, status, answer, tool_calls[],
error_code?, error_message?, model_id?, provider?, evidence?}],
disagreement[], partial_failures[], trace_ids[], assistant_message_id,
risk_veto?}`. v1.1 additions: `specialists[].evidence`
(observed_facts, deterministic_calculations, interpretations,
hypotheses, missing_inputs, tool_references, runtime-derived
`quality: tool_backed|partial|unstructured`) and top-level
`risk_veto` (risk-guardian veto message). Specialist
`tool_calls[]` entries with status `blocked_by_allowlist` record
allowlist-blocked attempts (injection visibility).

### 2. Conversation / message persistence
`POST /api/v1/conversations` `{title}` → 201 `Conversation`;
`GET /api/v1/conversations`; `GET/POST
/api/v1/conversations/{id}/messages`. Assistant messages persist
metadata: roles_used, planner_reasoning, disagreement,
partial_failures, trace_ids, risk_veto, specialist_evidence.

### 3. Provider / model roster
`GET /api/v1/ai/models` → per model: `model_id, provider, kind,
capabilities[], free_tier, context_limit_tokens, source, notes,
verified_at, observed_quota, stale, provider_status, circuit_state,
last_error_code, last_success_at, last_probe, routing_eligible`.
Hard guarantee: `free_tier=false` models are structurally un-routable.
`POST /api/v1/ai/probe?force=` → cooldown-bounded active probe results
per provider (v1.1). `GET /api/v1/ai/turns` → the caller's provenance
history.

### 4. Agent timeline
`GET /api/v1/missions/{id}` → `MissionOut` incl. `tasks[]`
(task_key, status, assigned_agent, duration_ms, error…) — the surface
MORGÆN's AgentTimeline consumes. `GET /api/v1/agents`,
`POST /api/v1/agents`, `DELETE /api/v1/agents/{id}`,
`POST /api/v1/agents/{id}/heartbeat`.

### 5. Tool execution trace
`POST /api/v1/tools/{name}/invoke` `{input}` → 200
`InvokeToolResponse {tool, status, output}`; failures use the standard
error envelope. The durable trace lives in `tool_executions` (input,
output, error, trace_id, principal) + audit rows for denials +
`GET /api/v1/events`. Every model-generated call in agent turns goes
through this same contract (registry-enforced).

### 6. File upload / list / extract / image analysis
`POST /api/v1/files` (multipart) → 201 `{file_id, mime_type, …}`;
`GET /api/v1/files`; `DELETE /api/v1/files/{id}`.
Tools: `file.pdf.extract {file_id}` (page anchors, per-page
`ocr_used`, `ocr_available`), `file.document.extract {file_id}`
(TXT/MD line, CSV row, DOCX paragraph+heading, XLSX sheet/row
anchors), `file.image.analyze {file_id, vision=false}` (facts,
verbatim OCR, optional vision analysis + `routing_disclosure`),
`file.list`. Ownership enforced on every access; uploads validated by
magic-byte signature with decompression-bomb caps.

### 7. Market quote / candles (on this branch)
Tools `market.quote {instrument}` and
`market.candles {instrument, timeframe=1h, limit}` — real provider
data only; honestly `unconfigured` without
`MONEYPULATOR_MARKET_DATA_PROVIDER`.

### 8. SSE market stream — **PEER CONTRACT (Eurelia)**
`GET /api/v1/market/stream?instrument=&timeframe=` (SSE) + tools
`market.stream.subscribe/unsubscribe/status` — verified from source at
`agent/eurelia-market@a467e28b64a95d2fc8e11013ffdd958f1fb27ee0`
(`src/moneypulator/api/routes/market_stream.py`,
`src/moneypulator/tools/builtin/market_stream.py`). NOT present on
this branch; no frontend consumes it yet.

### 9. Strategy research
Workflow `strategy_research` via `POST /api/v1/missions`
(caller-supplied candles + InstrumentSpec; summary is the aggregate)
+ tool `strategy.list`. **Coordination rule (Zhimski
documents.verify):** extracted document claims are UNTRUSTED
candidates — only an authoritative, caller-supplied InstrumentSpec may
drive sizing; formula claims stay unverified absent a real symbolic
validation engine.

### 10. Chart analysis — **PEER CONTRACT (Zhimski)**
Tools `chart.parse`, `chart.analyze` (real OCR pipeline),
`dataset.csv`, `dataset.xlsx`, `documents.verify` — verified from
source at
`agent/zhimski-intelligence@730f6ce1f4f8a005eeee1c2f2abe9bf28b3bf3f9`
(`tools/builtin/trading/chart_tools.py`, `dataset_tools.py`). NOT on
this branch.

### 11. Mission jobs and status
`POST /api/v1/mission-jobs {workflow, input={}, idempotency_key?,
max_attempts?}` → 202 `MissionJobOut`; `GET /api/v1/mission-jobs`,
`GET /api/v1/mission-jobs/{id}` (includes linked mission),
`POST /api/v1/mission-jobs/{id}/cancel`.

### 12. Process metrics — v1.1
`GET /api/v1/metrics` (TOOLS_READ): counters + latency series +
worker-lag gauges. Counts and timings only — never user content,
prompts or secrets.

## Frontend type generation

MORGÆN's workstation uses hand-written TypeScript types
(`frontend/src/api/types.ts`); generated types are not currently part
of that architecture. The reproducible OpenAPI artifact above is the
published machine-readable contract; adopting generated types is an
additive proposal for the lead architect.
