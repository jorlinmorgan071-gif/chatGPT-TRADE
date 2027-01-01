# MORGÆN — Mission 10 Engineering Report
## Unified Workstation Acceptance · Exact Branch Freeze · Resilient User Journeys

Branch `agent/morgaen-experience` · Report date 2027-01-02 · Independently buildable on this branch.

> **Control boundary honoured:** no branch creation, merge, cherry-pick, rebase, force-push, deletion, or main modification was performed. No authorised integration candidate exists (main is still the initial commit); owner approval for candidate assembly has not been given and was not inferred. This mission produced evidence and a corrected execution packet only.

> **Branch tip at handoff (unambiguous):** final content commit `6da8ce1` (`6da8ce1bd25dac8416751da894b1f2dda18dd4b6`); the branch tip is that commit plus only this report's own documentation commits. The pushed remote equals the local tip, clean tree — verified immediately after push and stated verbatim in the handoff summary.

---

## 1. Baseline and exact-branch-freeze verification (workstream 1, recorded before editing)

| Item | Value |
|---|---|
| Branch | `agent/morgaen-experience` |
| Local HEAD at start | `b4938d13b95e39b54349bfdd7771dc29695892a8` == `origin/agent/morgaen-experience` (fresh fetch, not inferred from the M09 report), clean tree — 0 dirty files |
| Fetch command + timestamp | `git fetch origin --prune` via transient credential helper (deleted immediately after) · **2027-01-01T21:41:24Z** |
| Mission 09 content commits, full SHAs (all verified ancestors of HEAD) | `c73bc12fcacc85dff3c1c0a46c93ddc2246d7d19` · `2a257d4432191fd9f322d355aeb135e024d92d01` · `1cef7a008ff1d7b4e6f4d236e284998c3b167dac` |
| Files changed since `5490df5` | exactly the Mission 09 set (verified by `git diff --name-only 5490df5..b4938d1`): LiveMarketPanel + test, PaperView + tests, endpoints.ts, research.ts, StrategyResearch.tsx, e2e/smoke.mjs, README, the M09 report — nothing else, nothing missing |
| Remote content check | remote == local at `b4938d1`, so the remote contains all final M09 E2E harness changes (orphan-proofing, worker env propagation, stall-proof wire capture), the paper-safety UI, quotes-only SSE, and the strategy sensitivity rendering — **nothing was local-only; nothing required a stop-and-report** |
| Peer tips at start (post-fetch, read-only) | Lin `1e135a708c8c31799a227fa91c8109446bdccc37` · Zhimski `a1c409e7253b0cb90c8942d2bbc60503553ca736` · Eurelia `60830a5c343294d631dfb8e30e2e1747ddd714e4` · main `667a7a53966e8aae8847cb0856a1cefedeec502e` (initial commit) |
| Peer movement during the mission | **none until handoff** — re-fetched 2027-01-01T22:05:21Z: all four tips identical. **Handoff-time re-inspection (post-push fetch, 2027-01-01T22:26:10Z): Eurelia advanced `60830a5 → b37b6b07464d026a66a175a013d1f7ad8de4cf12`** — regression tooling + docs only (F2: migration-ancestry acceptance, PG boundary/upgrade tests, integration-readiness docs); **zero `src/` changes**, so no tool contract, runner semantic, migration revision, or the documented stale-data defect is affected — nothing in this report's disclosures is falsified. Lin, Zhimski and main unmoved. The SHAs this mission inspected and tested against remain those in §1. |
| Environment | node v24.24.0 · Python 3.12.16 |

**Doctor (before any work):** the sandbox had been recycled again — Playwright Chromium missing, /tmp worktrees and the user-venv editable install wiped (all caught by `npm run doctor`); repaired (`npx playwright install chromium`, worktrees re-pinned at the §1 SHAs, `uv venv` + `uv pip install -e ".[dev]"` per worktree + repo venv). Doctor green afterwards. No test was altered to accommodate the environment.

---

## 2. What shipped (commits `322e922`, `be53346`, `4cd0084`, `b0b627f`, `6da8ce1`)

### 2a. Failure-recovery fix: the Mission 09 quota cascade, root-caused and closed (§4)

