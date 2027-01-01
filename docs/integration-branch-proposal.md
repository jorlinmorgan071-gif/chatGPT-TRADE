# Integration Branch Proposal — `integration/mission-09`

**Status: PROPOSAL — AWAITING EXPLICIT OWNER APPROVAL.**
No branch has been created. No merge, cherry-pick, rebase, push of any
new branch, main change or destructive Git operation has been
performed. Per the Mission 09 directive, none may occur until the
repository owner explicitly approves **this exact branch name and this
exact operation sequence in writing**.

**Proposed integration captain:** Lin (`agent/lin-platform`).
**Prepared:** 2027-01-01, from `agent/lin-platform@9cb2e85…`
(read-only analysis only).

---

## 1. Frozen input tips (all remote-verified 2027-01-01 via `git ls-remote`)

| Branch | Full SHA (frozen tip) | Verified | Clean-tree statement |
|---|---|---|---|
| `main` | `667a7a53966e8aae8847cb0856a1cefedeec502e` | remote = the only reference; untouched by any agent | n/a (frozen base, never an input) |
| `agent/lin-platform` | `9cb2e8543f6e8b62066c8102c5670169fdcb0f12` | **PINNED INTEGRATION BASE** (the Mission 08 verified tip). The branch TIP advances with this proposal/metadata commit itself — a committed document cannot contain its own SHA — so the own-branch guarantee is ANCESTRY, not tip equality: the tip must always descend from this base (asserted by `tests/test_blockers_gates.py`; any rebase/rewrite invalidates the proposal) | YES (verified locally by Lin) |
| `agent/zhimski-intelligence` | `a1c409e7253b0cb90c8942d2bbc60503553ca736` | remote tip (RE-FROZEN 2027-01-01 — see the re-freeze note below); his M09 report is the tip commit, so the SHA is **resolved from remote** per the directive (same self-reference convention as Lin's row) | **CONFIRMED** — his M09 report (`docs/zhimski-mission-09-report.md`, in-tree at the tip): clean tree (0 dirty files), remote == local at final HEAD, backend gates green twice (**941 passed + 4 skipped**), fresh-venv clean-install gate green |
| `agent/eurelia-market` | `60830a5c343294d631dfb8e30e2e1747ddd714e4` | remote tip (RE-FROZEN round 2 — see history below). Her tip advanced from the Mission 09 directive anchor `42c011c…` by three commits: full route-layer threadpool convergence + order-idempotency arbiter (`c1db4bf`), PostgreSQL adversarial parity + risk_limits precision fix (`cb5c1ea`), market-layer regression runner (`60830a5`). **Two new migrations** chain linearly: `be943b9f6cd8 → a1f2c4d7e8b9 → b2d3e4f5a6c7` (new head). Verified: still exactly 3 heads, **zero content conflicts, zero DDL conflicts** (`scripts/migration_map.py` re-run); her `docs/b7-convergence.md` is the merge-time B7 briefing | REQUESTED — Eurelia to confirm freeze + clean state (no M09 report at the tip yet) |
| `agent/morgaen-experience` | `5490df5acd37fab2d3db97ed106c1f07ba9dc284` | remote tip; his reported content commit `cc91301105af24f3e9aa8d0c34b8e64e1dd07d55` verified as an ANCESTOR (two docs-only commits on top) | REQUESTED — MORGÆN to confirm freeze + clean state |

**Freeze requests:** Zhimski's freeze is CONFIRMED (see his row above).
Eurelia and MORGÆN are asked (via this proposal, relayed by the lead)
to freeze feature commits and reply with their final SHA +
clean-state confirmation. **Invalidation rule:** if ANY of the four
tips changes after this freeze, this candidate plan is INVALID —
re-verify with the §7 freeze-check command and regenerate this
proposal before any approval is acted on.

**Re-freeze history (2027-01-01, same day):** Zhimski advanced
`94da667…` → `a1c409e…` (two additive commits: the one-candidate quant
test pack + his M09 report) AFTER this proposal was first published.
The invalidation rule was applied exactly as written: the plan was
re-verified and re-frozen BEFORE any approval existed to act on. Facts
re-verified read-only at the new tip: the delta touches **tests/docs
ONLY** (path-limited diff over `src/ alembic/ pyproject.toml` is
empty); his migration head is still `55a0b68f279a`, so the merge id
`mrg9c0b7de2e3b2heads` is UNCHANGED by his delta (Eurelia's round-2
re-freeze below later changed it); `tests/conftest.py` is
**byte-identical** to Lin's (his pack's fixtures resolve in the merged
tree); all previously recorded producer facts stand. His report
independently confirms: Lin's catalogue export **byte-equivalent for
all 51 tools** (zero drift vs `5c5b768`), Eurelia `42c011c` and
MORGÆN `5490df5` unchanged — matching this freeze table on every
peer (as of HIS verification; Eurelia moved later the same day —
round 2 below).

