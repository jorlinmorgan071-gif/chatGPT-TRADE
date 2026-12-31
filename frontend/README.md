# Moneypulator Workstation (MORGÆN)

The user-facing experience for Moneypulator: a calm, dark-first trading
intelligence workstation with a conversational core, built **only** on the
real platform API (`/api/v1`, see `docs/api-conventions.md` and
`/openapi.json`). Every active control in this app performs a real API
call; every unavailable capability is displayed as exactly that.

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
npm run e2e            # boots the REAL backend + dev server and drives the
                       # full user path in chromium (needs `npx playwright
                       # install chromium` once, and the backend installed:
                       # pip install -e ".[dev]" from the repo root)
```

The dev proxy target defaults to `http://127.0.0.1:8000`; override with
`MONEYPULATOR_API_URL` when the backend runs elsewhere.

## Architecture

```
src/
  api/        typed client: fetch wrapper (error envelope, Retry-After,
              trace ids), endpoint functions, models mirroring the
              platform's OpenAPI schemas
  state/      SessionProvider (auth lifecycle), notification polling,
              UI preferences (the only localStorage data)
  views/      one view per destination (conversation, workspace, missions,
              memory, notifications, system, settings, login)
  components/ shared UI: mission result card, error banners, modal, chips
  styles/     design tokens (dark-first + light), base primitives, shell
e2e/          smoke.mjs — end-to-end path against the real platform
```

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

The platform has **no conversational LLM** (Mission 01 did not claim one),
so the UI never fabricates an assistant reply. Instead:

- **Note mode** stores your message through the real message API and says
  plainly that AI replies are not connected.
- **Research mode** runs the real `research_question` workflow
  (deterministic math evaluation, cross-checked, with optional memory
  recall), then persists the result into the thread as a `tool` message —
  so history survives reload on any device. The expression list is
  auto-detected from your text and always shown for review before running.

### Honest states everywhere

- Market data renders the tool registry's own status: `unconfigured` is
  shown as **"Market data not connected"**, never as working. A quote
  attempt surfaces the server's real 503 envelope (code, message, trace id).
- The risk calculator computes through `POST /tools/math.evaluate/invoke`
  and displays the exact expression evaluated server-side.
- Chart screenshots are validated (PNG/JPEG/WebP ≤ 5 MB) and previewed
  locally; the analysis service does not exist yet, so the panel states
  that and uploads nothing.
- Demo trading: not connected (market-infrastructure mission). Real-money
  trading: disabled — no controls exist for it in this app.
- Notifications/status update by 30-second polling, labelled as polling —
  never presented as streaming.

## Capability classification (engineering honesty)

| Capability | State |
|---|---|
| API-key → session sign-in, whoami, sign-out, session revocation | implemented and tested |
| Conversation create/list/open, message persistence, history restore | implemented and tested |
| Research missions (run, render, persist, mission history/detail) | implemented and tested |
| Memory search/create/correct/delete/export | implemented and tested |
| Risk calculator via `math.evaluate` | implemented and tested |
| Market quote/candles UI | implemented; tools honestly `unconfigured` server-side until the market-data mission lands |
| Notifications list + mark-read | implemented and tested (polling) |
| System view (readiness, agents, tools) | implemented and tested |
| Sessions/API-key management in settings | implemented and tested |
| Chart screenshot analysis | interface only — local validation + preview; backend analysis endpoint does not exist |
| Conversational LLM replies | **not implemented** (platform has none) — shown as not connected |
| Google OIDC | **not implemented** (reserved in platform schema) — no fake button |
| Watchlists, alerts, demo/real trading | **not implemented** — no backend APIs; kept out of active navigation except honest unavailability panels |
| Cross-device sync | conversations/memories/missions are account-sourced via the API; UI preferences are local-only and labelled as such |

## Testing

- 48 unit/integration tests (Vitest + Testing Library) cover the API
  client's envelope handling, session lifecycle, conversation lifecycle
  incl. mission runs and failure paths, memory CRUD with confirmations,
  workspace honest states, navigation routing and keyboard accessibility
  (focus, Enter activation), and API-failure rendering.
- Responsive layout is CSS-driven; the e2e smoke additionally drives the
  built app in real chromium and exercises the full login → conversation →
  mission → reload → sign-out path against a real backend with real
  migrations.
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
