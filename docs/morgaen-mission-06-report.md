# MORGÆN — Mission 06 Engineering Report
## Unified Workstation & End-to-End Integration

Branch `agent/morgaen-experience` · Report date 2027-01-01 · Independently buildable on this branch.

---

## 1. Baseline (recorded before editing, per the delivery rules)

| Item | Value |
|---|---|
| Branch | `agent/morgaen-experience` |
| Local HEAD at start | `f0840c35ca67bdb9e42564b5b810683960914143` (== remote, clean tree) |
| Remote HEADs (start, post-fetch) | Lin `7a33d94` · Zhimski `730f6ce → 25eca0b` · Eurelia `a467e28 → fb42950` · main `667a7a5` (unchanged — **no lead integration exists**) |
| Baseline gates | backend ruff ✓ / mypy ✓ (101 files) / pytest exit 0 · frontend eslint ✓ / tsc ✓ / vitest **175/175** (21 files) / vite build 102.8 kB gzip |
| Scripts | `npm run lint / typecheck / test / test:watch / build / dev / preview / e2e` (frontend/package.json) |

Peer changes this mission (all inspected read-only, never merged):

- **Eurelia `a467e28 → fb42950`**: OANDA REST-v20 PRACTICE provider (`87d3175`); cross-provider semantics matrix + Frankfurter execution bar + semantic failover (`4e9b041`); **SSE schema v2 + mid-stream re-auth** (`e7feb60`); paper-fill audit trail / feed realism / self-test CLI (`fb42950`). Her suite: **green** (exit 0, her worktree).
- **Zhimski `730f6ce → 25eca0b`**: **chart-analysis vertical slice `research.chart`** consuming Lin's file-intelligence contract (`42bb565`); **document extraction adapter + deterministic formula-verification engine** (`487464c`); robust strategy evaluation report (`e135a82`); portfolio risk summary (`5c73787`); strategy research workflow + tool-selection contract (`01ec245`); report (`25eca0b`). His suite: **green** (exit 0, his worktree).
- **Lin `7a33d94`**: unchanged from Mission 05. His suite: **green** (exit 0, his worktree).

**Peers advanced again while this mission was completing** (read-only, re-inspected before handoff): Eurelia `fb42950 → 494dad4` — her `a5eb782` fix emits the heartbeat `connected` flag **lowercase per the published contract, citing this branch's `marketStream.ts` as the published parser** (bidirectional contract alignment confirmed; this client already matches); `304037e` adds a market/stream contract v1.2 catalogue, latency+credential health, replay injection (additive — no wire change to the v2 events this client parses). Zhimski `25eca0b → 6d2bc18` — `research.chart` gained **explicit `vision_consent` (default false: without consent the image never leaves local deterministic processing)** plus the provider's `routing_disclosure` surfaced in the response; **re-bound in this branch** (the canonical chart flow now passes consent only from the user's action on the disclosed banner and renders the routing disclosure verbatim — otherwise this UI's disclosure would have become a false claim). `documents.research` unchanged. Lin `7a33d94 → 99cf7e1` (contract catalogue, tenancy proofs, integration harness — no change to the contracts bound here).

---

## 2. Integration matrix — UI workflow → canonical contract (exact SHAs)

Legend: **L** = verified live against the owner's running build · **C** = deterministic offline contract test (exact wire shapes) · **E2E** = browser end-to-end. Permission names are the platform's own.