**Re-freeze round 2 (2027-01-01, later same day):** Eurelia advanced
`42c011c…` (the directive anchor) → `60830a5…` (three commits, see
her row). This round is heavier than Zhimski's: it touches `src/`
(route-layer convergence), `db/models.py`, and adds **two migrations**
— her head moved `be943b9f6cd8 → b2d3e4f5a6c7`. Re-verified
read-only: `scripts/migration_map.py` re-run — still exactly 3 heads,
content conflicts **0**, DDL conflicts **0**; the isolated
reconciliation rehearsal re-run green on the new union (fresh-DB
upgrade through her two new revisions, one head, all peer tables);
**the deterministic merge id therefore changes** to
`mrg176412920527heads` (sha256 of sorted heads `55a0b68f279a`,
`a7c94e2bd301`, `b2d3e4f5a6c7`) — step 4 and every downstream gate
now use the new id. One new FINDING recorded (F2, manifest): her
`scripts/market_regression.py` REQUIRED_HEAD assertion cannot pass on
the unified candidate (its head is the merge id, or 3 heads before
the merge revision exists) — needs an ancestry check on her branch
before assembly, or an explicitly lead-authorised candidate-side
adjustment recorded in the execution log.

**Blocker status at the frozen tips** (register:
`docs/schemas/blocker-register.json`): B7 fixed and CONVERGED on BOTH
backend branches (Lin M04: threadpool routes + `@committing`; Eurelia:
M08 `f42bff5` + M09 `c1db4bf` — ALL her routes now threadpool `def`,
plus `OperationalError`/`PendingRollbackError` honesty handlers unique
to her branch; her convergence doc records the merge resolution: only
textual conflict is `auth.py`, take `def` handlers + Lin's
`@committing` hunks, keep exactly one error-handler set) · **B8 CLOSED
BY PEER** (MORGÆN `810e616`: canonical
`observed_facts`/`deterministic_calculations`, pinned by
`tests/test_peer_compatibility.py` at his recorded SHA) · **R3 CLOSED
BY PEER** (`strategy_name` now required in his types) · R2
proven-not-a-blocker · R1 design-only (no migration exists).
**Remaining open blocker: B0 — the unified candidate itself, which is
exactly what this proposal requests approval to build.** One open
FINDING (not a blocker): F2 — Eurelia's market regression runner
hard-asserts her own migration head; it needs an ancestry check to run
on the unified candidate (see the manifest and step 3).

## 2. Proposed branch and ancestry

```
main 667a7a5 ────────────────────────────────────────── (NEVER touched)
                                                       
agent/lin-platform 9cb2e85 ──┐
                             ├──► integration/mission-09   (NEW branch, ONLY after approval)
agent/zhimski-intel a1c409e ─┤        created FROM 9cb2e85, then peers merged IN ORDER
agent/eurelia-market 60830a5 ┤        (see §4); final tip = ONE full candidate SHA
agent/morgaen-exp 5490df5 ───┘
```

- **Base:** `agent/lin-platform@9cb2e85` (the platform spine and the
  merge-base of all three peers — verified: merge-base of every peer
  with Lin is `0f9b89c`).
