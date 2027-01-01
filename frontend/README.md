# Moneypulator Workstation (MORGÆN)

The user-facing experience for Moneypulator: a calm, dark-first trading
intelligence workstation with a conversational core, built **only** on the
real platform API (`/api/v1`, see `docs/api-conventions.md` and
`/openapi.json`). Every active control in this app performs a real API
call; every unavailable capability is displayed as exactly that.

**Mission 03** integrated the workstation with the real platform stack:
Binance market data (through the platform's provider), Zhimski strategy
research with separated evidence, Eurelia price alerts, and explicitly
simulated paper accounts/missions.

**Mission 04** made it a coherent conversational multi-agent workspace:
agent activity timelines, the live agent registry, background research
jobs on the worker queue (progress/cancel/retries), keyboard- and
touch-operable charts with local drawing drafts, battery-aware polling,
and WCAG-verified contrast in both themes.

Stack: React 18 · TypeScript · Vite · Vitest + Testing Library. No UI
framework — a hand-rolled design system (`src/styles/`) keeps the surface
small and the aesthetic deliberate.

## Commands

Run from `frontend/`. Node ≥ 20 required.

```bash
npm install            # once

npm run dev            # dev server at :5173 (proxies /api + /health to the backend)
npm run build          # type-check (tsc) then production build to dist/
npm run lint           # eslint on src
npm run typecheck      # tsc --noEmit
npm run test           # vitest run (unit/integration, jsdom)
npm run e2e            # boots the REAL backend + dev server + a local
                       # deterministic Binance-shaped mirror and drives 34
                       # steps through chromium (needs `npx playwright
                       # install chromium` once, and the backend installed:
                       # pip install -e ".[dev]" from the repo root). Market
                       # data flows through the REAL provider code path via
                       # MONEYPULATOR_MARKET_DATA_BASE_URL; live Binance
                       # variants live in the backend suite behind
                       # MONEYPULATOR_LIVE_TESTS=1.
```

The dev proxy target defaults to `http://127.0.0.1:8000`; override with
`MONEYPULATOR_API_URL` when the backend runs elsewhere.

## Architecture

```
src/
  api/        typed client: fetch wrapper (error envelope, Retry-After,
              trace ids, request serialization), endpoint functions,
              models mirroring the platform's real tool outputs
  state/      SessionProvider (auth lifecycle), notification polling,
              UI preferences (the only localStorage data)
  views/      one view per destination: conversation (notes / math /
              strategy research / background jobs), market (health,
              candles, quote, price alerts), research (catalog ->
              strategy_research, chart intake + documents honest states),
              paper (SIMULATED accounts/missions/risk), missions (+
              async jobs), memory, notifications, system, settings, login
  components/ candle chart (SVG: zoom/pan/pinch/crosshair/keyboard,
              local drawings), agent timeline, agents panel, job tracker,
              inference notice, evidence card, research result card,
              risk calculator, chart intake, error banners, modal, chips
  styles/     design tokens (dark-first + light), base primitives, shell
e2e/          smoke.mjs — 29-step end-to-end path against the real
              platform + local Binance-shaped mirror
```

### Request concurrency (the FIFO accommodation is removed)

From Mission 03 this client serialized every request through a FIFO
queue because two concurrent writes deadlocked the platform's SQLite
persistence (commit-at-teardown held the write lock across the response
phase; root-caused with py-spy). Lin fixed the server side (commit
`54941ce`: explicit `committing` decorator + threadpool routes). Before
removing the queue (Mission 05, 2026-12-31) the fix was verified:
`tests/test_concurrency.py` passes in his tree, and a live burst of 12
concurrent authenticated writes (6 messages + 3 memories + 3 tool
invocations) completed in **0.07 s** with a responsive follow-up read —
the exact load that froze the server in Mission 03. Requests now run
concurrently; a unit test pins that behaviour.

### Authentication model (honest by design)

1. The user pastes an **API key** (`mpk_…`, issued by an admin via
   `POST /api/v1/auth/api-keys`).
2. The app exchanges it once for a **session token** (`mps__…`) via
   `POST /api/v1/auth/sessions` and hydrates identity via `/auth/whoami`.
3. The API key is **never persisted**. The session token lives in
   `sessionStorage` (survives reload, dies with the tab) and is revoked
   server-side (`DELETE /auth/sessions/{id}`) on sign-out. 401 anywhere
   routes to the central session-expiry flow.
4. There is deliberately **no Google sign-in button** — OIDC is not
   implemented in the platform (`auth_identities` is reserved for it).

### The conversation view

- **Ask AI mode** (Mission 05) runs a real multi-agent turn through
  `POST /api/v1/ai/conversations/{id}/agent-turn`: the platform's mission
  operator plans, specialists call the platform's actual tools, and the
  answer lands in the thread with its recorded provenance (roles, planner
  reasoning, disagreement, partial failures, trace ids). The composer is
  gated on the **live model roster** (`GET /api/v1/ai/models`): only
  healthy free-tier models make AI available — paid models are never
  offered as a fallback (mirroring the backend's hard `free_tier` gate).
  One shared `AIStatusProvider` loads the roster, so the composer and the
  sidebar can never disagree about availability. A turn can be stopped
  ("stop waiting"): the client aborts, the thread refreshes (the server
  may finish the turn anyway), and the draft is kept for retry.
- **Note mode** stores your message through the real message API.
- **Research mode** runs the real `research_question` workflow
  (deterministic math evaluation, cross-checked, with optional memory
  recall), then persists the result into the thread as a `tool` message —
  so history survives reload on any device. The expression list is
  auto-detected from your text and always shown for review before running.
- The sidebar shows the **model roster** (`/ai/models`, with paid models
  explicitly excluded) and **recent turn records** (`/ai/turns`) with the
  model, status, latency and token counts the platform actually recorded
  — failed turns render as failed, never greenwashed.
- **Documents** (Research view): upload PDF (incl. scanned → OCR, honestly
  marked per page), TXT, Markdown, CSV, DOCX or XLSX through the signed
  intake; extraction renders with **source anchors** (PDF page + ocr_used,
  text line, CSV row, DOCX paragraph index + heading style, XLSX
  sheet + row) as the ground-truth layer, always separate from AI
  interpretation. "Ask the document-research specialist" runs a real
  agent turn referencing the file id — the specialist extracts with its
  own tools and cites anchors; the external-routing disclosure states
  plainly that content goes to the platform's free models. CSV/XLSX can
  be validated as OHLCV datasets through Zhimski's `dataset.csv` /
  `dataset.xlsx` (provenance, columns, timezone, gaps, precision, volume,
  classification; rejection details on failure) — with the prerequisite
  stated when the connected build lacks the tool. Imported datasets are
  never treated as live market data.

### Honest states everywhere

- Market data renders the tool registry's own status: `unconfigured` is
  shown as **"Market data not connected"**, never as working. A quote
  attempt surfaces the server's real 503 envelope (code, message, trace id).
- The risk calculator computes through `POST /tools/math.evaluate/invoke`
  and displays the exact expression evaluated server-side.
- When the roster reports no healthy free model (or cannot be reached),
  the composer says AI is unavailable and states the exact reason — it
  never silently routes text to a paid model or fabricates a reply.
- Demo trading: not connected (market-infrastructure mission). Real-money
  trading: disabled — no controls exist for it in this app.
- Notifications/status update by 30-second polling, labelled as polling —
  never presented as streaming.

## Capability classification (engineering honesty)

| Capability | State |
|---|---|
| API-key → session sign-in, whoami, sign-out, session revocation | implemented and tested |
| Conversation create/list/open, message persistence, history restore | implemented and tested |
| Math research missions (`research_question`) | implemented and tested |
| Strategy research missions (`strategy_research`): catalog, candles fetch, evidence card, backtest, levels | implemented and tested (unit + real-backend E2E) |
| Background research jobs (worker queue: enqueue, poll, cancel, retries, failure history) | implemented and tested |
| Agent activity timeline (tasks, agents, tools, statuses, retries) + live agent registry | implemented and tested |
| Chart keyboard operation, pinch-zoom, local drawing drafts (level/trendline) | implemented and tested — drawings are tab-local drafts, honestly labelled, never synced |
| Battery-aware polling (pauses when the tab is hidden) | implemented and tested |
| WCAG contrast (both themes) | verified by test (light-theme faint text fixed 3.63→5.26) |
| Conversational AI replies (multi-agent agent-turn) | implemented and tested — roster-gated on free models, provenance rendered from the recorded turn (live turn shows full specialist detail incl. typed evidence + risk veto), abort/retry supported, three honest failure states (unknown ≠ blocked ≠ unavailable), five-state governance roster mirrored from the platform (Lin 99cf7e1: reachable/degraded/unavailable/unconfigured + verified_free/stale evidence); live model-backed E2E against the z-ai CLI environment |
| Market provider health (provider, state, circuit breaker, clock drift) | implemented and tested — honestly labelled REST polling, never a stream |
| Candle chart from real `market.candles` (zoom/pan/crosshair, forming-candle marker) | implemented and tested |
| Bid/ask/mid/spread from real `market.quote` | implemented and tested |
| Price alert rules (create/list/evaluate) | implemented and tested — exactly the operations the backend exposes; disable/delete absent because the platform does not offer them |
| Paper accounts (create/list) | implemented and tested — SIMULATED labels everywhere |
| Paper missions (create paused / resume / pause / tick / cancel) | implemented and tested against the real state machine, including the honest engine-not-registered and no-broker gating. Mission creation collects the platform's full config contract (instrument, timeframe, risk fraction, and the complete instrument specification with editable real-contract presets — the strictest build, Eurelia `fb42950`, validates `MissionConfig`/`InstrumentSpec` with `extra="forbid"`; Lin's stores the same config verbatim) |
| Risk limits display | implemented and tested |
| Async mission jobs list | implemented (worker must run for execution; displayed truthfully) |
| Memory search/create/correct/delete/export | implemented and tested |
| Notifications list + mark-read (incl. alert-trigger fan-out) | implemented and tested (polling) |
| System view (readiness, agents, tools) | implemented and tested |
| Sessions/API-key management in settings | implemented and tested |
| Risk calculator via `math.evaluate` | implemented and tested |
| Order submission (paper or real) | build-dependent and always the platform's own truth, rendered verbatim: builds configured with Eurelia's internal PAPER venue (`MONEYPULATOR_DEMO_BROKER=paper-simulated`, `fb42950`) execute SIMULATED paper fills inside missions; builds without it report "no demo broker adapter configured" and no order controls are offered. Real-money trading is forbidden — no real-broker controls exist in this app |
| Chart screenshot analysis (upload → image facts + OCR → chart candidates → confirmed comparison → save to thread) | implemented and tested (unit + live evidence vs Lin's build for the file layer; live evidence vs Zhimski's build for chart.parse/chart.analyze incl. the ambiguity path). Named blocker: no single platform build registers BOTH the file tools and the chart tools — the lead architect's integration is required for a one-build E2E |
| Document intelligence (upload → anchored extraction → AI questions with file ids → dataset validation) | implemented and tested (unit + live evidence vs Lin's build: scanned-PDF OCR with `ocr_used`, CSV row anchors, a real document_research turn citing the page anchor; dataset.csv live evidence vs Zhimski's build) |
| Model/provider visibility | implemented and tested — `/ai/models` roster (free-tier gate mirrored, paid excluded) + `/ai/turns` recent records |
| Google OIDC | **not implemented** (reserved in platform schema) — no fake button |
| Live market streaming (SSE v2 workstation) | implemented and tested — fetch/ReadableStream client for Eurelia's SSE **schema v2** (`fb42950`): bearer in the Authorization header (never the URL), v2 event fields rendered (provider, quality live/historical, gap, stale, age_seconds, update_id), heartbeat upstream state, capped-backoff reconnect, 20 s staleness, 404/429 honesty, **mid-stream re-auth → expired state** (verified live: revocation ends the feed; reconnect 401s; no loop, no fallback data). Live evidence: genuine Binance klines with v2 fields captured from Eurelia's running build |
| Cross-device sync | conversations/memories/missions are account-sourced via the API; UI preferences are local-only and labelled as such |

### Live market workstation (Mission 06 §4) — SSE schema v2

The stream client implements Eurelia's CURRENT contract (`fb42950`,
commit `e7feb60`), not the M05 snapshot: every event carries
`schema_version`/`provider`; quotes add `update_id`, `gap`, `stale` and
server-computed `age_seconds`; candles add `quality` (live while
developing, historical once complete) and `gap`; heartbeats carry
`connected=`/`provider=`/`last_message_at=`. **Mid-stream re-auth**: the
server re-validates credentials at heartbeat cadence and ends revoked
streams — verified live (revocation ended a flowing feed in 13.1 s; the
reconnect 401s). The client then shows a distinct **expired** state and
stops: no reconnect loop, and a failed live feed is NEVER silently
replaced with reference or fixture data. The provider bar renders the
platform's own cross-provider semantics (two-sided book vs single
reference rate, executable pricing, intraday) and the stream-layer
dashboard when the platform reports one.

