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
| `agent/zhimski-intelligence` | `0a5015d455c03936d5fcbb4a6dfc9bce33d52492` | remote tip (RE-FROZEN round 5, 2027-01-02). His Mission 10 delta over `a1c409e` is three tests/docs commits (backend untouched): the **evidence-adapter SPEC `evidence-adapter/1.0`** (`docs/evidence-adapter-spec.md`) + a reference implementation in `tests/` + 269 lines of round-trip tests, a candidate-probe extension, a dependency inventory, and his M10 report (incl. the same ancestor-check self-reference fix Lin made in M09) | **CONFIRMED** — his M09 report §1/§9 (remote == local, clean tree, verified after push) carried into M10; his M10 report at the tip |
| `agent/eurelia-market` | `b37b6b07464d026a66a175a013d1f7ad8de4cf12` | remote tip (RE-FROZEN round 3, 2027-01-02 — see history below). Delta over the directive anchor `42c011c…`: route-layer threadpool convergence + order-idempotency arbiter (`c1db4bf`), PostgreSQL adversarial parity + risk_limits precision (`cb5c1ea`), market regression runner (`60830a5`), then the **F2 FIX** (`b37b6b0`: `validate_alembic_ancestry` — graph-walked ancestry replacing the exact-head assertion, 16 regression tests, DB index/precision verification; operator contract `docs/integration-readiness.md`). **Two migrations** chain linearly: `be943b9f6cd8 → a1f2c4d7e8b9 → b2d3e4f5a6c7` (head, UNCHANGED by the F2 fix — no migration files touched). Verified: still exactly 3 heads, **zero content conflicts, zero DDL conflicts**; her `docs/b7-convergence.md` is the merge-time B7 briefing | REQUESTED — Eurelia to confirm freeze + clean state (no clean-tree statement at the tip yet) |
| `agent/morgaen-experience` | `c15da40902b986c4eb8e1d4c45e1eef4d5d308e5` | remote tip (RE-FROZEN round 4, 2027-01-02). His Mission 10 delta over `b4938d1` is seven frontend/e2e/docs commits (backend UNTOUCHED — path-limited diff over `src/ alembic/ pyproject.toml` empty): bounded turn cancellation, provider-state-aware AI journeys (roster-read; recorded skips when no free model is routable — never a fabricated pass), his single-backend acceptance matrix built from the LIVE peer registries (70-tool union, 32-table union, the three divergent heads confirmed — `docs/morgaen-mission-10-acceptance-matrix.md`), E2E harness fixes (**M10 final harness `6da8ce1`**; M09's `1cef7a0` remains an ancestor), his M10 report | **CONFIRMED** — his M10 report: remote == local at handoff, clean tree, verified after push; vitest 220/220, build 116.64 kB gzip; unified preflight fail-closed preserved |

**Freeze requests:** Zhimski's and MORGÆN's freezes are CONFIRMED (see
their rows above). Eurelia is asked (via this proposal, relayed by the
lead) to freeze feature commits and reply with her final SHA +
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

**Re-freeze round 3 (2027-01-02):** Eurelia advanced `60830a5…` →
`b37b6b0…` with ONE commit — **the F2 fix itself**:
`validate_alembic_ancestry` in `scripts/market_regression.py` (the
graph is WALKED: exactly one effective head required,
`b2d3e4f5a6c7` must be present AND ancestral with a distance proof,
the full required chain verified, the ACTUAL database checked —
single-head `alembic_version`, market tables, the partial unique
index `uq_orders_user_idempotency`, `risk_limits` precision — plus
`alembic check` drift). The exact-head assertion is GONE. Her 16
regression tests cover all five mandatory scenarios and more
(pre-M09 rejection, merged/linear/exact-head acceptance, unrelated
branch, divergent branch, multiple heads, broken graph, DB
validation, drift). **F2 is RESOLVED BY PEER** — the manifest
finding carries the full evidence, pinned read-only at her recorded
tip by `tests/test_peer_compatibility.py::test_f2_fix_is_pinned_at_the_peer_tip`.
No migration files were touched (heads and merge id UNCHANGED); no
src route/model changes. Her freeze + clean-state confirmation
remains REQUESTED.

**Re-freeze round 4 (2027-01-02):** MORGÆN advanced `b4938d1…` →
`c15da40…` (his Mission 10 handoff — frontend/e2e/docs only, backend
untouched; his acceptance matrix independently confirms the 70-tool
union, the 32-table database union and the three divergent migration
heads from the LIVE registries, matching this proposal's B1 matrix and
the migration map). His E2E harness now reads the platform's own model
roster (live turns only when a free model is actually routable —
recorded skips otherwise), which pairs with R8: his preflight can
machine-verify the strict evidence schema from
`docs/schemas/openapi-v1.json`. Freeze CONFIRMED per his M10 report.

**Re-freeze round 5 (2027-01-02):** Zhimski advanced `a1c409e…` →
`0a5015d…` (three tests/docs commits — backend untouched; the
evidence-adapter spec above, plus his dependency inventory and the
same ancestor-check self-reference fix Lin made in Mission 09). His
adapter SPEC is now the producer-side contract of Lin's platform
adapter — aligned to spec/1.0 exactly this mission (see the step-2
consolidation decision). Heads, merge id and every migration fact
UNCHANGED. At this point ALL FOUR peers have advanced during
Mission 10's closeout window (Eurelia rounds 3, MORGÆN round 4,
Zhimski round 5) — each caught by the freeze guards, each
re-verified read-only before being recorded. The freeze timestamp
above is the operative one; any later movement invalidates per the
rule and the live guards (they run in CI) will red-flag it.

