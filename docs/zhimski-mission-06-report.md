# Zhimski Mission 06 — Engineering Report

**Agent:** Zhimski · **Branch:** `agent/zhimski-intelligence` · **Date:** 2026-12-31
**Start SHA:** `25eca0b` (remote verified equal before editing) · **Main untouched.**

---

## 1. Phase 0 — red CLI recovery (mandatory, done first)

Full record: `docs/phase0-red-cli-recovery-m06.md`.

**Red capture (exact):** branch `agent/zhimski-intelligence`, HEAD
`25eca0b`, clean tree, cwd `/home/z/projects/mani/chatGPT-TRADE`,
Python 3.12.16:

| Command | Exit | Verbatim head |
|---|---|---|
| `ruff check src tests alembic` | not found | `ruff: command not found` |
| `mypy` | not found | `mypy: command not found` |
| `python -m pytest tests/ -q` | **4** | `ModuleNotFoundError: No module named 'moneypulator'` |

**Root cause (diagnosed, not guessed):** the z.ai sandbox was recycled
between missions — `/home/z/.venv` was rebuilt, wiping the project's
editable install and all dev tools. Failure class: **environment
configuration**, not lint/types/tests/build/worker/provider code — the
committed tree is unchanged at the Mission 05 handoff SHA.

**Recovery (environment only, no code edits):**
`pip install -e ".[dev]"` + optional intake deps; frontend `node_modules`
intact.

**Proof of green from the committed tree `25eca0b`:** ruff 0 · mypy 0
(117 files) · `python -m pytest tests/ -q` run **twice consecutively**
(865 passed + 4 skipped, both) · frontend eslint/tsc/vitest (48/48)/build
all 0. Recovery artifact committed as `bbfe1ab` and gated.

## 2. Peer contracts exercised (read-only, exact SHAs)

| Peer | SHA (verified via ls-remote) | What was inspected/exercised |
|---|---|---|
| Lin `agent/lin-platform` | `7a33d94e61a62769f979c2542e22340a9b3cb549` (moved from pinned `29959cd`) | `files.py`/`extract.py`/`intake.py` diffs; **his REAL app booted in a subprocess inside a detached read-only worktree at his exact SHA** and driven through the real HTTP surface by `tests/lin_contract_probe.py` |
| Eurelia `agent/eurelia-market` | `fb429508fd01accdaa9312cb3732c17e68f4f042` | `trading/risk_guardian.py` `_LIMIT_FIELDS` (read-only) — pinned into the risk-summary alignment |
| MORGÆN `agent/morgaen-experience` | `f0840c35ca67bdb9e42564b5b810683960914143` | not needed for this mission's scope (no direct contract surface with Zhimski's tools) |

No peer branch merged, force-pushed or rewritten.

## 3. Chart pipeline integration (revalidated against the REAL implementation)

Contract drift found between my pinned `29959cd` and his current
`7a33d94` — and a **real defect in my tool**:

- `file.image.analyze.vision` now **defaults to `false`** (explicit
  consent: without the flag the image never leaves local deterministic
  processing). My `research.chart` was passing `vision: True`
  implicitly — i.e. routing the user's image to the vision model without
  consent. **Fixed:** new `vision_consent` input (default false) is the
  only path that enables routing.
- New output field **`routing_disclosure`** — surfaced verbatim in my
  stage provenance and `vision_observations` (and as an observed fact).
- His intake gained OOXML bomb caps and purged-file filtering (additive;
  no consumed field changed).

**Proof against his real implementation** (`tests/test_lin_contract_m06.py`
+ `tests/lin_contract_probe.py` — his app, his Settings, his migrations,
his FileIntake, his tools, his registry, in a subprocess in his worktree):

- exact tool names `file.image.analyze`/`file.list`/`file.pdf.extract`/
  `file.document.extract` — operational, required permissions exactly
  `["files:read", "tools:invoke"]`;
- image ownership isolation: cross-user invoke → **404**; unauthenticated
  → **401**; non-image file → **422**; upload → 201; file.list → 200;
- **real OCR** on a genuinely rendered labelled chart ("EURUSD" read back
  through his real pipeline, `ocr_available` true, embedded-text PDF
  marked `ocr_used: false`);
- vision omitted → `visual_analysis` null, routing disclosure "no
  external model routing"; `vision: true` → honest
  requested-but-unavailable disclosure (no free vision model here — never
  fabricated);
- **honest unavailable state**: PATH stripped of the system tesseract →
  `ocr_available: false`, empty OCR text;
- pdf/xlsx/txt extraction anchor shapes (1-based `page`, `sheet`+`row`,
  `line` anchors) exactly as my `documents.research` adapter consumes
  them.

The pinned-contract fixture (`tests/_lin_file_contract.py`) was updated
to the current contract (consent default, routing_disclosure, current
uncertainty wording) and `docs/chart-research-workflow.md` re-pinned
`29959cd → 7a33d94` with a drift log.

## 4. Document/formula research integration

`file.pdf.extract` / `file.document.extract` / `file.list`: **no consumed
contract change** between the pins (re-proven by the real-implementation
contract tests above: page/sheet/row/line anchors, `ocr_used` flags,
embedded vs OCR text). My adapter, anchors, source-hash handling and the
deterministic formula engine are unchanged and re-tested (suite green,
twice). Formula evaluation remains deterministic and authority-bound;
parseability still never claimed as semantic proof.

