# Zhimski Mission 08 — Engineering Report

**Agent:** Zhimski · **Branch:** `agent/zhimski-intelligence` · **Date:** 2027-01-01
**Start SHA:** `e9d5d86931beeb974cf54b59be8e5f91b83ff7ee` (remote verified
equal before editing; clean tree) · **Main untouched; no peer merges.**

---

## 1. Phase 0 — durable CLI health (done first)

**Baseline captured (raw):** branch/HEAD/remote all `e9d5d86`, clean.
Python 3.12.16 at `/home/z/.venv/bin/python`; the venv had been recycled
again — `ruff`/`mypy` MISSING (exit 127), `pytest` present,
`moneypulator` uninstalled. Doctor from a truly clean shell
(`env -i PATH=/usr/bin:/bin`) correctly reported **17 missing** and
**exited 1** with actionable remediation — the non-zero contract works.

**Recovery:** `./scripts/bootstrap.sh` → exit 0, "environment OK".

**Fresh-venv investigation (the directive's lock question, answered with
evidence):** a fresh venv + unconstrained installs resolved
`fastapi 0.170.9` / `starlette 1.11.2` (vs the working 0.128.0 / 0.50.0)
— and under those, the merge-base FastAPI surface (Lin's app, needed by
the read-only peer-worktree probes) **fails to import**. Second finding:
`python-multipart` (Lin's files-endpoint runtime dep, declared on his
branch, absent from the shared pyproject) is required by the probes and
missing in any clean venv.