**Mission 10 re-freeze (2027-01-02):** the whole repository was
re-frozen from live Git and the packet rebuilt — the machine-readable
freeze manifest is `docs/schemas/freeze-manifest.json` (guarded by
`tests/test_freeze_manifest.py`). MORGÆN's tip moved to `b4938d1` and
his report discrepancy is RESOLVED (see his row); Zhimski `a1c409e`,
Eurelia `60830a5`, main `667a7a5` unchanged. Mission 10 additionally
closed, on this branch: **R8** (strict typed
`SpecialistOut.evidence` at the API boundary — unknown keys rejected,
`evidence_schema_violation` typed read error, reserved
provenance-metadata keys protected against forgery, Zhimski's
vocabulary translated ONLY by the clearly named
`moneypulator.integration.zhimski_evidence` adapter; machine-verifiable
pre-journey via `docs/schemas/openapi-v1.json`), **B1** (one-backend
capability matrix `docs/candidate-capability-matrix.md` +
`docs/schemas/candidate-matrix.json`: zero tool-registry collisions,
zero dependency conflicts, zero settings collisions; all route
conflict candidates confined to the lin+eurelia surface this proposal
already documents), **B7 source-level reconciliation**
(`tests/test_b7_reconciliation.py`: all sync-DB routes threadpool
`def` on BOTH backend branches, `@committing` retained in the auth
path, exactly one OperationalError/PendingRollbackError honesty layer
at the union by construction, no shared Session anywhere), and the
**merged dependency plan**
(`docs/schemas/merged-dependency-plan.json`: 14-package union resolved
from a clean environment — never concatenated constraints — clean
install + full suite green under the resolved versions). F2 was subsequently RESOLVED BY PEER (Eurelia `b37b6b0`, round 3
re-freeze — see the history above and the manifest finding).

**Blocker status at the frozen tips** (register:
`docs/schemas/blocker-register.json`): B7 fixed, CONVERGED on BOTH
backend branches and SOURCE-LEVEL RECONCILED (Lin M04: threadpool
routes + `@committing`; Eurelia: M08 `f42bff5` + M09 `c1db4bf` — ALL
her routes now threadpool `def`, plus the unique
`OperationalError`/`PendingRollbackError` honesty handlers;
`tests/test_b7_reconciliation.py` proves all sync-DB routes threadpool
on both trees, `@committing` retained in the auth path, exactly one
honesty layer at the union, no shared Session) · **B8 CLOSED BY PEER**
(MORGÆN `810e616`: canonical
`observed_facts`/`deterministic_calculations`, pinned by
`tests/test_peer_compatibility.py` at his recorded SHA) · **R3 CLOSED
BY PEER** (`strategy_name` now required in his types) · **R8 CLOSED ON
LIN BRANCH** (strict typed `SpecialistOut.evidence`; see the register
entry) · R2 proven-not-a-blocker · R1 design-only (no migration
exists). **Remaining open blocker: B0 — the unified candidate itself,
which is exactly what this proposal requests approval to build.** One
open FINDING (not a blocker): F2 — Eurelia's market regression runner
hard-asserts her own migration head; it needs the graph-aware ancestry
validation (with its five required tests — see the manifest finding)
to run on the unified candidate.