### Canonical research workflows (Mission 06 §3)

Chart screenshots and documents prefer Zhimski's canonical pipelines
(`research.chart` / `documents.research`, re-verified `25eca0b → 6d2bc18`)
when the connected build registers them operationally — probed per upload;
the canonical path runs the full evidence assembly (separate provenance
classes, anchored claims, deterministic formula verdicts from
parse+bind+evaluate, sizing gate). Vision routing is CONSENT-GATED on both
sides: the platform's contract (`6d2bc18`) sends the image to the vision
model only on explicit `vision_consent` (default false — otherwise it
stays in local deterministic processing), and this UI passes that consent
only from the user's action on the disclosed banner; the provider's own
routing disclosure comes back in the response and is rendered verbatim.
On builds without both layers (every current single build) the labelled
layered fallback (`file.image.analyze` + `chart.parse` / raw extraction)
runs — never silently. OHLC is never implied from pixels: deterministic
TA computes from persisted market observations only, with the platform's
own note rendered verbatim.

### Strategy research workflows (Mission 08 §2)

Zhimski's `research.strategies` / `research.strategy` (e9d5d86) are probed
per mount and rendered when the build registers them: the comparison report
(out-of-sample walk-forward folds with regime labels, cost stress, the
sample-size gate — insufficient samples are reported, NEVER ranked) and the
strategy-research-v1 workflow (data quality → regime → candidates → tested
evidence → verdict, with WAIT as a first-class honest result). The ranking
is rendered with the tool's own "descriptive … not a recommendation, not a
probability" note; tested evidence and unverified candidates stay visually
separate. Both tools analyse caller-supplied closed candles (≥70) against
the full instrument contract — the panel refuses to run with fewer and
says so. `strategy_name` is required by the platform's
`demo.mission.create` contract (min_length=1 on both Lin's and Eurelia's
input models) and validated before any request leaves the browser.