Root cause (from M09's kept evidence): the client's write queue is a strict FIFO (`enqueueWrite`), so a stalled agent-turn POST starved every later write — the composer stayed busy and blocked later strategy/document actions.

- **Bounded cancellation**: `sendAI` now runs under a 5-minute abort bound (`TURN_TIMEOUT_MS = 300_000`) — deliberately generous versus observed 90–160 s real turns, so **provider latency is never hidden**; the bound only guarantees release. On timeout: the request is aborted, the composer is released in the `finally` path, the thread is refreshed, and a visible notice states that the draft is preserved, the queue is released, and retrying makes sense when a model is reachable.
- **Roster truth after failure**: provider failures and timeouts now call a new `AIStatus.refresh()`, so the governance chips show the platform's LIVE state (circuit open / degraded) after a failed turn instead of a stale healthy roster.
- **No shortcuts**: no timeout shortening to mask latency, no paid fallback (none exists in code), no synthetic responses.
- Regression-tested at the mechanism level: the auto-cancel test drives a never-resolving turn to the bound, asserts the notice, the thread refresh, the preserved draft, and — via a direct `enqueueWrite` probe — that the queue really accepts the next write. A second test arms the roster chain before render and asserts the degraded/circuit-open chips after a real `ai_rate_limited` failure with the platform's own message.
- **Emergency-stop dialog a11y (§5)**: the reason field receives focus on mount and Escape closes — keyboard-safe; tested.

### 2b. Provider-state-aware E2E (§3)

The AI journeys now read the platform's own roster to decide routability (`free_tier ∧ reachable`, exactly the backend router's rule): live turns run only when a free model is actually routable; otherwise the turn steps become **recorded skips carrying the platform's exact per-model states** — never a fabricated pass, never a fixture answer. The cancellation-recovery journey covers BOTH honest provider states: the stall branch (cancel a pending turn — the M09 cascade regression) and the blocked branch (composer gate disabled with the honest notice, no paid fallback offered, note writes still complete — the recoverable composer, i.e. the §3 quota-exhaustion negative). Plus: a `stale` mirror fault mode (klines anchored 6 h in the past), a stale-data negative journey, and a cross-user file-read tenancy probe.

### 2c. Single-backend acceptance matrix (§2) — `docs/morgaen-mission-10-acceptance-matrix.md`

Authored BEFORE the candidate exists, every row enumerated from the peers' live registries (each backend booted via `create_app(run_migrations=True)`; tools/migrations/tables read back from the running app — never from reports): the **70-tool union** with owner deltas (Lin-only 4 `file.*`; Eurelia-only 5 `market.stream.*`/`demo.mission.start`/`demo.mission.performance`; Zhimski-only 14 research/dataset/document/chart/forward/portfolio tools; 47 shared), the full REST/SSE endpoint map, provider + worker env vars, the **32-table database union**, the exact migration chains (**three divergent heads off the shared trunk `7ea7be7dc5ee → fdd0a4f2b791 → 1c9198287f6e → f9897e0e42ab`** — the blocking collision), cross-peer dependencies (Zhimski's `file_id` tools consume Lin's file intake; Eurelia's `demo.mission.start` schedules into Lin's `mission_jobs` queue; `paper_fills` belongs to Eurelia's paper venue; the two evidence-key spellings are deliberately NOT aliased), expected honest capability states, and the explicit owner decisions required before assembly. No assembly is performed or authorised by it.

---

## 3. Candidate defect found and documented (not fixed — Eurelia's source, not mine to change)

**Eurelia's tick pipeline guards future skew but not staleness**: `MAX_FUTURE_SKEW_SECONDS = 5.0` rejects data from the future, yet a market window frozen in the PAST still drives a new tick (no staleness bound). Reproduced this cycle with the mirror's `stale` fault mode (klines anchored 6 h back): the worker happily ticked on the frozen window. The E2E asserts what the platform GUARANTEES today — repeated ticks on a frozen window are honest duplicates (`{duplicate: true, recorded_outcome}`), so no double execution occurs — and the missing staleness bound is recorded in the acceptance matrix as a defect the candidate should close (recommend a `MAX_STALENESS_SECONDS` mirror of the skew guard). Disclosed to the owner in §8.

---

## 4. Commands and gates (exact, post-commit per commit)

| Commit | Purpose | Post-commit commands (all exit 0) |
|---|---|---|
| `322e922` | bounded turn cancellation + roster refresh + timeout notice + dialog a11y | `npx eslint src` ✓ · `npx tsc --noEmit` ✓ · `npx vitest run` **220/220** (23 files) · `npx vite build` **116.64 kB gzip** |
| `be53346` | provider-state-aware AI journeys + stale mirror + tenancy file probe | `node --check e2e/smoke.mjs` ✓ · `npx eslint e2e/smoke.mjs --no-ignore` ✓ |
| `4cd0084` | acceptance matrix (docs only) | no code gates; content verified against the live peer registries at the §1 SHAs |
| `b0b627f` | fix: strict-mode `exact:true` + honest 405 cross-user shape | `node --check` ✓ · `npx eslint e2e/smoke.mjs --no-ignore` ✓ |
| `6da8ce1` | fix: Playwright-correct busy-banner wait | `node --check` ✓ · `npx eslint e2e/smoke.mjs --no-ignore` ✓ |

