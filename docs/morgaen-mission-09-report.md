# MORGÆN — Mission 09 Engineering Report
## Unified Workstation Candidate Validation · One-Backend E2E · Strategy & Evidence Workflows

Branch `agent/morgaen-experience` · Report date 2027-01-01 · Independently buildable on this branch.

> **Branch tip at handoff (unambiguous):** final content commit `2a257d4`; the branch tip is that commit plus only this report's own documentation commits. The pushed remote equals the local tip, clean tree — verified immediately after push and stated verbatim in the handoff summary.

---

## 1. Baseline (Git evidence, recorded before editing)

| Item | Value |
|---|---|
| Branch | `agent/morgaen-experience` |
| Local HEAD at start | `5490df5acd37fab2d3db97ed106c1f07ba9dc284` == `origin/agent/morgaen-experience` (verified by fresh fetch, NOT inferred from the M08 report), clean tree — 0 dirty files |
| Peer tips at start (post-fetch, read-only) | Lin `9cb2e8543f6e8b62066c8102c5670169fdcb0f12` · Zhimski `e9d5d86931beeb974cf54b59be8e5f91b83ff7ee` → `94da6675a53eea9fe6307b36bfe9b42b9e2c8262` · Eurelia `48607a082462915558fcd0e808ff70274d14f205` → `42c011c5eb4856ca16923e80a2e3b7c3c25906c7` (both advanced during the mission's start) · main `667a7a53966e8aae8847cb0856a1cefedeec502e` (initial commit) |
| **Authorised integration candidate** | **None exists** — main is still the initial commit. The unified profile therefore remains refusal-only (§4); no integrated pass is claimed anywhere in this report. |
| Environment | node v24.24.0 · Python 3.12.16 |

**Doctor (before any work):** the sandbox had been recycled again — missing Playwright Chromium (caught by the doctor), stale /tmp worktrees and a wiped user-venv editable install (repaired). Doctor green afterwards (plain + Lin candidate). No test was altered to accommodate the environment.

**Peer contract revalidation (read-only, current tips):**

- **Zhimski `94da667`**: `25af18b` — cost sensitivity with zero stress trades is now the explicit **unavailable** marker (`{unavailable: true, note}`), never a misleading 0.0 delta. **Re-bound**: the type is a union and the renderer shows the tool's note verbatim for the unavailable case. `documents.research`/`research.chart` evidence keys unchanged (`observed_facts` + `calculations` — deliberately not aliased with Lin's `deterministic_calculations`). His workstation contract packet confirms `strategy_name` stays required on `demo.mission.create`.
- **Eurelia `42c011c`**: source changes touch errors/auth (her B7 fix)/selftest — **no SSE or tool wire change** for this client. Her runner's emergency-stop semantics were re-read from source (§3) and are what the new journey asserts.
- **Lin `9cb2e85`**: unchanged from the M08 inspection; `observed_facts`/`deterministic_calculations` canonical on the specialist evidence; `demo.mission.start` still absent on his build (create/get/list/pause/resume/cancel/tick only).

---

## 2. What shipped (`c73bc12`, `2a257d4`)

### 2a. Paper safety journeys (Mission 09 §3)