### Paper safety: emergency stop + honest tick outcomes (Mission 09 §3)

The Paper view renders the platform's server-enforced emergency stop
(`risk.emergency_stop`) as a first-class fail-closed control: activation
requires a reason, the ACTIVE state is shown with its timestamp/reason, and
while active every demo order attempt — including mission BUY/SELL ticks —
is refused by the platform's risk guardian (missions keep their cadence and
each tick reports the honest `skipped_reason`). Every explicit tick renders
its honest outcome (action / order id / skipped_reason) straight from the
tool's output. On builds with `demo.mission.start` (Eurelia), a probe-gated
**Start (worker)** button transitions a mission to running AND schedules
the first worker tick — distinct from Resume (manual ticks), which stays
available everywhere. The live-stream panel additionally offers a
**quotes-only (bookTicker)** subscription — no timeframe, quote events
only, with an explicit no-klines-by-design note.

### Provider labels (Mission 08 §5)

The provider bar renders a friendly qualifier derived ONLY from the
provider the platform reports — Binance (public crypto spot), OANDA
(practice environment, unverified, read-only — the platform's adapter
targets the REST-v20 PRACTICE environment), Frankfurter (daily reference
rates) — always alongside the raw provider name. No label implies a
capability the connected provider does not have (no forex label on a
Binance feed; simulated paper fills keep their verbatim SIMULATED venue
disclosure).