**Backend gates: not re-run — backend source untouched this mission.** Verified: `git diff --name-only b4938d1..HEAD` touches only `frontend/` and `docs/`. Last backend-gated tree: `b4938d1` (M09: ruff ✓ · mypy ✓ 101 files · pytest exit 0; repo root `/home/z/projects/trade-gpt/work/repo`).

Environment gate before all work: `npm run doctor` → Chromium + worktrees + venvs missing after the recycle → repaired → doctor exit 0.

---

## 5. E2E evidence (all runs on this session's trees; every report machine-readable, `e2e-logs/m10-*.json`)

**The twice-requirement — full suite twice against the EXACT final tree (`6da8ce1`, both runs):**

| Run | Backend profile | Result |
|---|---|---|
| `m10-final3-lin` | Lin `1e135a7` supplemental | **PASSED — 61/61 steps green, 6 skips, exit 0.** Both live AI turns answered with wire-level evidence (`observed_facts`/`deterministic_calculations` on every specialist with evidence) — the platform's z-ai free models were reachable this cycle; the cancellation-recovery journey ran its stall branch for real (turn sent → cancelled → composer released → note write completed through the previously-starving queue); cross-user tenancy incl. the file probe; CSV/PDF anchored extraction + the anchored document turn; historical provenance reload. |
| `m10-final4-eur` | Eurelia `60830a5` supplemental (`E2E_DEMO_BROKER=paper-simulated`) | **PASSED — 57/57 steps green, 6 skips, exit 0.** The complete paper-safety lifecycle on the internal PAPER venue: mission create → Start (worker) → real worker tick (observation → decision → honest WAIT) → emergency stop with reason → runner halt with the guardian's exact reason → clear → resume → duplicate tick acknowledged → pause → cancel; candle SSE (v2 fields) AND quotes-only bookTicker SSE as separate journeys; the stale-data negative (frozen window ⇒ honest duplicates, no new execution); restart recovery. |

**Supporting runs (same session, disclosed exactly):** `m10-eur1/2` (57/57 ×2, exit 0) ran on the pre-commit working tree — `frontend/src` bytes identical to the final tree; the harness predates the provider-state-aware edit, whose changed paths are provably unreachable on Eurelia's build (`aiLive=false`, no uploaded file). `m10-final-eur` (57/57, exit 0) ran on `4cd0084`.

**Honest failure ledger (nothing hidden, all root-caused):** `m10-final-lin` failed 2 steps and `m10-final2-lin` failed 1 — **all three were harness bugs I introduced this mission, not platform defects**, each root-caused from the machine report and fixed in `b0b627f`/`6da8ce1`: (1) a send click without `exact:true` resolving to both the `✦ Ask AI` toggle and the `Ask AI` button (strict-mode violation); (2) the cross-user file probe asserting 404 where Lin's build has no per-file GET route at all — 405 method-not-allowed is the honest, STRONGER isolation (no read API to leak through); the assertion now fails only on a 2xx leak; (3) a testing-library method (`page.queryByText`) used on a Playwright page — a line unreachable until this session (the journey is skipped on builds without AI routes and the earlier run failed before reaching it). The live-AI evidence in those runs (both turns PASSED) is valid — the failures were in later, separate steps.

**Unified-profile refusal, re-demonstrated on the final harness:** `E2E_PROFILE=unified` against Lin's tip → **exit 2** with the exact missing list (research.chart, documents.research, dataset.csv, research.strategies, SSE) — fail-closed preserved. **No authorised candidate exists; no integrated pass is claimed anywhere in this report.** All peer-profile runs above are labelled SUPPLEMENTAL (machine report `classification: SUPPLEMENTAL-PEER-COMPATIBILITY`) and are branch-local evidence, never integration proof.

**Skipped steps (exact reasons, in every machine report):** on Eurelia's build — the AI/files/chart/documents/dataset/strategy-research journeys (Lin's AI + file stack and Zhimski's research tools are not registered there; B0/B1); on Lin's build — SSE journeys (Eurelia's streaming module absent), dataset validation / canonical chart research / canonical documents research / strategy research (Zhimski's tools absent; the strategy-research journey additionally needs a candle source on the same backend). No skip was ever turned into a pass; probe-gated skips name their blocker.

---

## 6. Workstream 5 — UX/accessibility/persistence truth (re-verified on the final tree)

