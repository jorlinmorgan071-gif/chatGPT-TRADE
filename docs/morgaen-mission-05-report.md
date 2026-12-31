# MORGÆN — Mission 05 Engineering Report
## Full AI Workstation & Product Experience Integration

Branch `agent/morgaen-experience` · Report date 2026-12-31 · All work independently buildable on this branch.

---

## 1. Remote contract baselines (verified read-only, never merged)

| Agent | Branch | SHA (2026-12-31, end of mission) | Notes |
|---|---|---|---|
| Lin (platform) | `agent/lin-platform` | `7a33d94` | Moved during the mission (`29959cd` → `7a33d94`); the additive changes (`risk_veto`, specialist `evidence`, `routing_disclosure`, vision-consent default false, `/ai/probe`) were typed and rendered within hours of inspection. |
| Zhimski (intelligence) | `agent/zhimski-intelligence` | `730f6ce` | chart.parse/chart.analyze, dataset.csv/xlsx, documents.verify. |
| Eurelia (market) | `agent/eurelia-market` | `a467e28` | SSE `/api/v1/market/stream` + paper-broker rework. |
| MORGÆN (this branch) | `agent/morgaen-experience` | see git log | Frontend owner. |
| Lead (main) | `main` | `667a7a5` | Still the initial commit — no integration has landed yet. |

Every contract below was typed from **source inspection** (`git show origin/…:path`), verified against each owner's **running build** where possible, and never merged into this branch.

---

## 2. Integration matrix — every UI workflow → exact contract

Legend: **L** = verified live against the owner's running build (real request + real response captured), **C** = deterministic offline contract test (exact wire shapes), **E2E** = browser end-to-end. Permission names are the platform's own.