### Navigation, jobs and comparison (Mission 05 §6)

- One rail navigation across all nine views (mobile: bottom bar, ≥44px
  targets) — no duplicate pages or disconnected panels (audited; the M04
  document/chart placeholders were replaced by the real workflows above).
- Conversation search filters by title client-side (a real field);
  memory search runs the platform's own query API. No filter exists for
  fields the backend does not expose.
- Background jobs: queued → running → succeeded/failed/cancelled with
  live attempts, cancellation while queued, retry visibility, and an
  honest **overdue** state derived from the worker's own `next_run_at`.
- **Evidence comparison**: pin any two strategy outputs in a thread
  ("⇄ Compare") for a side-by-side view that NEVER flattens
  disagreements — different actions, evidence strengths, regimes and
  data windows are called out explicitly; no combined verdict is
  computed.
- Export exists only where the platform has a contract (memory export);
  there is no sharing feature and no decorative widget without data.

### PWA, offline and mobile (Mission 05 §5)

- **Installable**: `public/manifest.webmanifest` + generated icons (192/512
  + maskable + apple-touch). The service worker (`public/sw.js`) registers
  **only in production builds** — dev stays unregistered (HMR).
- **Offline shell, zero private caching**: the SW caches only the document
  shell and hashed static assets. `/api/*` and `/health/*` are never
  intercepted — verified by an E2E that goes offline and proves an API call
  FAILS rather than serving a cached private response. The offline banner
  states exactly what works (the shell) and what does not (data, sign-in,
  every action).