- **Name:** `integration/mission-09` (exactly as the directive names it).
- **One candidate = one full SHA + one database** (the B0 rule): after
  assembly the branch tip is THE candidate SHA; every acceptance gate
  runs against that SHA with its own throwaway database.

## 3. Protection from accidental main changes (how the branch is pushed)

```bash
# ONLY after the owner's written approval of THIS proposal:
git checkout -b integration/mission-09 9cb2e8543f6e8b62066c8102c5670169fdcb0f12
git push -u origin integration/mission-09
```

Protections (all structural, none requiring GitHub settings I cannot
set from here):

1. **`main` is never a merge destination in any command below** — the
   sequence contains no `git checkout main`, no `git push origin main`,
   no `git merge` while on main. The commands are copy-paste-auditable
   for this.
2. The candidate branch is pushed under its own ref
   (`refs/heads/integration/mission-09`); `git ls-remote origin main`
   before AND after the whole sequence must return
   `667a7a53966e8aae8847cb0856a1cefedeec502e` (recorded as a
   pre/post check in §7).
3. **No force-push, no rebase, no history rewrite, no deletion** —
   every step is additive (`git merge --no-ff` from the peer tips).
4. Recommended (owner action, optional): protect `main` on GitHub
   (require PR + review) and protect
   `integration/mission-09` against force-pushes. This is a GitHub
   settings action only the owner can perform; the command sequence
   above is safe without it, since it never touches those refs'
   histories destructively.

## 4. Exact assembly sequence (only after approval; SHAs are the frozen tips)

Each step: record source+destination SHAs → merge → inspect EVERY
conflict (resolve with evidence, both intents preserved) → run the
listed gates. **"Git reports no conflicts" alone is NOT acceptance.**

### Step 0 — pre-flight (read-only)

```bash
git fetch origin
git ls-remote origin | grep -v refs/pull      # MUST match §1 exactly, else INVALIDATE
python scripts/doctor.py                       # exit 0 required
python scripts/migration_map.py                # heads (3): 55a0b68f279a, a7c94e2bd301, b2d3e4f5a6c7;
                                               # content conflicts: 0; ddl conflicts: 0
git ls-remote origin main                      # record: 667a7a53966e8aae8847cb0856a1cefedeec502e (pre-check)
```

### Step 1 — create the branch from the verified base

```bash
git checkout -b integration/mission-09 9cb2e8543f6e8b62066c8102c5670169fdcb0f12
```

Gates: `ruff check src tests alembic scripts && mypy && python -m pytest tests/ -q`
(the base must be green before anything is added).

### Step 2 — merge Zhimski (research/quant)

```bash
git merge --no-ff a1c409e7253b0cb90c8942d2bbc60503553ca736 -m "merge: Zhimski research/quant (re-frozen tip a1c409e)"
```

Expected conflict surface (from the M06 map, union-resolvable):
`db/models.py`, `pyproject.toml`, docs. His Mission 09 delta on top of
the first-frozen `94da667` is **additive only** (`tests/candidate_probe.py`,
`tests/test_candidate_pack_m09.py`, two docs; `tests/conftest.py`
byte-identical) — it adds no new conflict surface. **Post-merge
gates:** `alembic heads` (still 2 heads — Zhimski's `55a0b68f279a`
now in-tree alongside mine), `ruff && mypy && pytest tests/ -q`,
contract drift tests (`pytest tests/test_integration_contracts.py
tests/test_peer_compatibility.py -q`), `python
scripts/export_contracts.py` + commit refreshed artifacts if the tool
count changed, and **Zhimski's one-candidate quant pack**
(`CANDIDATE_SHA=$(git rev-parse HEAD) python -m pytest
tests/test_candidate_pack_m09.py -q`) — it runs the candidate in a
fresh detached worktree; his flow-2 chart assertion must flip from the
honest `503 tool_unconfigured` (his branch alone) to the full
upload→file-API→research.chart flow with evidence keys, because Lin's
file modules are now in the union.