| # | UI workflow | Endpoint / tool | Schema (typed in `src/api/*`) | Permission | Status/error behaviour verified | Source SHA | Tests |
|---|---|---|---|---|---|---|---|
| 1 | API-key sign-in | `POST /api/v1/auth/sessions` | `SessionCreated` | api key itself | `unauthenticated`, `network_error` | Lin `7a33d94` | C + E2E |
| 2 | Whoami / sessions / keys / revoke | `GET /auth/whoami`, `GET/DELETE /auth/sessions/{id}`, `GET /auth/api-keys`, `DELETE /auth/api-keys/{id}` | `Whoami`, `Session`, `ApiKey` | session | 401 → forced sign-out | Lin `7a33d94` | C + E2E |
| 3 | Conversations create/list/open | `POST/GET /api/v1/conversations`, `GET /conversations/{id}/messages` | `Conversation`, `Message` | `conversations:read/write` | ownership 404 → "belongs to another user" | Lin `7a33d94` | C + E2E |
| 4 | Notes | `POST /conversations/{id}/messages` (role `user`) | `AddMessageRequest` (role pattern `user|assistant|system|tool`, ≤50k chars) | `conversations:write` | `validation_failed` | Lin `7a33d94` | C + E2E |
| 5 | Math research | `POST /api/v1/missions/run` (`research_question`) | `Mission` | `orchestrator:run` | deterministic answers + cross-check | Lin `7a33d94` | C + E2E |
| 6 | Strategy research | `POST /missions/run` (`strategy_research`) + tools `strategy.list`, `market.candles` | `StrategyResearchMission` | `orchestrator:run`, `tools:invoke` | WAIT/BUY/SELL with verbatim no-probability note | Lin `7a33d94` | C + E2E |
| 7 | Background jobs | `POST /api/v1/mission-jobs`, `GET /mission-jobs/{id}`, `POST /mission-jobs/{id}/cancel` | `MissionJob` | `orchestrator:run` | queued→running→succeeded/failed/cancelled; attempts; **overdue derived from `next_run_at`** | Lin `7a33d94` | C + E2E (real worker) |
| 8 | **AI conversation** | `POST /api/v1/ai/conversations/{id}/agent-turn` | `AgentTurnRequest {message}` → `AgentTurnResponse {response, planner_reasoning, roles_used, specialists[{role_id,status,answer,tool_calls,error_code,error_message,model_id,provider,evidence}], disagreement, partial_failures, trace_ids, assistant_message_id, risk_veto}` | `tools:invoke` | `ai_unconfigured`, `ai_no_free_model`, `ai_provider_failure`, `ai_timeout`, `ai_rate_limited`, `ai_invalid_response`; abort keeps draft; duplicate-send guard | Lin `7a33d94` | **L** (real z-ai turn, twice) + C (6 suites) + E2E |
| 9 | Model roster | `GET /api/v1/ai/models` | `AIModel` (`free_tier` hard gate, `provider_status`, `routing_eligible`) | `tools:read` | no usable free model → AI honestly unavailable; paid never a fallback | Lin `7a33d94` | **L** + C + E2E |
| 10 | Turn records | `GET /api/v1/ai/turns` | `AITurnRecord` (model, status, latency, tokens, routing) | `tools:read` | failed turns render as failed | Lin `7a33d94` | C |
| 11 | Provider probe | `POST /api/v1/ai/probe` (new in `7a33d94`) | — | `tools:invoke` | **not consumed** — operator capability; noted, no UI invented for it | Lin `7a33d94` | — (documented) |
| 12 | File upload | `POST /api/v1/files` (multipart) | `StoredFile` (sha256, expires_at) | `files:write` | type/size validation; upload failure keeps local file for retry | Lin `7a33d94` | **L** + C + E2E |
| 13 | File list / purge | `GET /files`, `DELETE /files/{id}` | `StoredFile[]` | `files:read/write` | purged filtered out | Lin `7a33d94` | C |
| 14 | PDF extraction | tool `file.pdf.extract` | `PdfExtraction` (pages[], `ocr_used`) | `tools:invoke` | encrypted/corrupt/oversize honest failures; scanned pages OCR'd and marked | Lin `7a33d94` | **L** (scanned-PDF OCR) + E2E (browser-generated PDF) |
| 15 | Document extraction | tool `file.document.extract` | discriminated union on `format` (txt/markdown/csv/docx/xlsx) with line/row/index/sheet anchors | `tools:invoke` | wrong mime → exact guidance | Lin `7a33d94` | **L** + C + E2E |
| 16 | Image analysis | tool `file.image.analyze` | `ImageAnalysis` (+ `routing_disclosure` in `7a33d94`) | `tools:invoke` | vision **explicit opt-in** (default false since `7a33d94` — our UI already defaulted off); disclosure rendered verbatim | Lin `7a33d94` | **L** (tesseract + glm-5.3-flash vision) + E2E |
| 17 | Chart candidates | tools `chart.parse` / `chart.analyze` | `ChartObservation` (candidates, `needs_confirmation`, unreadable, uncertainty, guarantees, market_data_match) | `tools:invoke` | ambiguity preserved; user confirms instrument/timeframe before any comparison | Zhimski `730f6ce` | **L** (both tools + ambiguity path) + C; **not in any single build** (blocker B1) |
| 18 | Dataset validation | tools `dataset.csv` / `dataset.xlsx` | import summary (provenance incl. sha256, columns mapped/ignored, timezone, gaps, precision, volume, classification `is_live_market_data:false`, candle_count) | `tools:invoke` | precise rejections: missing columns + accepted aliases; row-level timestamp errors | Zhimski `730f6ce` | **L** (success + 2 rejection paths) + C; **not in any single build** (B1) |
| 19 | Market quote/candles/health | tools `market.quote`, `market.candles`, `market.health` | `QuoteResult`, `CandlesResult`, `MarketHealth` | `market:read` | `provider_failure` (503), provider 429 → `rate_limited` envelope, circuit breaker `degraded`/`circuit_open` then honest recovery after the 30 s cooldown | Lin `7a33d94` | C + **E2E with fault-injecting mirror** (outage, breaker, 429, recovery) |
| 20 | **Live stream (SSE)** | `GET /api/v1/market/stream?instrument=&timeframe=` | SSE: `subscribed`, `quote`, `candle` (with `complete`) events + `: heartbeat … connected=` comments; `X-Transport: websocket-upstream` | `market:read` via Authorization **header** (never the URL) | 404 → exact prerequisite; 429 → per-user stream cap, no retry-hammering; drop → capped backoff reconnect; silence >20 s → stale reconnect; heartbeat → upstream state | Eurelia `a467e28` | **L** (genuine Binance klines, `complete:false→true`, rendered in the browser) + C (6 suites); **not in any single build with the AI/files stack** (B2) |
| 21 | Price alerts | tools `alerts.rule.set/list/evaluate` | platform alert contract | `market:read` | trigger → platform notification fan-out | Lin `7a33d94` | C + E2E |
| 22 | Paper trading | tools `demo.account.create`, `demo.mission.*` | M03 paper contract | `demo:trade` | honest engine-not-registered + no-broker gating | Lin `7a33d94` (**diverged on Eurelia's branch** — B3) | C + E2E |
| 23 | Memories | `/api/v1/memories` CRUD + `GET /memories/export` | `Memory` | `memory:read/write` | — | Lin `7a33d94` | C |
| 24 | Notifications | `GET /notifications`, `POST /notifications/{id}/read` | `Notification` | `notifications:read/write` | polling, labelled as polling | Lin `7a33d94` | C + E2E |
| 25 | Watchlist | **no platform contract** | — | — | local-only drafts (this browser), explicitly labelled; request published (R1) | — | C |

---

## 3. Named blockers (contracts missing from every available single build)

- **B1 — chart/dataset tools are not in any build that also serves the files API.** Lin's build registers `file.*` but not Zhimski's `chart.*`/`dataset.*`; Zhimski's build has neither Lin's files module nor the AI stack. The frontend therefore runs the full §2/§3 journey live on Lin's build and renders an exact-prerequisite panel for the chart-parse/dataset layers; both layers were **live-verified against Zhimski's own build** (see the evidence section) and are covered by deterministic contract tests. One-build E2E of those layers requires the lead architect's integration.
- **B2 — no single build serves the SSE endpoint together with the AI/files stack.** Live SSE was verified against Eurelia's build (real Binance WebSocket klines rendered in the browser); on Lin's build the stream panel states the prerequisite.
- **B3 — Eurelia's branch diverges on shared contracts.** `paper.account.create` is gone (`tool not found`) and her `market.candles` REST path fails against the documented mirror while quotes succeed. The M03-era contracts still work on Lin's build (E2E green). Flagged to the lead architect for the integration decision.
- **B4 — sandbox IP is banned by Binance REST (until ≈2027).** Live REST market testing is impossible from this environment; the documented `MONEYPULATOR_MARKET_DATA_BASE_URL` mirror is used for every E2E, with fault injection for outage/429 testing. The Binance **WebSocket** stream (SSE path) is not banned and was verified live.
- **B5 — watchlist persistence has no backend contract.** Delivered as explicitly-labelled local-only drafts; typed proposal R1 below.
- **B6 — Lin's server-side concurrency fix (`54941ce`) is not in this branch's platform checkpoint.** Re-verified during Mission 05 performance testing: concurrent writes against THIS branch's backend throw `sqlite3.OperationalError: database is locked`. The client therefore serializes **writes only** (reads fully concurrent; see §5) until the lead integrates Lin's fix — at which point the write queue can be deleted.

---

## 4. Contract-change requests (typed, additive, no invented endpoints)

- **R1 → Lin (watchlist).** `GET/POST/DELETE /api/v1/watchlists` — user-scoped ordered items `{instrument: str≤32 (uppercase), timeframe: Timeframe|null, note: str≤140|null, created_at}`; `conversations:write`-style permission; validation mirroring the market tools' instrument rules. Until it exists the watchlist stays local-only and says so.
- **R2 → Lin (turn provenance persistence).** Today `POST …/agent-turn` returns full specialist detail (incl. typed `evidence`, `risk_veto` since `7a33d94`) but persists only the summary on the assistant message, and `GET /ai/turns` records lack specialist detail. Proposal: add `specialists: SpecialistOut[]` and `risk_veto` to the stored message metadata (additive), or a `GET /ai/turns/{trace_id}` detail endpoint. The frontend currently shows full provenance for the live turn and an explicit "summary only" note for reloaded history.
- **R3 → Zhimski (chart workflow compatibility).** (a) Register `chart.parse`/`chart.analyze`/`dataset.*` in the integrated build. (b) Consider accepting `file_id` on `chart.parse` (the frontend currently bridges via `file.image.analyze` OCR text + sha256 — workable, but a direct file reference removes one hop). (c) `dataset.csv` rejects the platform's own candle column name `opened_at` (accepted aliases: timestamp/datetime/open_time/date/time/t/…); adding `opened_at` would make market.candles exports directly loadable.
- **R4 → Eurelia (SSE semantics).** (a) With `timeframe` set, only kline events were observed live (no `quote`/bookTicker fan-out) — confirm whether quote events require a timeframe-less subscription; the UI renders whichever arrives and claims nothing else. (b) Paper-tool naming: `paper.account.create` (M03 contract, still served by Lin's build) returns `tool not found` on `a467e28` — which naming wins at integration?

---

## 5. Engineering decisions worth flagging

- **The blanket client FIFO is gone; writes-only serialization remains.** The M03 queue serialized *everything*. Mission 05 verified Lin's server fix live (12 concurrent writes in 0.07 s, `tests/test_concurrency.py` green) and removed the queue — then performance testing against *this branch's* checkpoint backend reproduced `database is locked` under concurrent polling, so the client now serializes **only writes** (POST/PATCH/DELETE + multipart), leaving all reads concurrent. A unit test pins both behaviours; the removal point (delete `enqueueWrite`) is documented in `client.ts`.
- **One roster fetch, one truth.** `AIStatusProvider` loads `/ai/models` once per conversation surface; the composer and the sidebar cannot disagree about AI availability. A roster error is treated as unavailable — never guessed.
- **The live agent turn renders with FULL provenance; history keeps the summary.** The platform persists summary metadata only, so the just-completed turn shows specialists, typed evidence and risk vetoes inline (deduped against the stored message), and reloads honestly say what is and isn't stored. (R2 closes the gap server-side.)
- **Dev-proxy SSE fix.** Vite's proxy compressed/bufferred SSE responses, dropping browser connections mid-stream (diagnosed from the reconnecting state + "Failed to fetch"). Fixed with `Accept-Encoding: identity` on proxied requests; the same config ships for `vite preview`.
- **The outage E2E found a real bug: no retry after provider failure.** Market candles/quotes were fetched once per mount; a transient provider failure (or the platform's 30 s circuit-breaker cooldown) left the chart broken until the user changed instruments. Fixed: candles/quotes joined the labelled 30 s REST poll — after any transient failure the same poll retries, and the E2E now walks outage → breaker `circuit_open`/`degraded` → honest recovery end-to-end (75 s budget matching the platform's own `cooldown_seconds=30`, `failure_threshold=3`).
- **Live-model rate limiting observed and handled honestly.** A third consecutive real AI turn in one suite run returns the platform's `ai_rate_limited` envelope (z-ai provider; the UI surfaces it verbatim with the question preserved). The E2E therefore keeps ONE document-research live turn (PDF, page-anchored) plus the arithmetic turn, instead of duplicating the same coverage until the provider throttles.
- **Service worker never caches private data.** `/api/*` and `/health/*` are excluded in `sw.js`; the offline E2E proves an API call fails offline rather than serving a cached private response. SW registration is production-only; updates are user-consented (`SKIP_WAITING` only on click; a first-install `clients.claim()` never reloads the page).

---

## 6. Live-vs-fixture evidence summary

**Live (real provider/platform responses captured during the mission):**
- Real z-ai agent turns ×3 (arithmetic with tool call; document_research citing the page anchor of a scanned OCR'd PDF; each with recorded provenance) — screenshots `03c-ai-turn.png`, `06c/06d-document-research.png`.
- Real tesseract OCR on a generated chart screenshot + real glm-5.3-flash vision layer (Lin build) — `/tmp/image-analysis.json`.
- Real `chart.parse` (single-candidate) and the ambiguity path (two instruments → `needs_confirmation`) on Zhimski's build.
- Real `dataset.csv` success (30 candles, provenance sha256, gaps, `is_live_market_data:false`) + two precise rejection envelopes (missing columns with accepted aliases; row-level timestamp error).
- Real Binance WebSocket klines through Eurelia's SSE (BTCUSDT 1m, `complete:false→true`) rendered in the browser — screenshot `04b-live-stream.png`.
- Real concurrency burst: 12 parallel authenticated writes against Lin's `7a33d94` build in 0.07 s (and the same load failing on this branch's checkpoint — B6).
- Real 503-outage → circuit-breaker `degraded/circuit_open` → 30 s-cooldown recovery, and a real 429 envelope, all through the fault-injecting mirror in E2E.

**Fixture/contract (deterministic, exact wire shapes):** 175 unit tests across 21 files, including the full AI roster gating/turn flow/abort/retry, SSE framing/reconnect/staleness/404/429, document/chart/dataset mocks typed from the owners' sources.

**E2E (real browser + real backend):** 52 steps green against Lin's `7a33d94` build (AI turns, files, PDF with page-anchored AI question, CSV extraction, outage/breaker/429/recovery, mobile audits; SSE + dataset validation skipped with printed named blockers); the offline/PWA suite green against the production build; live SSE steps green against Eurelia's build. The suite was run **twice consecutively** on the final tree (both green — logs `/tmp/e2e-final2x-r1.log`, `/tmp/e2e-final2x-r2.log`).

---

## 7. Quality, performance and accessibility results

| Measure | Result (production build, real browser, real backend) |
|---|---|
| Bundle | JS 345.4 kB → **100.0 kB gzip**; CSS 25.9 kB → **5.6 kB gzip** |
| First load (login) | FCP **92 ms** / LCP 92 ms |
| Market workstation | chart renders within the 30 s E2E budget (typically <2 s); paints stable |
| Chart keyboard pan | median **16.7 ms/frame**, p95 16.7 ms, worst 16.8 ms (60 fps, 49 frames sampled) |
| Unit tests | 175 passed / 21 files (vitest) |
| Platform gates | ruff + mypy + pytest green on this branch's backend tree |
| E2E | 52/52 ×2 consecutive runs (Lin build); offline E2E passed; SSE live steps passed on Eurelia's build |
| Accessibility | WCAG AA contrast (token-tested both themes, M04 baseline maintained), reduced-motion honoured, ≥44 px touch targets audited by E2E, keyboard chart operation, aria labels throughout |
| Mobile | 360×640, 390×844, 430×932 + desktop audited; safe-area insets; no horizontal overflow |

---

## 8. Capability classification (honest)

| Capability | Class |
|---|---|
| Conversational AI (roster-gated multi-agent turns, abort/retry, provenance, risk veto, typed evidence) | implemented + tested + **live-tested** |
| Model/provider visibility (`/ai/models`, `/ai/turns`) | implemented + tested + live-tested |
| Chart screenshot workflow (upload → facts/OCR → optional vision → candidates → confirmed comparison → save) | implemented + tested; file layer **live-tested**; chart layer live-tested on Zhimski's build, honest prerequisite on the integrated path (B1) |
| Document intelligence (PDF/TXT/MD/CSV/DOCX/XLSX, anchors, AI questions, dataset validation) | implemented + tested + live-tested (dataset layer on Zhimski's build, B1) |
| Live SSE workstation | implemented + tested; **live-tested** on Eurelia's build (B2) |
| PWA (installable, offline shell, zero private caching, consented updates) | implemented + tested (offline E2E) |
| Evidence comparison, overdue jobs, navigation/search | implemented + tested |
| Watchlist persistence | **interface-only** (local drafts) — platform contract requested (R1) |
| Live REST market data (Binance direct) | **environment-blocked** (B4) — mirror-backed E2E + fault injection |
| One-build E2E of chart tools / SSE | **blocked on integration** (B1/B2) |
| Paid-model fallback / fabricated AI | **never** — structurally excluded (free_tier gate mirrored client+server) |

---

## 9. Files and commits (this mission)

- `d1c35fe` — §1 real conversational AI (contracts, AIStatusProvider, AgentTurnCard, roster/turn panels, E2E probe + live turn, harness hardening)
- `db8744f` — §2–§5 file intelligence, SSE workstation + FIFO policy, PWA/mobile
- `884d97d` — §6 evidence comparison + overdue jobs
- final commit — §7 E2E extensions (PDF via browser print-to-PDF, dataset probe step, outage/429 breaker semantics), performance script, `7a33d94` contract additions (risk veto, typed evidence, routing disclosure), live-turn provenance rendering, report

Artifacts: E2E screenshots in `/tmp/morgaen-e2e-shots/` (login → AI turn → market → outage → chart workflow → document/PDF research → paper → mobile), captured live responses (`/tmp/image-analysis.json`, `/tmp/chart-parse-result.json`, `/tmp/chart-analyze-result.json`, `/tmp/doc-turn.json`), perf and double-run logs.