## 2. Proposed branch and ancestry

```
main 667a7a5 ────────────────────────────────────────── (NEVER touched)
                                                       
agent/lin-platform 9cb2e85 ──┐
                             ├──► integration/mission-09   (NEW branch, ONLY after approval)
agent/zhimski-intel 0a5015d ─┤        created FROM 9cb2e85, then peers merged IN ORDER
agent/eurelia-market b37b6b0 ┤        (see §4); final tip = ONE full candidate SHA
agent/morgaen-exp c15da40 ───┘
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
git merge --no-ff 0a5015d455c03936d5fcbb4a6dfc9bce33d52492 -m "merge: Zhimski research/quant (re-frozen tip 0a5015d)"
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
3. **Evidence-adapter consolidation (new in round 5).** Zhimski's
   Mission 10 shipped the producer-side adapter CONTRACT
   (`evidence-adapter/1.0`, `docs/evidence-adapter-spec.md`) with a
   reference implementation in `tests/_evidence_adapter_reference.py`
   and round-trip tests (`tests/test_evidence_adapter_m10.py`). Lin's
   platform adapter
   (`src/moneypulator/integration/zhimski_evidence.py`) already
   implements that spec exactly (aligned in Mission 10: the one
   rename, fail-closed validation with the
   `evidence_adapter_rejected` marker, null/empty-item rejection,
   lossless copy). AT ASSEMBLY: the platform adapter is THE
   implementation; his round-trip tests re-point from the tests/
   reference to the platform adapter (his reference remains in-tree
   as an executable cross-check of the spec); his spec §6's
   `extra="ignore"` consumer premise is superseded by R8's strict
   `extra="forbid"` wire boundary — the adapter's output validates
   through the strict model by construction. No other change to
   either side.

### Step 3 — merge Eurelia (market/paper/SSE)

```bash
git merge --no-ff b37b6b07464d026a66a175a013d1f7ad8de4cf12 -m "merge: Eurelia market/paper (re-frozen tip b37b6b0)"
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
— now a HARD GATE (F2 resolved at her tip `b37b6b0`: the runner
validates the candidate's OWN ancestry — exactly one effective head,
`b2d3e4f5a6c7` ancestral, DB index/precision checks — instead of
asserting her exact head; 16 regression tests on her branch, pinned
read-only by `tests/test_peer_compatibility.py`); her merge-time B7
regression matrix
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
git merge --no-ff c15da40902b986c4eb8e1d4c45e1eef4d5d308e5 -m "merge: MORGÆN workstation (re-frozen tip c15da40)"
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
- **Freeze pre-flight:** `git fetch origin && git ls-remote origin` —
  every tip must still equal `docs/schemas/freeze-manifest.json`
  (`python -m pytest tests/test_freeze_manifest.py -q`); any movement
  requires fresh owner approval.
- `python scripts/integration_gates.py` **twice consecutively** (GREEN,
  identical summaries)
- **Capability matrix regenerated on the published candidate:**
  `python scripts/candidate_matrix.py --json <tmp> --markdown <tmp>`
  must show ZERO tool/dependency/settings conflicts at the candidate's
  own refs (the B1 invariants, now enforced against the real tree).
- **Zhimski's quant candidate pack** against THE candidate:
  `CANDIDATE_SHA=<the published candidate SHA> python -m pytest
  tests/test_candidate_pack_m09.py -q` (his six flows, including the
  full chart flow that his own branch can only assert as an honest
  503)
- **Eurelia's market-layer regression runner** against THE candidate:
  `python scripts/market_regression.py --root . --db-url <throwaway
  DB> [--json report.json]` (pre-flight root check, migration+drift,
  app smoke, her seven focused suites — F2 resolved at her tip
  `b37b6b0`, the runner now validates candidate ancestry and is a hard
  gate)
- **Merged dependency rehearsal re-run on the candidate's own
  pyproject:** regenerate the lock from a clean venv over the
  candidate's DECLARED dependencies (never concatenate per-branch
  constraints), then clean-install and run the full suite
  (`docs/schemas/merged-dependency-plan.json` records the method and
  the Mission 10 rehearsal).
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