- **Update lifecycle, user-consented**: a new worker waits; the banner asks
  and `SKIP_WAITING` is sent only when the user clicks reload.
- **Mobile**: 360×640 / 390×844 / 430×932 + desktop audited by the E2E
  (navigation, chart, ≥44px touch targets, no horizontal overflow);
  safe-area insets (`viewport-fit=cover` + `env(safe-area-inset-*)`) keep
  nav clear of the home indicator; hidden-tab suspension applies to polling
  (Mission 04) and to the live stream; the stream is explicit opt-in.

## Testing

- 175 unit/integration tests (Vitest + Testing Library) cover the API
  client (envelope handling, read-concurrency + write-serialization
  policy), the SSE stream client (framing, heartbeat/upstream state,
  reconnect backoff, staleness, 404/429), session lifecycle,
  conversation lifecycle incl. math, strategy and background-job runs
  and failure paths, chart geometry math (incl. pinch factor and price
  round-trip), candle-chart interaction (keyboard, drawings, provenance),
  agent timeline/registry, evidence-card honesty (verbatim
  no-probability note), market/research/paper views, memory CRUD,
  honest unavailable states, WCAG contrast verification for both themes,
  navigation routing and keyboard accessibility, and API-failure
  rendering.
- **E2E profiles (Mission 07 §2)**: `E2E_PROFILE=unified` runs the
  single-candidate profile — it REQUIRES `E2E_BACKEND_DIR` (the authorised
  integration worktree), verifies the candidate's git identity (clean
  tree; `E2E_CANDIDATE_SHA` pins the expected full SHA), and REFUSES
  (exit 2, missing-contract listing) unless ONE backend + ONE database
  serves every required contract: auth, AI, files, `research.chart`,
  `documents.research`, `dataset.csv`, market data, SSE and paper
  missions. Every run — unified or supplemental — writes a
  machine-readable report (candidate SHA, migration heads, registered
  tools with live statuses, provider capability states, per-step results
  with live/fixture/simulated classifications) to `E2E_REPORT` (default
  `/tmp/morgaen-e2e-report-<profile>-<ts>.json`). Stored AI turns render
  the COMPLETE provenance the platform persists: the turn summary, the
  not-persisted note (answers/models/tool calls are not stored on the
  message) AND the per-role typed evidence the platform does persist
  (`specialist_evidence`) — rendered from the stored record, never
  invented. `E2E_PROFILE=
  supplemental` (the default) is peer-compatibility evidence against one
  named worktree — labelled SUPPLEMENTAL, never integrated proof.
