# Zhimski Mission 07 — Engineering Report

**Agent:** Zhimski · **Branch:** `agent/zhimski-intelligence` · **Date:** 2027-01-01
**Start SHA:** `6d2bc18c7c3cdd4ef99f47af702dc6cba5fb67e5` (Mission 06 final; remote verified equal, clean tree)
**Main untouched; no branch created, merged, force-pushed or deleted.**

---

## 1. Phase 0 — CLI/environment stability (hard gate, done first)

**Raw red baseline (captured before any change):** branch
`agent/zhimski-intelligence`, HEAD `6d2bc18`, clean tree,
`/home/z/projects/mani/chatGPT-TRADE`, Python 3.12.16 at
`/home/z/.venv/bin/python` (uv-managed venv), node v24.24.0 / npm 11.21.3:

| Command | Exit | Verbatim |
|---|---|---|
| `ruff check src tests alembic` | 127 | `ruff: command not found` |
| `mypy` | 127 | `mypy: command not found` |
| `python -m pytest tests/ -q` | 4 | `ModuleNotFoundError: No module named 'moneypulator'` |

**Diagnosis (evidence, not assumption):** the venv was rebuilt by the
sandbox recycle (`pyvenv.cfg` shows the uv-managed base) wiping the
editable install and all dev tools — an **environment** failure; the
committed tree is identical to the green Mission 06 handoff. (Not
labelled "environment-only" without evidence: the tree diff is zero and
the same tree gates green below.)

**Deliverables (committed `2515054`):**
- `scripts/doctor.py` — checks the editable install, runtime deps, dev
  gates (ruff/mypy/pytest/httpx), the optional intake seam (pytesseract,
  openpyxl, python-docx, pypdf, pypdfium2, matplotlib, pillow), the
  system tesseract binary and node/npm; prints actionable remediation
  (exact pip commands) and **exits non-zero when required tools are
  absent**; `--fix` repairs. No hardcoded home paths — everything
  resolves from the running interpreter + repo root.
- `scripts/bootstrap.sh` — one documented recovery path (editable
  install + dev extras + optional intake seam + doctor verification).

**Clean-environment reproducibility (required):** fresh
`python -m venv /tmp/m07_clean_venv`, install ONLY from the repository's
declared dependencies → doctor green → **full suite 876 passed + 4
skipped**. Two genuine findings from that run, both fixed:
1. `reportlab` was an undeclared test dependency (real PDF fixtures) —
   now declared in the `dev` extra.
2. The Lin-contract probe subprocess needed an interpreter override for
   clean-venv runs (`PROBE_INTERPRETER` env var) — fixed.

**Primary-environment gates after recovery:** ruff 0 · mypy 0 · pytest
twice consecutively green · frontend eslint/tsc/vitest (48/48)/build 0.

## 2. Peer contracts revalidated at CURRENT SHAs (§1)

Fetched read-only; exact SHAs (drift vs Mission 06 snapshots):

| Peer | M06 snapshot | Current (verified) | Drift |
|---|---|---|---|
| Lin `agent/lin-platform` | `7a33d94` | **`99cf7e141ced0b57029a82b317c3efaaba558b0c`** | 6 commits (governance, tenancy, harness, contracts catalogue, migrations map, ops truth) — **file surface (files.py / files/extract.py / files/intake.py) byte-identical: zero contract drift** in everything I consume |
| Eurelia `agent/eurelia-market` | `fb42950` | `494dad4cb45ecab6fba6131a96e17f406113c1f3` | her RiskGuardian limit vocabulary pinned in M06 re-checked — unchanged for my consumption |
| MORGÆN `agent/morgaen-experience` | `f0840c3` | `d68530d2cbc430ca14c6b7fe70e4645e5e4afe15` | no direct contract surface with my tools (frontend only) |

**Real-implementation probe re-run against Lin's CURRENT SHA `99cf7e1`**
(detached read-only worktree, subprocess, his real app): tool
names/statuses/scopes, ownership isolation (cross-user 404),
unauthenticated 401, non-image 422, real OCR on a genuinely rendered
labelled chart, **vision consent default false** (no routing without
explicit consent; `routing_disclosure` surfaced verbatim), honest
no-OCR-engine unavailable state, purged-file-listing semantics — all
green (`tests/test_quant_integration_m07.py::TestLinContractCurrentSha`).

**Vision consent (re-proven):** no chart screenshot is routed to an
external model without an explicit user consent action; absent/unavailable
vision are honest states (tested both against his real implementation and
my fixture contract).

## 3. Quant/chart/document integration quality (§2)

- **`opened_at` review (the open request):** the alias is added —
  `opened_at` (and normalised forms) maps to the timestamp column
  because semantics are **unambiguous**: identical name and meaning to
  the canonical `Candle.opened_at` field of our own models. Semantics
  preserved and regression-tested: naive values interpreted in the
  DECLARED timezone (never guessed), explicit offsets honoured, slash
  dates and numeric timestamps still **rejected as ambiguous**, source
  timestamps never rewritten, deterministic re-import identical. Tested
  directly and over HTTP.
