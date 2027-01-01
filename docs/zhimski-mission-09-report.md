# Zhimski Mission 09 — Engineering Report

**Agent:** Zhimski · **Branch:** `agent/zhimski-intelligence` · **Date:** 2027-01-01
**Mission boundary respected:** no branch creation/merge/rebase/cherry-pick/
force-push/main change; no real-money execution; no paid-model fallback.

---

## 1. Actual branch state and CLI health (§1)

**Resolved from Git (never from an old report):**

- Local HEAD = remote HEAD = **`94da6675a53eea9fe6307b36bfe9b42b9e2c8262`**
  (start SHA; verified via `git rev-parse HEAD` and `git ls-remote`).
  Clean working tree (0 dirty files).
- Python 3.12.16 at `/home/z/.venv/bin/python`; the environment had been
  recycled again — doctor exit **1** (5 missing, incl. ruff/mypy) before
  recovery.

**CLI health chain (all raw logs captured):**

| Command | Exit | Result |
|---|---|---|
| `python scripts/doctor.py` (pre-recovery) | 1 | environment NOT READY (5 missing) |
| `bash scripts/bootstrap.sh` | 0 | constrained install, doctor: environment OK |
| `bash scripts/verify_clean_install.sh` | 0 | **fresh venv** → doctor + full suite **931 passed + 4 skipped** (pre-commit baseline) |
| `bash scripts/verify_clean_install.sh` (final HEAD) | 0 | fresh venv → **941 passed + 4 skipped** |
| `python -m pytest tests/ -q` × 2 (final HEAD) | 0 / 0 | **941 passed + 4 skipped both runs** |

**Constraints file confirmed complete and reproducible:** 54 pins; the
fresh-venv clean-install gate installs **only** from the repository's
declared dependencies under `constraints.txt` and completes green twice
(baseline and final HEAD). Key pinned versions: fastapi 0.128.0,
starlette 0.50.0, pydantic 2.12.5, sqlalchemy 2.1.10, alembic 1.20.1,
ruff 0.17.8, mypy 2.5.0, pytest 9.2.0.

**No unilateral shared-pyproject or repository-wide constraint change**
(shared pyproject untouched this mission). **Recommendation for the lead
(post-merge lock regeneration):**

1. After the lead selects the integration order (Lin's manifest §4),
   run ONE resolver pass over the MERGED dependency set: all four
   branches' pyprojects unioned (Lin adds `python-multipart`, z-ai CLI
   adapter deps, metrics; Eurelia adds WebSocket/SSE deps; MORGÆN adds
   frontend-only). Regenerate a single `constraints.txt` from a clean venv
   of that merged tree, then run the full suite + candidate pack.
2. Because each branch's dependency set differs, per-branch constraints
   (like mine) must NOT be unioned by hand — resolution must be
   recomputed over the merged set (pip resolves transitives once, no
   cross-branch conflicts can survive).
3. Adopt `scripts/verify_clean_install.sh` + doctor as the CI job at
   platform level (no CI workflow exists on any agent branch today; CI
   config is shared/platform-level — a lead decision, proposed in M08
   and M09).
4. Renovating any pin afterwards requires re-running the clean-install
   gate (the M08 evidence: floating fastapi broke the merge-base surface).

## 2. Peer SHAs inspected (read-only; fetched first)

| Peer | Full SHA (verified) | Drift vs M08 snapshot |
|---|---|---|
| Lin `agent/lin-platform` | `9cb2e8543f6e8b62066c8102c5670169fdcb0f12` | catalogue re-inspected: **byte-equivalent to the 5c5b768 export for ALL 51 tools — zero drift**; `SpecialistEvidence` vocabulary verified from source (`observed_facts` + `deterministic_calculations`) |
| Eurelia `agent/eurelia-market` | `42c011c5eb4856ca16923e80a2e3b7c3c25906c7` | risk vocabulary unchanged for my consumption (M06 pin re-checked) |
| MORGÆN `agent/morgaen-experience` | `5490df5acd37fab2d3db97ed106c1f07ba9dc284` | frontend consumption facts from M08 still hold (strategy.list only) |

## 3. Quant engine compatibility with the candidate (§2)

- Tool families verified **through the candidate pack** (registration,
  permission scopes, statuses): strategy.list/evaluate, research.strategy/
  strategies, dataset.csv/xlsx, documents.verify/research,
  chart.parse/analyze, backtest.run, risk.sizing, portfolio.analyze —
  all registered, scopes exact (`tools:invoke`; `demo:trade` for
  backtest.run).
- **Evidence vocabulary distinguished, not aliased:** Zhimski emits
  `observed_facts` + **`calculations`**; Lin's SpecialistEvidence
  expects `observed_facts` + **`deterministic_calculations`**
  (verified at his SHA). Tests pin BOTH: my Decision evidence carries
  `calculations` and NOT `deterministic_calculations` (no global alias,
  exactly as directed); the doc records the explicit mapping as the
  integration adapter's deliberate step.
- **`strategy_name` requiredness verified:** required in
  `DemoMissionCreateInput` (its schema) and absent from every research /
  strategy-evaluate / dataset tool schema (matrix test).
- Catalogue compatibility (M07 suite) re-run green against Lin's
  current-tip catalogue export (zero drift → additive-only proof holds).

## 4. Research/quant correctness retained (§3)