**Lead decisions surfaced by Zhimski's Mission 09 report (decide at
this step, before Eurelia):**

1. **Evidence-vocabulary adapter.** Both vocabularies stay
   distinguished, never aliased (the canonical rule). Zhimski has
   DOCUMENTED, not implemented, the deliberate integration-adapter
   mapping `calculations → deterministic_calculations` at the
   unified-candidate boundary (`docs/research-workstation-contract.md`
   §7, pinned by his `TestEvidenceVocabulary` in BOTH directions).
   The lead either adopts that explicit adapter when the candidate
   unifies the consumer surface, or keeps per-catalogue-row
   consumption as today. No producer changes in either case.
2. **Merged dependency lock.** Per-branch `constraints.txt` files
   must NOT be hand-unioned: after all merges, regenerate ONE
   constraints file from a clean venv over the MERGED dependency set
   and re-run his `scripts/verify_clean_install.sh` (arrives with this
   merge) — see step 6.

### Step 3 — merge Eurelia (market/paper/SSE)

```bash
git merge --no-ff 60830a5c343294d631dfb8e30e2e1747ddd714e4 -m "merge: Eurelia market/paper (re-frozen tip 60830a5)"
```

Expected conflict surface: `app.py`, `api/routes/__init__.py`,
`tools/builtin/__init__.py`, `config.py`, `db/models.py`,
`api/errors.py` (her OperationalError/PendingRollbackError honesty
handlers — unique to her branch, keep exactly one set), the seven
route files she converged to threadpool `def` (both branches are now
behaviourally identical here — take either side per file), `auth.py`
(**the one real textual conflict**; resolution per her
`docs/b7-convergence.md` §3: `def` handlers both agree on + Lin's
`@committing` hunks), `tools/builtin/demo_trading.py`, her two
migrations + `tests/` additions, docs.
**Post-merge gates:** same battery; the integration harness's
`stream_surface` check must flip from `absent` to EXERCISED (her SSE
route now in-tree) — `python scripts/integration_harness.py` must show
it passing, not absent; **her market-layer regression runner**
`python scripts/market_regression.py --root . --db-url <throwaway DB>`
— **prerequisite: F2 resolved** (her REQUIRED_HEAD assertion must
first accept the merge head via an ancestry check; as shipped it
cannot pass on the unified candidate — see the manifest finding. If
she has not relaxed it on her branch, the lead authorises exactly
that one-line-class change on the candidate and it is recorded in the
execution log); her merge-time B7 regression matrix
(`tests/test_b7_revocation.py`, incl. the 8-writer storm + admin
revoke with zero 500s and the loop-responsiveness probe) must pass on
the union.

### Step 4 — the pure migration merge revision

```bash
python scripts/migration_map.py --emit-reconciliation alembic/versions
# expected file: alembic/versions/mrg176412920527heads_integration_head_merge.py
# (deterministic: sha256 of the sorted heads 55a0b68f279a, a7c94e2bd301,
#  b2d3e4f5a6c7 — Eurelia's re-frozen head; id re-derived after her
#  round-2 re-freeze, was mrg9c0b7de2e3b2heads for be943b9f6cd8)
git add alembic/versions/mrg176412920527heads_integration_head_merge.py
git commit -m "merge: single migration head (pure merge revision mrg176412920527heads)"
```

**Post-merge gates (the migration safety acceptance):**
`alembic heads` → **exactly one head** (`mrg176412920527heads`) ·
`alembic upgrade head` on a FRESH throwaway DB · `alembic check`
(zero drift) · `python -m pytest tests/test_postgres.py -q` (real
PostgreSQL: clean upgrade + one-intended-head + prior-schema
round-trip) · the merge body must contain no `op.*`/SQL (the
generator enforces it; the rehearsal re-run green on the re-frozen
union in
`tests/test_migration_map.py::TestIsolatedReconciliationRehearsal`).
**Never downgrade casually** — §7 of the lead packet documents that
any downgrade below the merge point is data-destroying and requires
the backup restore (her `b2d3e4f5a6c7` precision downgrade now also
appears on that data-loss list).