Provider labels remain exact (Binance public crypto spot; OANDA practice · unverified · read-only; Frankfurter daily reference rates — never generic "live Forex"); watchlists stay browser-local with the label (no server API exists — R1); specialist answer history stays summary-only with the note (per-answer persistence not built — R2); the emergency-stop dialog is keyboard-safe (focus + Escape, tested); every tick outcome renders its real action/order id/skipped reason/duplicate flag/recorded outcome; WAIT and risk refusal render as first-class results.

---

## 7. TODO / stub / test-double inventory

No production stubs, no fake success, no silent fallbacks, no speculative aliases. Test doubles only in unit tests (named `vi.mock`/fixtures) and the E2E's deterministic Binance-shaped mirror (labelled fixture in every output line and per-step classification; REST only — SSE/AI/OCR/vision are live where served). The live AI turns this cycle ran on the platform's real z-ai free models with full provenance; no fixture ever answered in their place.

## 8. Open blockers, residual risks, dependencies, owner decisions

- **B0 (mission-defining)**: no authorised integration candidate exists (main = initial commit). Everything integrated-proof-shaped stays refusal-only (§5).
- **Alembic three-head collision (new, exact)**: Lin `a7c94e2bd301`, Eurelia `b2d3e4f5a6c7`, Zhimski `55a0b68f279a` diverge off the shared trunk at `f9897e0e42ab` (11 post-trunk revisions total). A candidate needs ONE linear head — assembly work requiring the owner's exact authorisation (branch, frozen SHAs, operation sequence).
- **Stale-data defect (Eurelia, §3 above)**: no staleness bound on tick inputs; the owner should require `MAX_STALENESS_SECONDS` (or accept the documented duplicate-idempotency mitigation) in the candidate.
- Carried: B1 (no single build registers all 70 tools), B2 (Binance REST IP-banned from this sandbox — mirror for REST fixtures; SSE not banned), B4 (watchlist local-only, labelled; R1), R2 (per-specialist answers not persisted — accurately stated in the UI), R8 (type `SpecialistOut.evidence` at Lin's API boundary), B7 (admin-actor key revocation under concurrent-write storms).
- Live-provider throttling: the z-ai free provider throttles intermittently (M09's sustained quota window is documented there). This cycle both free models were reachable and all live turns answered; any future flake is disclosed and retried as a whole run, never fixture-substituted.

**Files changed this mission:** `frontend/src/views/ConversationView.tsx` (+tests: auto-cancel, roster refresh), `frontend/src/components/ai/AIStatus.tsx` (refresh), `frontend/src/views/PaperView.test.tsx` (dialog focus), `frontend/e2e/smoke.mjs` (provider-state-aware AI block, stale fault + negative, tenancy file probe, three root-caused fixes), `docs/morgaen-mission-10-acceptance-matrix.md`, this report. **Migration impact: none** (backend untouched). **Schema impact: consumer-side only.** **Security impact: none adverse** — the abort bound is client-side; tenancy re-verified including the cross-user file probe; no secrets; the emergency stop remains a fail-closed, reason-required control.

---

## 9. Integration recommendation — GO / NO-GO for the next controlled integration stage

**GO — proceed to owner-authorised candidate assembly**, with these exact preconditions (all verifiable by one command once the candidate exists):

1. The owner authorises assembly in writing, naming the exact candidate branch, the frozen SHAs, and the operation sequence (per the directive's control boundary — this packet does not authorise it).
2. The candidate reconciles the three alembic heads into ONE linear head covering all 11 post-trunk revisions and holds the 32-table union in ONE database served by ONE process (no split base URLs — the frontend is relative-path-only by construction).
3. The candidate registers the 70-tool union; `demo.mission.start` present only with the real worker queue, and the worker process carrying the same provider/broker env as the API.
4. The stale-data staleness bound is fixed or explicitly accepted as a known limitation.
5. Acceptance = the one-command unified profile, twice consecutively: `E2E_PROFILE=unified E2E_BACKEND_DIR=<candidate> E2E_PYTHON=<candidate>/.venv/bin/python E2E_CANDIDATE_SHA=<full-sha> node e2e/smoke.mjs` — it refuses (exit 2) with the exact missing contracts until every precondition holds, then runs the complete journey set with per-step evidence classification.

**This is a GO for the controlled integration stage only. The system is not production-ready:** paper-simulated venue only, free-model-only AI with intermittent quota windows, no real-money execution (hard-off by design), OANDA practice unverified/read-only, and the Binance REST mirror stands in for an IP-banned upstream in this sandbox.