## 5. Strategy robustness and workflow (recheck)

Recheck evidence: the twice-consecutive full suite runs include the
strategy suites — no-lookahead mutation invariance for **all six
strategies**, walk-forward fold boundaries (no cross-fold leakage),
regime labels, cost-stress monotonicity, sample-size rules
(`insufficient_sample` never ranked), and the `research.strategy`
workflow (WAIT first-class, trace IDs). All green — **no defect
demonstrated, so nothing was changed** (per the directive: improve only
where evidence demonstrates a defect).

## 6. Portfolio/risk contract alignment

- `risk_summary` now publishes `platform_risk_limits_enforced_by`: the
  RiskGuardian's authoritative seven limit fields
  (`max_risk_per_trade_pct`, `max_position_value`,
  `max_aggregate_exposure`, `max_open_positions`, `max_daily_loss_pct`,
  `max_equity_drawdown_pct`, `min_trade_interval_seconds`), pinned from
  Eurelia's `risk_guardian._LIMIT_FIELDS` verified read-only at
  `fb42950`, with an explicit analysis-only statement — gating is never
  duplicated or bypassed. Alignment test pins the exact list.
- Missing authoritative instrument specs are still rejected with
  reasons (422, tested); missing conversion rates are reported per
  currency with explicit reasons, never defaulted; currencies are never
  summed across.

## 7. Agent/tool selection and provenance (recheck)

`strategy-research-v1` / `chart-research-v1`: trace IDs per step, tool
attribution, evidence classes, whitelist enforcement (422 with the
available list), failure handling — all covered by the existing suites,
re-proven green twice. Model hypotheses remain separate from
deterministic calculations (asserted in the workflow outputs). The
consent fix above strengthens the chart workflow's untrusted-content
boundary (no routing without consent).

## 8. Commit-by-commit gate ledger

| Commit | Subject | Post-commit gates (command · exit · result) |
|---|---|---|
| `bbfe1ab` | docs(phase0) recovery record | `ruff check src tests alembic` 0 · `mypy` 0 (117 files) · `python -m pytest tests/ -q` 0 = 875 passed + 4 skipped |
| `e1d2f62` | feat(contracts) real-implementation revalidation + consent fix | same: 0 · 0 · 0 = 875 passed + 4 skipped |
| `1648cb4` | feat(risk) risk-summary alignment | same: 0 · 0 · 0 = 876 passed + 4 skipped |
| final HEAD (below) | report | 0 · 0 · 0 = 876 passed + 4 skipped **twice consecutively** |

Frontend (final HEAD): `npx eslint src` 0 · `npx tsc --noEmit` 0 ·
`npx vitest run` 0 (48/48) · `npx vite build` 0.

## 9. Honest classification

| Capability | Classification |
|---|---|
| Phase 0 recovery | environment defect fixed and documented; committed tree was and is green — reproducible from the tree |
| Chart pipeline vs real implementation | **revalidated + tested against Lin's real app at `7a33d94`** (subprocess contract tests; genuine fixtures; real OCR) |
| Vision consent defect | real defect found by revalidation, fixed + tested (default false, disclosure surfaced) |
| Documents/formula integration | revalidated against the real extractors (contract unchanged); no code change needed |
| Strategy robustness | rechecked (all suites, twice); no defect → no change (per directive) |
| Risk-summary alignment | implemented + tested (pinned limit vocabulary; analysis-only) |
| Contract harness worktree | read-only detached worktree of Lin's SHA; removed after the run; never merged |
| Live provider / vision-model content in tests | not used (honest unavailable states proven instead); vision content via clearly-named canned double in the fixture only |
| Order gating duplication | none — never implemented, asserted |

## 10. Stub/TODO/mock inventory

`grep TODO|FIXME|XXX` over `src/`: **0**. Test doubles (all in `tests/`,
clearly named): `tests/_lin_file_contract.py` contract fixtures (REAL
OCR; the vision-model canned responses are the only stubbed seam, named
`vision_responses`/`fixture-vision-double`), the `grant_files_read`
resolver seam (my Permission enum predates Lin's member; pinned value
used), monkeypatched availability probes in chart/dataset tests,
`vi.mock` in the pre-existing frontend `App.test.tsx`. The subprocess
probe `tests/lin_contract_probe.py` is test tooling that runs REAL
implementations — no doubles inside it.

## 11. Limitations

- The real-implementation contract tests run Lin's app **in a subprocess
  at his exact SHA** rather than inside the integrated platform build —
  merging peer branches is forbidden, so this is the strongest honest
  evidence available pre-integration; the integrated build remains the
  lead architect's checkpoint (Lin's integration-manifest §4 order).
- Eurelia's contract was inspected (risk vocabulary pinned) but not
  executed — my tools consume no Eurelia endpoint directly; her risk
  contract is server-side gating I deliberately do not touch.
- Sandbox recycles may re-red the environment between sessions; the
  Phase 0 record documents the exact restoration commands so the green
  state is reproducible.

**Handoff (below):** branch pushed; remote SHA == local HEAD verified via
`git ls-remote`; clean tree; every required gate green (backend twice
consecutively at final HEAD; all frontend gates); no known red checks
left for the next agent.