### Step 5 — merge MORGÆN (workstation, LAST)

```bash
git merge --no-ff 5490df5acd37fab2d3db97ed106c1f07ba9dc284 -m "merge: MORGÆN workstation (frozen tip 5490df5)"
```

Expected conflict surface: frontend, e2e, docs, CI workflow.
**Post-merge gates:** frontend `npm run lint && npm run typecheck &&
npx vitest run && npm run build` (inside `frontend/`) · full backend
battery · `python scripts/integration_gates.py` (candidate-aware,
twice).

### Step 6 — publish the candidate

```bash
python scripts/integration_gates.py && python scripts/integration_gates.py   # twice, GREEN
bash scripts/verify_clean_install.sh        # Zhimski's fresh-venv clean-install gate over the MERGED tree
git push -u origin integration/mission-09
git ls-remote origin integration/mission-09    # record THE one full candidate SHA
git ls-remote origin main                      # post-check: STILL 667a7a53966e8aae8847cb0856a1cefedeec502e
```

The candidate is published ONLY after all required backend/frontend
modules coexist in one checkout and one database, identified by one
full SHA + the exact migration head (`mrg176412920527heads`).
Per Zhimski's M09 recommendation: regenerate the single
`constraints.txt` from a clean venv over the MERGED dependency set
(never hand-union per-branch pins) BEFORE the clean-install gate.

## 5. Candidate acceptance gate (post-approval, on the published candidate)

- `python scripts/doctor.py` (exit 0)
- `python scripts/integration_gates.py` **twice consecutively** (GREEN,
  identical summaries)
- **Zhimski's quant candidate pack** against THE candidate:
  `CANDIDATE_SHA=<the published candidate SHA> python -m pytest
  tests/test_candidate_pack_m09.py -q` (his six flows, including the
  full chart flow that his own branch can only assert as an honest
  503)
- **Eurelia's market-layer regression runner** against THE candidate:
  `python scripts/market_regression.py --root . --db-url <throwaway
  DB> [--json report.json]` (pre-flight root check, migration+drift,
  app smoke, her seven focused suites — requires the F2 ancestry
  resolution recorded in step 3)
- Backend: `ruff check src tests alembic scripts`; `mypy`;
  `python -m pytest tests/ -q` **twice**
- PostgreSQL suite on real PostgreSQL (when pgserver available; skips
  reported with reason, never counted as passes)
- Frontend: eslint / tsc / vitest / build
- **Unified E2E profile** (`npm run e2e` inside `frontend/`, MORGÆN's
  single-candidate profile — his e2e boots ONE backend process + ONE
  DB): must exercise AI tool call + specialist evidence, file intake,
  chart research, PDF/documents, CSV/XLSX, strategy research, quote
  AND candle SSE connections, paper mission lifecycle, risk refusal,
  outage/recovery, two-account isolation. **Run twice consecutively on
  the same candidate; supplemental peer runs are not counted.**
- Live provider checks stay OPT-IN and separately labelled; z-ai
  throttling is REPORTED honestly — never switched to paid models or
  fixtures.

## 6. What this proposal deliberately does NOT do

- No branch creation, merge, cherry-pick, rebase, push of new refs,
  main changes or deletions — before written approval, nothing in §3–§5
  has been executed (verifiable: `git ls-remote origin` shows only the
  five existing refs; this branch carries the pinned base `9cb2e85` and
  its tip advances only with proposal/metadata commits — ancestry from
  the base is asserted by tests, no rewrite).
- No downgrade is ever run against integrated data (backup/restore
  only, per the lead packet §7).
- The R1 watchlist proposal remains design-only — not smuggled into
  the candidate.

## 7. Freeze re-verification command (run before acting on approval)

```bash
git fetch origin && git ls-remote origin | grep -v refs/pull
# MUST equal §1. Any difference => this proposal is INVALID; re-verify
# facts (manifest export + compatibility tests), regenerate, re-approve.
```
