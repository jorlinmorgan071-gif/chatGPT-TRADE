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

### Request serialization (platform accommodation)

The platform's SQLite persistence is single-writer and its API commits
request transactions at dependency teardown — after the response phase.
Two concurrent writing requests can therefore deadlock the server (one
holds the write lock across its response awaits while the other
busy-waits for the lock inside the event loop; reproduced and
root-caused with py-spy during Mission 03). Until the server-side fix
lands, this client issues at most one request at a time (FIFO, with a
15-second stall release). The full evidence and proposed backend fixes
are in the Mission 03 engineering report.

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
| Conversational AI replies (multi-agent agent-turn) | implemented and tested — roster-gated on free models, provenance rendered from the recorded turn, abort/retry supported; live model-backed E2E against the z-ai CLI environment |
| Market provider health (provider, state, circuit breaker, clock drift) | implemented and tested — honestly labelled REST polling, never a stream |
| Candle chart from real `market.candles` (zoom/pan/crosshair, forming-candle marker) | implemented and tested |
| Bid/ask/mid/spread from real `market.quote` | implemented and tested |
| Price alert rules (create/list/evaluate) | implemented and tested — exactly the operations the backend exposes; disable/delete absent because the platform does not offer them |
| Paper accounts (create/list) | implemented and tested — SIMULATED labels everywhere |
| Paper missions (create paused / resume / pause / tick / cancel) | implemented and tested against the real state machine, including the honest engine-not-registered and no-broker gating |
| Risk limits display | implemented and tested |
| Async mission jobs list | implemented (worker must run for execution; displayed truthfully) |
| Memory search/create/correct/delete/export | implemented and tested |
| Notifications list + mark-read (incl. alert-trigger fan-out) | implemented and tested (polling) |
| System view (readiness, agents, tools) | implemented and tested |
| Sessions/API-key management in settings | implemented and tested |
| Risk calculator via `math.evaluate` | implemented and tested |
| Order submission (paper or real) | **not available**: the platform ships no demo broker driver (`BROKER_ADAPTERS` is empty) and real-money trading is forbidden — no order controls exist in this app |
| Chart screenshot analysis | interface only — local validation + preview + quality-preparation guidance; no backend analysis endpoint exists |
| Document reading (PDF/TXT/MD/DOCX/CSV/XLSX) | **intentionally unavailable** — no backend contracts; explicit prerequisite stated, nothing uploaded |
| Model/provider visibility | implemented and tested — `/ai/models` roster (free-tier gate mirrored, paid excluded) + `/ai/turns` recent records |
| Google OIDC | **not implemented** (reserved in platform schema) — no fake button |
| Live market streaming | **does not exist** — the platform polls REST; every surface says so |
| Cross-device sync | conversations/memories/missions are account-sourced via the API; UI preferences are local-only and labelled as such |

## Testing

- 134 unit/integration tests (Vitest + Testing Library) cover the API
  client (envelope handling, request serialization), session lifecycle,
  conversation lifecycle incl. math, strategy and background-job runs
  and failure paths, chart geometry math (incl. pinch factor and price
  round-trip), candle-chart interaction (keyboard, drawings, provenance),
  agent timeline/registry, evidence-card honesty (verbatim
  no-probability note), market/research/paper views, memory CRUD,
  honest unavailable states, WCAG contrast verification for both themes,
  navigation routing and keyboard accessibility, and API-failure
  rendering.
- The E2E smoke drives the real app in real chromium against the real
  backend (real migrations, real tools/workflows) with market data
  through the real provider code path backed by a local deterministic
  Binance-shaped mirror: 34 steps across login, conversation, market,
  alerts, research, paper lifecycle, notifications, chart drawing +
  keyboard operation, 390×844 and 360×640 viewports, reduced-motion
  emulation, reload persistence and sign-out. Live-Binance variants of
  the platform tests exist behind `MONEYPULATOR_LIVE_TESTS=1` (not
  runnable from this sandbox: its shared IP is currently banned by
  Binance).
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