| # | UI workflow | Endpoint / tool (owner @ SHA) | Schema | Permission | Status/error behaviour verified | Tests |
|---|---|---|---|---|---|---|
| 1 | Sign-in / whoami / sessions / keys | `POST /auth/sessions`, `GET /auth/whoami`, session+key CRUD (Lin `7a33d94`) | `SessionCreated`, `Whoami`… | api key / session | 401 → forced sign-out | C + E2E |
| 2 | Conversations + history | `POST/GET /conversations`, `GET /conversations/{id}/messages` (Lin `7a33d94`) | `Conversation`, `Message` | `conversations:*` | ownership 404 | C + E2E |
| 3 | AI conversation (send/cancel/retry, roster, turns) | `POST /ai/conversations/{id}/agent-turn`, `GET /ai/models`, `GET /ai/turns` (Lin `7a33d94`) | `AgentTurnResponse` incl. `risk_veto`, specialist `evidence` (typed at `7a33d94`) | `tools:invoke/read` | `ai_*` error taxonomy; abort keeps draft; roster-unreachable ≠ empty-roster (§4) | **L** + C + E2E |
| 4 | Historical provenance | message metadata (Lin `7a33d94`: roles_used, planner_reasoning, disagreement, partial_failures, trace_ids, risk_veto) | stored summary | — | summary-only honesty note; per-specialist detail not persisted by the platform (open request R2, M05) | C |
| 5 | File upload / list / purge | `POST/GET/DELETE /files` (Lin `7a33d94`) | `StoredFile` (sha256, expiry) | `files:write/read` | validation + retry-keeps-file | **L** + C + E2E |
| 6 | Chart screenshot — **canonical** | tool `research.chart` (Zhimski `25eca0b`, re-verified `6d2bc18` — vision now consent-gated; resolves Lin's `file.image.analyze` BY NAME) | `ResearchChartResponse`: stages, ocr, vision_observations (+ `routing_disclosure`), candidates, 7 evidence classes, `deterministic_ta`, guarantees, agent workflow; input `vision_consent` (default false) | `tools:invoke` (+ nested `files:read`) | probe (registered AND operational); 404/422/503 honest; unavailable → labelled layered fallback; consent passed only from the disclosed banner action | C (+ probe **L**: `unavailable` on Zhimski's build, absent on Lin's) |
| 7 | Chart screenshot — layered fallback | `file.image.analyze` (Lin `7a33d94`) + `chart.parse` (Zhimski `730f6ce`) | `ImageAnalysis` (+`routing_disclosure`), `ChartObservation` | `tools:invoke` | OCR ground truth; vision opt-in + disclosure; ambiguity → user confirmation | **L** + C + E2E |
| 8 | Documents — **canonical** | tool `documents.research` (Zhimski `25eca0b`; nested `file.list` + `file.pdf/document.extract`) | `DocumentsResearchResponse`: anchored claims (contract terms / strategy rules / formulae with page/sheet/row/line locators), claim counts, injected passages, verification (term verdicts, **sizing gate**, `formula_verifications` = deterministic parse+bind+evaluate) | `tools:invoke` (+ nested) | probe; verification needs a caller-supplied instrument spec (explicit form) | C (+ probe **L**) |
| 9 | Documents — extraction fallback | `file.pdf.extract` / `file.document.extract` (Lin `7a33d94`) | `PdfExtraction` / discriminated `DocumentExtraction` | `tools:invoke` | scanned pages OCR'd + marked; wrong-mime guidance | **L** + C + E2E |
| 10 | Dataset validation | `dataset.csv` / `dataset.xlsx` (Zhimski `730f6ce`) | import summary (provenance sha256, columns, timezone, gaps, precision, volume, classification `is_live_market_data:false`) | `tools:invoke` | precise rejections (aliases, row-level timestamps) | **L** (M05) + C + E2E probe-gated |
| 11 | Document-research AI turn | `POST /ai/conversations/{id}/agent-turn` with file id (Lin `7a33d94`) | as #3 | `tools:invoke` | specialist cites page anchors; external-routing disclosure | **L** + E2E |
| 12 | Market quote / candles / health | `market.quote` / `market.candles` / `market.health` (Lin `7a33d94`; Eurelia `fb42950` adds `quote_type`/`executable_pricing`/`intraday`/`stream_layer`/`stream`) | `MarketHealth` extended | `market:read` | outage → breaker `degraded/circuit_open` → 30 s-cooldown recovery; real 429 envelope; semantics chips rendered from the platform's own fields | C + E2E (fault-injecting mirror) |
| 13 | **Live stream (SSE v2)** | `GET /market/stream` (Eurelia `fb42950`, `e7feb60`) | v2 events: `schema_version`, `provider`, `quality` (live/historical), `gap`, `update_id`, `stale`, `age_seconds`; heartbeat `connected= provider= last_message_at=` | `market:read` via Authorization **header** | **mid-stream re-auth**: revocation ends the live feed (verified: 13.1 s after revoke, events flowing); reconnect → 401 → `expired` phase, no loop, no fallback data; 404 → prerequisite; 429 → stream cap | **L** + C + E2E (Eurelia build) |
| 14 | Background jobs | `POST/GET /mission-jobs` + cancel (Lin `7a33d94`) | `MissionJob` | `orchestrator:run` | queued→running→succeeded/failed/cancelled; attempts; overdue from `next_run_at` | C + E2E (real worker) |
| 15 | Price alerts | `alerts.rule.*` (Lin `7a33d94`) | platform alert contract | `market:read` | trigger → notification fan-out | C + E2E |
| 16 | Paper trading | `demo.account.create/list`, `demo.mission.*` (Lin `7a33d94`; Eurelia `fb42950` validates `MissionConfig` + `InstrumentSpec`, both `extra="forbid"` — requires instrument, timeframe, risk_pct, full instrument contract) | M03 paper contract + M06 full mission config (see §4a) | `demo:trade` | honest engine-not-registered + no-broker gating (Lin); **internal PAPER venue, real catalog engine, strict config validation (Eurelia — live-verified this mission: mission created paused, tick kept cadence, completed)**. Remaining divergence for the lead: which extra surface (`demo.order.*`, `risk.emergency_stop`, the venue itself) to integrate | C + E2E (**both builds live**) |
| 17 | Memories | `/memories` CRUD + export (Lin `7a33d94`) | `Memory` | `memory:*` | — | C |
| 18 | Notifications (in-app) | `GET /notifications`, read (Lin `7a33d94`) | `Notification` | `notifications:*` | polling, labelled; **no push UI** (no fake capability) | C + E2E |
| 19 | Watchlist | **no platform contract** | — | — | local-only drafts, explicitly labelled | C |

**Named blockers (nothing was faked to work around them):**

- **B0 (mission-defining): no integration candidate exists.** `main` is still the initial commit; no branch registers Lin's file layer together with Zhimski's research tools (verified live: `research.chart`/`documents.research` are `unavailable` on Zhimski's build — no `file.image.analyze` — and absent from Lin's), and no build serves the SSE endpoint beside the AI/files stack. The E2E suite therefore runs against **Lin `7a33d94` as the richest single candidate** (twice consecutively, §5) with probe-gated steps that SKIPPED with printed blockers, plus a dedicated run against **Eurelia `fb42950`** exercising the SSE v2 steps live. The canonical research paths are unit-tested against the exact `25eca0b` shapes and their probe/fallback behaviour is live-verified on both owner builds; they will light up on the first integrated build without a frontend change.
- **B1** dataset/chart tools not in any single build with the file layer (as above).
- **B2** live REST market data from this sandbox is Binance-IP-banned (until ≈2027) — the documented `MONEYPULATOR_MARKET_DATA_BASE_URL` mirror is used for E2E (fixture use explicit and separate; the WebSocket/SSE path is NOT banned and runs live).
- **B3** Eurelia's paper-tool surface diverged from Lin's M03 contract. **The mission-config half is resolved this mission**: `demo.mission.create` now receives the FULL `MissionConfig` (instrument, timeframe, risk fraction, complete instrument specification) — validated live against her strict `extra="forbid"` models AND stored verbatim by Lin's build; both E2E runs are green. The remaining half is the lead-architect decision: which extra surface (`demo.order.*` order tools, `risk.emergency_stop`, the internal PAPER venue itself) the integrated build ships. The UI binds the tool names both builds share (`demo.account.*`, `demo.mission.*`, `risk.limits.*`).
- **B4** watchlist persistence has no backend contract (typed request R1, M05) — local-only, labelled.
- **B5** `research.strategies` / `research.strategy` (Zhimski `25eca0b`, operational on his build) are not yet surfaced in the UI — recorded here as the known gap rather than half-wired.

---

## 3. Server vs browser-local persistence matrix

| Data | Persisted where | UI label |
|---|---|---|
| Conversations, messages (incl. AI provenance metadata) | **server** (per-user) | — |
| Mission results + background jobs | **server** | — |
| Memories (+ export) | **server** | — |
| Notifications | **server** (polling, labelled) | — |
| Sessions / API keys | **server**; session token in sessionStorage | — |
| Uploaded files | **server**, with expiry (`expires_at` shown) | retention boundary stated |
| Alert rules, paper accounts/missions (Lin build) | **server** | — |
| Persisted market observations | **server** (feeds research.chart's TA) | provider + candle count shown |
| Watchlist | **browser-local only** | “local-only draft” chip + contract-request note |
| Chart drawings (levels/trendlines) | **browser-local only** (tab-local drafts) | labelled, never claimed synced |
| Theme / motion preferences | **browser-local only** | “stored locally on this device only” |
| Service-worker cache | **shell + hashed assets only** — `/api/*` and `/health/*` never cached | offline banner states what works |

Cross-device claims: none of the local rows are presented as synchronised. **Google sign-in and push notifications are not shown anywhere** (verified by grep + review): the platform reserves OIDC in schema only, and no delivery service exists.

---

## 4. Conversation-workflow specifics (§2 of the directive)

- Send/cancel/retry with duplicate-submission guards; abort (“stop waiting”) refreshes the thread (the server may finish the turn) and keeps the draft; failures surface the platform's `ai_*` codes verbatim.
- Historical retrieval renders every provenance field the platform persists (roles, planner reasoning, disagreement, partial failures, trace ids, risk veto) and states plainly what is NOT persisted (per-specialist detail) — unavailable data is never presented as empty.
- **Unavailable ≠ empty, enforced**: roster-unreachable renders “AI replies are in an unknown state right now … reported as unknown, not as a definite absence” (distinct from “no eligible free model”); turn records distinguish “No AI turns recorded yet” from “Turn records unavailable: …”. Unit-tested.
- The live turn renders inline with FULL provenance (specialists, typed evidence, risk veto), deduped against the stored summary message.

### 4a. Mission-config form — one payload, two real contracts

The two platform builds validate `demo.mission.create`'s `config` differently: Lin `7a33d94` stores the dict verbatim; Eurelia `fb42950` validates it against `MissionConfig` (pydantic, `extra="forbid"`) which requires `instrument`, `timeframe` (pattern `^(1m|5m|15m|30m|1h|4h|1d|1w)$`), `risk_pct` (0 < x ≤ 1) and a complete `instrument_spec` (Zhimski's `InstrumentSpec`, also `extra="forbid"`: symbol pattern, asset class, base/quote for forex+crypto, contract size, tick/pip/lot grid, volume bounds, precisions, account currency, conversion rate when quote ≠ account currency, plus coherence rules — pip an integer multiple of tick, volume grid reachable). The platform never guesses a spec — neither does the UI:

- the mission form collects **every** field: timeframe select, risk-per-trade percent (sent as the fraction the platform requires), and a full instrument-contract fieldset with **editable presets** for two real standard contracts (BTCUSDT Binance-spot, EURUSD standard lot);
- the spec's symbol follows the instrument field (one source of truth);
- client-side pre-flight mirrors the platform's published coherence rules with **exact BigInt decimal arithmetic** (no float rounding) — and the server remains the authority: its precise 422 message renders inside the form and the modal stays open for correction (unit-tested);
- decimal fields are sent exactly as typed (string form — the platform parses `Decimal`; no binary-float artifacts are introduced);
- the default form state is already a valid config, so the minimal E2E path (name → create) exercises the full contract on both builds.

---

## 5. Unified E2E (§7 of the directive) — commands and results

```bash
# Integration candidate = Lin 7a33d94 (richest single build; recorded SHA):
cd frontend && E2E_BACKEND_DIR=/tmp/lin-backend \
  E2E_PYTHON=/tmp/lin-backend/.venv/bin/python node e2e/smoke.mjs   # ×2
# SSE v2 + internal PAPER venue live verification (Eurelia fb42950;
# E2E_DEMO_BROKER enables her documented paper-simulated venue — without
# it the platform honestly reports "no demo broker adapter configured"):
cd frontend && E2E_BACKEND_DIR=/tmp/eurelia-backend \
  E2E_PYTHON=/tmp/eurelia-backend/.venv/bin/python \
  E2E_DEMO_BROKER=paper-simulated node e2e/smoke.mjs
```

- **Run 1 (Lin candidate, `m06-e2e-lin6.log`): PASSED — 53/53 steps green, exit 0**
- **Run 2 (Lin candidate, immediately consecutive, `m06-e2e-lin7.log`): PASSED — 53/53 steps green, exit 0**
- **Eurelia run (`m06-e2e-eur4.log`, venue enabled): PASSED — 46/46 steps green, exit 0.** Live on her build this run: SSE schema v2 (provider/quality from real Binance klines), the full paper mission lifecycle against her strict `MissionConfig` validation and internal PAPER venue (created paused with the platform's own `engine available` state and `internal PAPER venue (SIMULATED execution; …)` gate rendered verbatim → resumed → ticked (cadence kept — the mission stayed running) → paused → cancelled → `completed`), outage/recovery/429 envelopes, the mobile and persistence audits. The AI/files steps skipped with printed blockers (her build serves neither module — B0).
- (An earlier identical triple — `lin4`/`lin5`/`eur3`, same step counts, all exit 0 — ran on the tree before the `vision_consent` re-bind to Zhimski's `6d2bc18`; the numbers above are from the FINAL tree.)
- Step coverage vs the directive's journey list: sign-in/auth ✓ · conversation with tool use (real model-backed turn) ✓ · chart upload + analysis (live OCR; canonical step probe-gated) ✓ · PDF anchored Q&A (browser-generated PDF + real specialist turn) ✓ · spreadsheet validation (probe-gated on the candidate; live-verified on Zhimski's build in M05 + unit contract tests) ✓ · market stream reconnect/stale (live on Eurelia; v2 fields asserted) ✓ · paper mission status (**live on both builds**) ✓ · provider outage + recovery + 429 ✓ · mobile upload (430×932 file selection) ✓ — plus the carried 360×640 / 390×844 / reduced-motion / keyboard / no-overflow audits.
- Fixture policy: the Binance-shaped mirror is labelled in every output line; live-provider evidence (SSE, z-ai turns, OCR, vision) is real and captured in the artifacts below. The harness removes its temporary database directory only after a fully green run (failed runs keep it for debugging).

---

## 6. Gate ledger (this mission, per commit — all green at handoff)

| Commit | Scope | eslint | tsc | vitest | build | E2E |
|---|---|---|---|---|---|---|
| `9e2df84` | SSE v2 + provider semantics | ✓ | ✓ | 185/185 | 108.8 kB gz | — |
| `620f213` | canonical chart + document research | ✓ | ✓ | 185/185 | 108.8 kB gz | — |
| (this report's commit) | unavailable≠empty + stream status re-emission + full mission-config form + vision_consent re-bind (Zhimski `6d2bc18`) + E2E extensions + docs | ✓ | ✓ | 193/193 | 111.71 kB gz | Lin 53/53 ×2 consecutive (exit 0) + Eurelia 46/46 (exit 0) |
| every commit | backend tree untouched by design; platform gates re-run at handoff: ruff ✓ mypy ✓ (101 files) pytest exit 0 | | | | | |

Accessibility/performance (carried from M05 measurements, re-verified this mission): 360×640 / 390×844 / 430×932 audited in E2E; ≥44 px touch targets; keyboard chart operation; reduced-motion honoured; WCAG AA contrast token-tested. Bundle at handoff: **111.71 kB gzip** (`vite build`, 394.28 kB raw JS + 5.78 kB gzip CSS).

---

## 7. Live evidence captured (2027-01-01)

- SSE v2 frames verbatim (Eurelia `fb42950`): `schema_version: 2`, `provider: "binance"`, candle `quality: "live"` → `"historical"` on completion, `gap: false` — `/tmp/sse2-capture.txt`, `/tmp/sse2-capture2.txt`.
- Mid-stream re-auth: API key revoked while streaming → **stream ended 13.1 s later** (within the 15 s heartbeat cadence, events still flowing); reconnect → **401** — measured live, matching the client's `expired` handling.
- Probe semantics live: Lin `7a33d94` — `research.chart`/`documents.research` absent, `file.image.analyze` present, SSE 404; Zhimski `25eca0b` — both research tools registered with status `unavailable` (needs the file layer), `research.strategies`/`research.strategy` operational.
- Paper venue live (Eurelia `fb42950`, `E2E_DEMO_BROKER=paper-simulated`): mission creation validated against her strict `MissionConfig`/`InstrumentSpec` (`extra="forbid"`) and accepted with the full config; the mission card rendered the platform's own `engine available` state and `internal PAPER venue (SIMULATED execution; deterministic first-party simulator - NOT an external broker; fills are paper_simulated_fill)` gate verbatim; one explicit tick ran with mirror candles and kept the mission's cadence (running) — the follow-up pause/cancel transitions succeeded, terminal state `completed`.
- E2E screenshots: `/tmp/morgaen-e2e-shots/` (login → AI turn → market + outage/429 → live stream v2 → chart workflow → PDF research → paper → mobile).

## 8. Open requests to peers (carried + new)

- **R1 (Lin, M05)** watchlist CRUD — unchanged; local-only until it exists.
- **R2 (Lin, M05)** persist full specialist detail (or `GET /ai/turns/{trace_id}`) — unchanged.
- **R6 (Zhimski, new)**: register `research.chart`/`documents.research` in the integrated build (they self-report `unavailable` without Lin's file layer); consider accepting `opened_at` as a timestamp alias in `dataset.csv` (M05 R3c, still open).
- **R7 (Eurelia, new)**: confirm whether quote (bookTicker) events fan out on timeframe-subscribed streams (none observed live across two captures; the UI renders them when present and claims nothing else). The mission-config half of the paper divergence (B3) is resolved this mission — the UI now sends the full `MissionConfig` her build validates; the remaining lead decision is which extra tool surface (`demo.order.*`, `risk.emergency_stop`, the internal PAPER venue) the integrated build ships.