- **Emergency stop** (`risk.emergency_stop`) surfaced as a first-class fail-closed control in PaperView: reason-required activation modal, ACTIVE state with timestamp/reason, one-click clear. The platform semantics asserted live (Eurelia's build): with the stop active, **the mission runner halts the mission at the next continuation point** — state `paused` with the guardian's exact reason — and a paused mission's tick is a no-op with a recorded reason. Clearing resumes normally (the safety control is not a cancel).
- **Honest tick outcomes**: every explicit tick renders its real output (action / order_id / skipped_reason / duplicate / recorded_outcome) — a risk refusal, sizing rejection, WAIT decision or idempotent duplicate is shown as the tick RESULT it is, never summarised away. Nested risk-limit values render as readable JSON (was `[object Object]`).
- **Start (worker)**: probe-gated button for Eurelia's `demo.mission.start` (running + first worker-scheduled tick), distinct from Resume (manual ticks, available everywhere). Lin's build hides the button (tool absent).
- **Quotes-only SSE**: a bookTicker subscription mode (no timeframe parameter — the platform's `subscribe(instrument, None)`): quote events only, with an explicit no-klines-by-design note instead of a misleading "waiting for candles" placeholder.

### 2b. Re-binds and regressions

- Zhimski's unavailable-cost-sensitivity marker (above) — unit-tested shape, rendered verbatim.
- All carried M08 contracts re-verified (observed_facts canonical; `strategy_name` required pre-submission with actionable 422s; strategy research distinct from mission creation).

---

## 3. Live platform semantics discovered and matched (with reproduction)

The Eurelia runs surfaced two behaviours this mission now asserts truthfully (each root-caused from the run database before any fix):

1. **The worker needs the provider config**: with `demo.mission.start` scheduling real market-data ticks, the worker process without `MONEYPULATOR_MARKET_DATA_PROVIDER` paused the mission with the platform's honest `market data is unconfigured` error. Harness fix: the worker receives the same provider config as the API. (Reproduction: the kept run DB showed `state_reason = 'market data is unconfigured: no provider configured (MONEYPULATOR_MARKET_DATA_PROVIDER is empty)'` with `tick skipped: mission is 'paused'` events.)
2. **The emergency stop halts the runner** (not merely order refusal): `runner.schedule_next_tick` pauses the mission with `emergency stop active: mission runner halted by the risk guardian` when the stop is active at a continuation point. The journey asserts exactly this state + reason, then clear → resume → honest post-clear tick. (Reproduction: run DB `state_change` event with the guardian's reason; her source `trading/runner.py` @ `42c011c`.)

---

## 4. Unified-candidate readiness (Mission 09 §2)

- The unified preflight remains **fail-closed, exit 2** on incomplete candidates — re-demonstrated on all three current tips: Lin (5 missing), Zhimski (5), Eurelia (6), each with the machine-readable report (candidate identity, migration heads, tool registry with live statuses, capability states, `strategy_name_required` registry-verified, single-backend proof: one process + run-DB head == candidate alembic head).
- **No authorised candidate exists**, so no unified journey ran — per the mission boundary, supplemental peer runs stay labelled SUPPLEMENTAL (header, report `classification`, logs) and are NOT integrated proof.
- One command for the lead when the candidate is supplied (×2 consecutively): `E2E_PROFILE=unified E2E_BACKEND_DIR=<candidate> E2E_PYTHON=<candidate>/.venv/bin/python E2E_CANDIDATE_SHA=<full-sha> node e2e/smoke.mjs`.

---

## 5. Commands and gates (exact, post-commit per commit)

PLACEHOLDER-GATES

## 6. E2E evidence

PLACEHOLDER-E2E

## 7. Open dependencies, requests, limitations

- **B0 (carried, mission-defining)**: no authorised integration candidate exists (main = initial commit). Everything integrated-proof-shaped stays refusal-only.
- **R8 (carried, Lin)**: type `SpecialistOut.evidence` at the API boundary (currently `dict[str, Any]`) so the evidence contract is machine-verifiable pre-journey.
- Carried: B1 (no single build registers the file layer + research tools + market data), B2 (Binance REST IP-banned from this sandbox — mirror for REST fixtures; SSE not banned), B4 (watchlist local-only, labelled; R1 to Lin — his proposal is design-only, no surface exists), R2 (per-specialist answers not persisted — the summary-only note states it), B7 (admin-actor key revocation — Eurelia root-caused it this cycle: single-request admin revoke returns 204; the 500 reproduces under concurrent-write storms).
- Live-provider throttling: the z-ai free provider throttles intermittently; any flake is disclosed and retried under the documented policy (the E2E's live turns have 240 s budgets; a failed attempt is re-run as a whole run, never silently replaced by a fixture).

## 8. TODO / stub / test-double inventory

- No production stubs, no fake success, no silent fallbacks, no speculative aliases. Test doubles only in unit tests (named `vi.mock`/fixtures) and the E2E's deterministic Binance-shaped mirror (labelled fixture in every output line and per-step classifications). The mirror serves REST fixtures; SSE/AI/OCR/vision are live where served.

## 9. Final state

PLACEHOLDER-FINAL-STATE

## 10. Integration recommendation

PLACEHOLDER-RECOMMENDATION