- **Distinct state matrix for `research.chart`** (§2 requirement): five
  separate tests — registered-but-unavailable **503 `tool_unconfigured`**
  vs missing tool **404 `not_found`** vs permission denial **403
  `forbidden`** (nested `files:read` with the caller's principal) vs
  malformed input **422 `validation_failed`** vs unauthenticated **401**.
- OCR observations remain distinct from authoritative OHLC; no prices
  inferred from pixels; no OCR string becomes an executable price
  (existing guarantees re-proven in the full suite).
- Formula verification re-run deterministic and authority-bound
  (`matches_authoritative_value` path included); parsing is never
  claimed as semantic proof (the unparseable/unbindable verdicts stay
  explicit).
- All six strategies re-run green: no-lookahead mutation invariance,
  walk-forward fold isolation, regime handling, cost stress, sample-size
  rules, WAIT handling — **no evidenced defect → nothing changed**
  (directive: add tests only where an evidenced defect exists).

## 4. Risk and provenance boundaries (§3)

- `risk_summary` stays **analysis-only**, still aligned to Eurelia's
  authoritative RiskGuardian limit names (`platform_risk_limits_enforced_by`,
  pinned in M06; re-proven). No execution-gate duplication or bypass.
- Missing instrument specs / conversion rates remain explicit failures
  (422 with reasons; per-currency missing-rate lists) — never defaults.
- Trace IDs, source anchors, evidence classes, model-vs-deterministic
  separation: re-proven across the full suite; no fabricated confidence
  probabilities anywhere.
- **Compatibility test against the platform contract catalogue**
  (`tests/test_platform_catalogue_compat_m07.py` +
  `tests/lin_tools_catalogue.json`, Lin's canonical
  `docs/schemas/tools-v1.json` exported read-only @ `99cf7e1`): every
  catalogued Zhimski tool (20 entries: `math.*`, `risk.sizing`, `ta.*`,
  `strategy.*`, `backtest.run`) is still registered, permission scopes
  unchanged, input schemas **additive-only** (every catalogued property
  present with the same JSON type, recursively). No peer branch merged.

## 5. Commit-by-commit gate ledger

| Commit | Purpose | Post-commit gates (exit · result) |
|---|---|---|
| `2515054` | bootstrap/doctor + reportlab declaration | `ruff check src tests alembic` 0 · `mypy` 0 (117 files) · `python -m pytest tests/ -q` 0 = 894 passed + 4 skipped |
| `0e5cda1` | current-SHA revalidation + opened_at alias + distinct states | 0 · 0 · 0 = 894 passed + 4 skipped |
| `d4fa8f0` | platform-catalogue compatibility tests | 0 · 0 · 0 = 918 passed + 4 skipped |
| final (report) | below | 0 · 0 · **0 twice consecutively** = 918 passed + 4 skipped both runs |

Frontend (final HEAD): `npx eslint src` 0 · `npx tsc --noEmit` 0 ·
`npx vitest run` 0 (48/48) · `npx vite build` 0.

## 6. Evidence classes (per the directive's taxonomy)

- **Live:** none claimed — no live provider call in any test this
  mission (the honest unavailable states are the tested behaviour).
- **Local integration (real implementations):** Lin's real app + real
  FileIntake + real OCR driven through the real HTTP surface in a
  read-only worktree at his exact current SHA; my tools' nested
  permission enforcement through the real registry.
- **Fixture:** contract fixtures implementing his pinned published
  contract (real OCR inside; the vision-model canned responses are the
  only stubbed seam, clearly named); deterministic candle fixtures that
  state what they represent.
- **Historical:** persisted-observation matches against the real
  persistence layer (fixture data).
- **Simulated:** none new (paper-trading is Eurelia's surface).
- **Unavailable:** vision provider (no free model here) and the
  OCR-engine-missing probe case — both honestly reported, tested.

## 7. Changed files / impact

New: `scripts/doctor.py`, `scripts/bootstrap.sh`,
`tests/test_quant_integration_m07.py`,
`tests/test_platform_catalogue_compat_m07.py`,
`tests/lin_tools_catalogue.json` (read-only export from Lin's branch),
this report.
Modified: `src/moneypulator/trading/dataset_import.py` (opened_at
alias + documented semantics review),
`tests/test_lin_contract_m06.py` (probe interpreter override),
`pyproject.toml` (reportlab in dev extra, annotated).
**Migration impact:** none. **API/tool schema impact:** additive only
(`opened_at` column alias; `vision_consent` input from M06) — proven by
the catalogue compatibility tests. **Security impact:** consent-gated
vision routing preserved; no secrets in code/logs/reports; ownership
isolation re-proven. **Performance impact:** none (no hot-path change).

## 8. Stub/TODO/test-double inventory

`grep TODO|FIXME|XXX` over `src/`: **0**. Test doubles (tests only,
clearly named): `tests/_lin_file_contract.py` contract fixtures (real
OCR; `vision_responses`/`fixture-vision-double` canned vision seam),
`grant_files_read` resolver seams (my Permission enum predates Lin's
member), `PROBE_INTERPRETER` override for clean-venv probe runs,
monkeypatched availability probes, pre-existing frontend `vi.mock`.
`tests/lin_tools_catalogue.json` is a read-only exported artifact of
Lin's branch (SHA recorded) — not a hand-written double.

## 9. Limitations

- The clean-venv proof installs from PyPI by name (no lock file exists
  in the repository); versions float within the declared bounds. A lock
  file would be a platform-level decision (pyproject is shared).
- Real-implementation probes run Lin's app in a worktree at his exact
  SHA — still not the integrated build (peer merges forbidden); the
  integrated build remains the lead architect's checkpoint.
- The catalogue snapshot is a point-in-time export; drift is detected by
  his side's guard and by re-running these compatibility tests at the
  integration checkpoint.
- `math.evaluate`'s catalogue entry is owned by the shared builtin
  (registered through the platform path); its compatibility is covered
  by the same tests.

**Handoff:** branch pushed; remote SHA == local HEAD verified via
`git ls-remote`; working tree clean; every required gate green
(backend twice consecutively at final HEAD; all frontend gates); no
known red checks left.