- `npm run doctor` (`e2e/doctor.mjs`) — reproducible environment check:
  Node ≥ 18, frontend deps, Playwright Chromium present, and (when
  `E2E_BACKEND_DIR` is set) that the candidate's Python imports
  moneypulator FROM the candidate tree (a user-venv editable install of
  a different tree silently shadowing the candidate is exactly the
  failure it catches), with the candidate's git identity and clean/dirty
  state. Every failure prints an actionable fix.
- The E2E smoke (`e2e/smoke.mjs`) drives the real app in real chromium
  against the real backend (real migrations, real tools/workflows) with
  market data through the real provider code path backed by a local
  deterministic Binance-shaped mirror: **58 steps** across login,
  conversation (math + a real model-backed AI turn when the build serves
  the AI stack), market (incl. provider-outage → circuit-breaker →
  recovery and a real 429 envelope via the fault-injecting mirror, and
  the live SSE stream when the build serves it), alerts, research
  (strategy evidence + the chart-screenshot and document workflows:
  browser-generated PDF with page-anchored AI question, CSV extraction,
  probe-gated dataset validation), paper lifecycle, notifications,
  chart drawing + keyboard operation, mobile audits (360×640, 390×844,
  430×932, ≥44 px touch targets, no horizontal overflow), reduced-motion
  emulation, reload persistence and sign-out. Steps whose platform
  module is absent from the connected build are SKIPPED with a printed
  named blocker — never silently. Live-Binance variants of the platform
  tests exist behind `MONEYPULATOR_LIVE_TESTS=1` (not runnable from this
  sandbox: its shared IP is currently banned by Binance — the WebSocket
  stream path is not banned and was verified live).
- `e2e/offline.mjs` — production build + `vite preview` + a real offline
  context: installable manifest/icons, service worker activation, the
  app shell rendering offline, the honest offline banner, and an API
  call failing offline (proving zero private-data caching).
- `e2e/perf.mjs` — production-bundle measurements against the real
  backend: bundle sizes, FCP/LCP, chart keyboard-pan frame times, route
  navigation cost (click → landmark across all six primary routes), JS
  heap after the loaded workstation, the chart-upload round-trip (real
  files API), and SSE time-to-first-event when the build serves the
  stream (reconnect behaviour is unit-tested: capped backoff 1 s→15 s,
  stale after 20 s). The service worker's never-cache-private-data rule
  (`/api/*`, `/health*` pass through before any cache lookup) is pinned
  by a unit test.
- Accessibility: semantic landmarks, focus-visible styles, keyboard
  operation, Escape-to-close modals with focus moved to the first form
  field (never a button), `prefers-reduced-motion` + in-app override,
  4.5:1 contrast on both themes.

## Deployment notes

- `npm run build` produces static files in `dist/` — serve them from any
  static host. Same-origin serving needs no extra configuration; a
  different origin requires the backend's `MONEYPULATOR_CORS_ORIGINS`
  (see the repo root `.env.example`).
- No secrets belong in this app's storage: the session token is the only
  credential retained, and only in `sessionStorage`.