Re-proven by the full suites (941 passed × 2 + clean-install gate):
all six strategies' no-lookahead/leakage mutation invariance,
walk-forward fold isolation, regime evidence (series + per fold),
realistic cost stress (monotonicity), sufficient-sample refusal, WAIT
handling, Decimal-safe sizing; zero-trade metrics and cost sensitivity
explicitly **unavailable** (never numeric zero — M08 fix re-asserted);
`opened_at` timezone provenance + idempotent re-import; OCR observations
separate from authoritative OHLC and executable prices (consent-gated
vision routing + `routing_disclosure` re-proven). No new defect
evidenced → no engine changes (per directive: tests only for evidenced
gaps — none found beyond M08's, already fixed).

## 5. One-candidate quant integration test pack (§4) — the deliverable

`tests/candidate_probe.py` + `tests/test_candidate_pack_m09.py`:

- **Candidate-agnostic:** ONE candidate root/SHA via the `CANDIDATE_SHA`
  env var (default: this branch's HEAD, **resolved from git at runtime**
  — never a hardcoded label). The candidate runs in a fresh detached
  worktree under tmp (no stale peer paths). The lead points it at the
  authorised unified candidate when supplied.
- **Self-verified now** against my branch HEAD (my tree IS one
  candidate): all six flows green —
  1. quant-family inventory (registration/scopes/statuses);
  2. chart upload → file API → research.chart — my candidate lacks the
     file layer, so the pack asserts the **distinct 503
     `tool_unconfigured`** state (honest, never faked); on a candidate
     WITH Lin's modules the full flow + evidence keys are asserted;
  3. closed-candle CSV → `dataset.csv` → `research.strategy`
     (120-candle import; workflow order; WAIT-first-class verdict);
  4. authoritative `InstrumentSpec` → `risk.sizing` (deterministic
     Decimal volume, on-grid, ≥ min_volume);
  5. evidence → UI/API schema (Zhimski vocabulary, no order fields);
  6. distinct states **401 / 404 / 422 / 429** (+503 in flow 2; 429 via
     a dedicated 1-request app instance so the flows never interfere).
- **Not claiming end-to-end integration:** the unified candidate does
  not exist yet; the pack is the readiness proof that will run against
  it when the lead supplies it.

## 6. Commit ledger

| Commit | Purpose | Post-commit gates (exit · counts) |
|---|---|---|
| `feat(candidate)` (see `git log` for full SHA) | candidate pack + vocabulary pinning + doc §7 | ruff 0 · mypy 0 (117 files) · pytest 0 = 941 passed + 4 skipped |
| final report (below) | report | ruff 0 · mypy 0 · pytest 0 twice = 941 + 4 both; clean-install gate 0 (fresh venv, 941 + 4) |

Frontend not touched this mission (backend-only commits) — gates not
required per directive ("if touched"); the M08 run remains the standing
frontend evidence at the M08 tree. The four live-opt-in provider tests
remain clearly marked opt-in (`MONEYPULATOR_LIVE_TESTS=1`), never
counted in the deterministic suite.

## 7. Evidence classes

- **Live:** none claimed this mission (live provider tests remain
  opt-in and were NOT executed — no live claim is made).
- **Local integration:** the candidate pack against my branch's real
  app in a fresh worktree (real HTTP surface, real registry, real
  persistence, real deterministic engines); Lin's catalogue + evidence
  vocabulary inspected read-only at `9cb2e85`.
- **Fixture:** the pack's generated chart PNG / CSV bytes; deterministic
  candle fixtures (state what they represent).
- **Historical:** persisted-observation flows (fixture data through the
  real persistence layer).
- **Simulated:** none new.
- **Unavailable:** vision provider (consent default; honest states),
  file layer on MY candidate (503 asserted, not faked), zero-trade
  statistics (explicit null/unavailable).

## 8. Skips / TODOs / stubs / test doubles

Skips: 4 live-opt-in provider tests (exact reason: require
`MONEYPULATOR_LIVE_TESTS=1` + a live provider; never run silently).
`grep TODO|FIXME|XXX` over `src/`: **0**. Test doubles (tests only,
clearly named): `tests/_lin_file_contract.py` contract fixtures (real
OCR; canned vision seam), `grant_files_read` resolver seams,
`PROBE_INTERPRETER`/`LIN_SHA`/`LIN_CATALOGUE_SHA`/`CANDIDATE_SHA` env
overrides (all default to recorded/verified values),
monkeypatched availability probes, frontend `vi.mock`.
`tests/lin_tools_catalogue.json` — read-only exported artifact (SHA
recorded). No production stubs; no silent fallback anywhere.

## 9. Limitations and open dependencies

- The pack's chart flow asserts the honest 503 on MY candidate; the
  end-to-end chart flow will only run against a candidate containing
  Lin's file modules — by design (no merge authorised).
- `deterministic_calculations` mapping is documented, not implemented —
  the integration adapter belongs to the unified candidate (lead's
  call), per the no-global-alias directive.
- Constraints regeneration over the merged set (recommendation §1)
  awaits the lead's integration order decision.

## 10. Integration recommendation (concise)

**Blocker:** no unified candidate exists yet (no merge authorisation).
**Next action for the lead:** (1) pick the integration order per Lin's
manifest §4; (2) build the single candidate branch from the four tips;
(3) run `CANDIDATE_SHA=<candidate> python -m pytest
tests/test_candidate_pack_m09.py tests/test_platform_catalogue_compat_m07.py`
— one command, one root, one SHA; (4) regenerate the merged constraints
per §1 of this report and re-run `scripts/verify_clean_install.sh`.
My toolset is verified integration-ready: 33 tools registered with
pinned contracts, six deterministic strategies with safeguards,
evidence vocabularies distinguished, and the compatibility suite
passing against my own tip.

**Handoff:** branch pushed; remote SHA == local HEAD verified; clean
tree; all gates green (backend twice consecutively at final HEAD;
clean-install gate from a fresh venv).