**Deliverables (commit `2515054`'s successor — see ledger):**
- **`constraints.txt`** — a COMPLETE transitive-closure pin set (54 pins)
  generated from a clean venv whose full backend suite passed green
  (918 passed + 4 skipped including the real-peer probes). Not a partial
  lock: every transitive dependency is pinned. The shared
  `pyproject.toml` is untouched (declared dependencies remain
  authoritative; constraints only pin). **Repo-wide adoption + CI
  enforcement is proposed to the lead architect** (regeneration over the
  merged dependency set is a repository-level decision), per the
  directive's boundary.
- `scripts/bootstrap.sh` — every install now constrained when
  `constraints.txt` exists; `python-multipart` added with its honest why
  (peer-probe dependency).
- `scripts/verify_clean_install.sh` — the **documented mandatory
  clean-install gate**: throwaway venv → constrained bootstrap → doctor
  → FULL backend suite. No GitHub workflow was added: no CI config
  exists on this branch and CI is platform-level/shared — creating one
  unilaterally would collide at integration; proposed to the lead
  instead. This script is the reproducible clean-install evidence.
- `scripts/doctor.py` — `python-multipart` listed with its why.

**Proof:** clean-install gate green from a **fresh venv** (doctor + full
suite); primary env backend gates twice consecutively; frontend gates
green.

## 2. §1 — Workstation contract packet (MORGÆN + Lin)

`docs/research-workstation-contract.md`: exact schemas (strict inputs,
bounds, defaults, required/optional fields) for `strategy.list`,
`strategy.evaluate`, `research.strategy`, `research.strategies`,
`research.chart`, `documents.research`; permission scopes (including
`research.chart`'s nested `files:read` enforcement on the caller's
principal); **all six distinct failure states** (401/403/404/422/503/
429); pagination/limits (candle caps, no server-side pagination — the UI
chunks); compatibility rules (additive-only, proven against Lin's
catalogue); **`strategy_name` requiredness** (MORGÆN's
`demo.mission.create` type keeps it required; `research.*` never takes
one); worked examples; and the claims never made. **No frontend UI was
built on this branch.**

Peer facts recorded read-only: MORGÆN `a4e8911` — consumes
`strategy.list` and the `strategy_research` mission workflow; does NOT
yet surface any `research.*` tool (confirmed from
`frontend/src/api/endpoints.ts`); `demo.mission.create` input type:
`strategy_name` required, `strategy_version` optional. Lin `5c5b768` —
catalogue inspected (below).

## 3. §2 — Evidence quality audit

**Evidenced defect found and fixed:** zero-trade cost sensitivity
reported `delta: 0.0` — readable as "cost-insensitive" evidence. Now
explicitly **unavailable** (`{unavailable: true, note}`, no delta key);
the M05 spread test now asserts BOTH states (available: delta ≤ 0;
unavailable: explicitly without delta). Nothing was weakened — the
assertion for available sensitivity is unchanged.

**Reconfirmed (tests added, all green):** zero-trade metrics are null
(win_rate/expectancy/profit_factor/max_drawdown — unavailable, never
zero); regime evidence present (series + per fold); the observed
`median_spacing_seconds` is the timeframe evidence (candles carry no
timeframe and none is inferred); insufficient-sample refusal;
no-lookahead/leakage mutation invariance for all six strategies, walk-
forward isolation, WAIT handling, Decimal-safe sizing, authoritative
InstrumentSpec + conversion-rate requirements (full suite re-run);
chart OCR observations remain separate from OHLC and from executable
prices; consent-gated vision routing + `routing_disclosure` preserved
(M07 tests re-run green).

## 4. §3 — Operational truth

Distinct states **all six, all tested**: tool absent **404
`not_found`**, forbidden **403 `forbidden`** (nested `files:read`),
unauthenticated **401**, malformed **422 `validation_failed`**,
configured-but-unavailable **503 `tool_unconfigured`** (M07 tests
re-run), and NEW: rate-limited **429 `rate_limited`** — proven with a
1-request/60s app: first call 200, second 429 with `Retry-After`.

`opened_at` import semantics reviewed and pinned by tests: declared
timezone for naive values (default UTC recorded in provenance — never
guessed), explicit offsets honoured, ambiguous formats rejected, source
timestamps unchanged, **idempotent re-import** (same bytes → identical
typed result, direct + HTTP).

## 5. §4 — Cross-agent integration preparation

- Lin's catalogue at his **current tip `5c5b768`**: the export is
  **byte-equivalent to the M07 export for ALL 51 tools — zero drift**;
  `tests/lin_tools_catalogue.json` refreshed and re-pinned with the SHA.
- The worktree probe SHAs (`LIN_SHA`) and catalogue SHA
  (`LIN_CATALOGUE_SHA`) are now **environment-overridable** with the
  recorded verified SHA as default — the compatibility suite can be
  re-run against a future AUTHORISED integration candidate without
  stale-path dependence (worktrees are created fresh per run under
  tmp; nothing hardcodes a peer path).
- Compatibility suite re-run green: every catalogued Zhimski tool
  registered, scopes unchanged, schemas additive-only.

## 6. Commit-by-commit gate ledger

| Commit | Purpose | Post-commit gates (exit · result) |
|---|---|---|
| `2515054`→(see git log: constraints commit) `feat(env)` | constraints + clean-install gate | ruff 0 · mypy 0 · pytest 0 = 918 passed + 4 skipped |
| `feat(research)` | workstation packet + audit fix + states + idempotency + catalogue refresh | ruff 0 · mypy 0 · pytest 0 = 931 passed + 4 skipped |
| final (report) | below | ruff 0 · mypy 0 · pytest **0 twice consecutively** = 931 passed + 4 skipped both; clean-install gate 0 (fresh venv, 931 + 4); frontend eslint/tsc/vitest (48/48)/build all 0 |

## 7. Evidence classes

- **Live:** none claimed (no live provider call; honest unavailable
  states are the tested behaviour).
- **Local integration:** Lin's real app booted in read-only worktrees at
  recorded SHAs (probes); my tools' nested permission enforcement
  through the real registry; the rate-limiter middleware on a real app.
- **Fixture:** contract fixtures implementing his pinned published
  contract (real OCR; canned vision seam clearly named); deterministic
  candle fixtures that state what they represent.
- **Historical:** persisted-observation matches via the real
  persistence layer (fixture data).
- **Simulated:** none new.
- **Unavailable:** vision provider (no free model here); OCR-engine-
  missing probe case; zero-trade cost sensitivity (now explicit).

## 8. Files changed / impact

New: `constraints.txt`, `scripts/verify_clean_install.sh`,
`docs/research-workstation-contract.md`,
`tests/test_research_quality_m08.py`.
Modified: `scripts/bootstrap.sh` (constrained installs + multipart),
`scripts/doctor.py` (multipart entry),
`src/moneypulator/tools/builtin/trading/research_tools.py`
(unavailable-sensitivity audit fix),
`tests/test_strategy_robustness_m05.py` (recognises the intentional
unavailable state — available-delta assertion unchanged),
`tests/test_platform_catalogue_compat_m07.py` (re-pinned SHA +
env override), `tests/test_lin_contract_m06.py` +
`tests/test_quant_integration_m07.py` (env-overridable probe SHAs),
`tests/lin_tools_catalogue.json` (refreshed export — byte-equivalent).
**Migration impact: none. Schema impact: additive only.** Security:
consent-gated vision routing preserved; no credentials in code/logs/
reports; tenancy isolation re-proven. Performance: none (report-path
change only).

## 9. Skips, TODO/stub/test-double inventory

Skips: 4 pre-existing live-opt-in provider tests (unchanged, exact
reason: they require `MONEYPULATOR_LIVE_TESTS=1` and hit the real
provider — never run silently). `grep TODO|FIXME|XXX` over `src/`: **0**.
Test doubles (tests only, clearly named): `tests/_lin_file_contract.py`
contract fixtures (real OCR; `vision_responses`/
`fixture-vision-double`), `grant_files_read` resolver seams,
`PROBE_INTERPRETER`/`LIN_SHA`/`LIN_CATALOGUE_SHA` env overrides,
monkeypatched availability probes, frontend `vi.mock`.
`tests/lin_tools_catalogue.json` is a read-only exported artifact of
Lin's branch (SHA recorded), never hand-edited.

## 10. Limitations / open items for the lead

- **constraints.txt repo-wide adoption + CI**: proposed, not
  unilaterally enforced (shared pyproject untouched; CI is
  platform-level). Regeneration over the merged dependency set at
  integration is a repository decision.
- The fresh-venv pins are the versions the suite was proven green under;
  Renovating them requires re-running the clean-install gate.
- The catalogue export is point-in-time; drift detection = re-export +
  the compatibility suite (env-overridable SHA).
- No frontend work on this branch (directive); the packet is the
  integration input for MORGÆN.

**Handoff:** branch pushed; remote SHA == local HEAD verified via
`git ls-remote`; working tree clean; every required gate green
(backend twice consecutively at final HEAD; clean-install gate from a
fresh venv; all frontend gates).
