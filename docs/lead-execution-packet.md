# Lead Execution Packet — Authorised Three-Way Migration Reconciliation

**FOR THE LEAD ARCHITECT ONLY. Nothing here has been executed.** All
four branches remain independent (Mission 08 boundary). This packet
consolidates everything the lead needs to execute the reconciliation
on the authorised merged candidate, with evidence from this branch.

**Prepared by:** Lin, `agent/lin-platform` (integration base
`9cb2e85…`) · 2027-01-01, REVISED for Mission 10 (2027-01-02).
**Mission 10 status:** the repository was re-frozen from live Git and
the packet rebuilt into an internally consistent, machine-guarded
approval packet. New companion artifacts:
`docs/schemas/freeze-manifest.json` (the freeze, guarded by
`tests/test_freeze_manifest.py`) · `docs/candidate-capability-matrix.md`
+ `docs/schemas/candidate-matrix.json` (the B1 one-backend matrix) ·
`docs/schemas/merged-dependency-plan.json` +
`docs/schemas/merged-constraints-evidence.txt` (the §dependency plan,
rehearsed in a clean venv). The assembly sequence still lives in the
APPROVAL-GATED proposal `docs/integration-branch-proposal.md` (this
packet remains the migration-safety authority for it).
**Companion documents:** `docs/integration-runbook.md` (step-by-step
procedure) · `docs/migration-map.md` (graph snapshot) ·
`docs/schemas/blocker-register.json` (blockers) ·
`docs/schemas/integration-manifest.json` (contracts/SHAs).

## 1. Exact parent graph (verified 2027-01-01 from Git, all four tips)

```
7ea7be7dc5ee → fdd0a4f2b791 → 1c9198287f6e → f9897e0e42ab ─┬─ ffc887dbbea6 → a7c94e2bd301        (Lin)
                                                            ├─ 55a0b68f279a                         (Zhimski)
                                                            └─ be943b9f6cd8 → a1f2c4d7e8b9
                                                                              → b2d3e4f5a6c7          (Eurelia, re-frozen M09)
```

| Divergent head | Owner branch | Owner branch SHA at preparation |
|---|---|---|
| `55a0b68f279a` (forward_decisions/evaluations) | `agent/zhimski-intelligence` | `a1c409e7253b0cb90c8942d2bbc60503553ca736` (re-frozen tip; head UNCHANGED - his post-freeze delta is additive tests/docs only, verified by path-limited diff) |
| `a7c94e2bd301` (ai_turns/stored_files + mime widen) | `agent/lin-platform` | `9cb2e8543f6e8b62066c8102c5670169fdcb0f12` (frozen integration base) |
| `b2d3e4f5a6c7` (risk_limits pct precision, chained on `a1f2c4d7e8b9` orders-idempotency, chained on `be943b9f6cd8` paper_fills) | `agent/eurelia-market` | `60830a5c343294d631dfb8e30e2e1747ddd714e4` (re-frozen tip, round 2; her head MOVED from `be943b9f6cd8` - two new linear migrations, zero content/DDL conflicts re-verified via `scripts/migration_map.py`) |

Shared prefix byte-identical across branches · **zero content
conflicts · zero DDL conflicts** (hard precondition — the map asserts
both; if a peer moves before integration, RE-RUN
`python scripts/migration_map.py` and require zero again).

MORGÆN contributes no migrations (frontend + e2e only).

## 2. The deterministic merge revision (contents, pre-validated)

The generator is deterministic: **the same three heads always produce
the same revision id** — for the re-frozen heads
(`55a0b68f279a`, `a7c94e2bd301`, `b2d3e4f5a6c7`) that id is
**`mrg176412920527heads`** (sha256 of the sorted heads; it was
`mrg9c0b7de2e3b2heads` before Eurelia's round-2 re-freeze moved her
head to `b2d3e4f5a6c7`).
The rehearsal on this branch
(`tests/test_migration_map.py::TestIsolatedReconciliationRehearsal`)
validated the EXACT post-merge graph in an isolated copy: union of all
four branches' files → generated merge → fresh-database upgrade
through every revision (including Eurelia's two new ones) → **exactly
one head, `alembic_version` equals the merge id, all peer tables
present** (`users`, `mission_jobs`, `ai_turns`, `stored_files`,
`forward_decisions`, `paper_fills`).

Generate it on the merged candidate (do not hand-write):

```bash
python scripts/migration_map.py --emit-reconciliation alembic/versions
```

Expected output file: `alembic/versions/mrg176412920527heads_integration_head_merge.py`
with `down_revision = ('55a0b68f279a', 'a7c94e2bd301', 'b2d3e4f5a6c7')`
and an **empty `upgrade()`** — pure merge point, no DDL, no SQL (the
tool refuses to emit anything else and refuses to overwrite an
existing reconciliation revision). If the id differs, the heads
differ — stop and re-inspect.

## 3. Safe ordering for branch integration

1. **Base:** merge `agent/lin-platform` (platform spine: deadlock fix
   incl. **B7's root cause**, AI core, file intelligence, worker,
   contracts, harness, gates). It is the merge-base of all three peers
   (`0f9b89c`), so conflicts are additive-only from their side.
2. **Zhimski** `agent/zhimski-intelligence` — tools/engines; union
   `db/models.py` + `pyproject.toml`; re-parent nothing (the merge
   revision in step 4 handles ordering).
3. **Eurelia** `agent/eurelia-market` — SSE v1.2 + stream tools +
   PaperBroker + runner; union registrations (`app.py`,
   `api/routes/__init__.py`, `tools/builtin/__init__.py`).
4. **Generate the merge revision** (§2) and commit it.
5. **MORGÆN** `agent/morgaen-experience` — frontend + e2e LAST; his
   E2E boots the fully merged backend.
6. After EACH merge: `python scripts/doctor.py` →
   `alembic upgrade head && alembic check` →
   `python scripts/integration_gates.py` (twice) → frontend gates when
   shared frontend files are touched → E2E last.

## 4. Pre-checks (all must pass before step 4)

```bash
python scripts/doctor.py                                   # exit 0
git status --short                                          # CLEAN
python scripts/migration_map.py                            # heads (3); content conflicts: 0; integrity errors none
python -m pytest tests/test_migration_map.py -q            # incl. the isolated rehearsal
python scripts/export_manifest.py                          # recorded peer SHAs == actual refs
```

## 5. Backup commands (restore point — verify non-empty before proceeding)

```bash
pg_dump "$MONEYPULATOR_DATABASE_URL" > integration-backup-$(date +%Y%m%d%H%M%S).sql
psql "$MONEYPULATOR_DATABASE_URL" -c "SELECT version_num FROM alembic_version"   # record it
# SQLite dev: cp moneypulator.db moneypulator.db.bak
```

## 6. Execution + post-checks

```bash
python scripts/migration_map.py --emit-reconciliation alembic/versions
alembic upgrade head          # transactional per revision; the merge point only touches alembic_version
alembic check                 # "No new upgrade operations detected"
python scripts/integration_gates.py && python scripts/integration_gates.py   # twice, identical
python -m pytest tests/test_postgres.py -q                                   # on real PostgreSQL
python scripts/integration_harness.py --candidate .                          # stream surface now exercised
python scripts/migration_map.py --markdown docs/migration-map.md             # re-snapshot: ONE head
```

## 7. Downgrade/restore limitations — what downgrade CANNOT undo

**Rule: downgrade reverses SCHEMA, never DATA.** Every peer revision's
downgrade drops the tables its upgrade created — rolling back past any
branch's revision DESTROYS that branch's data (`ai_turns`+
`stored_files`, `forward_*`, `paper_fills`); the initial platform
downgrade drops **21 tables** (the entire schema); the mime-widen
downgrade (`a7c94e2bd301`) refuses when long mime rows exist (guarded
— correct). Therefore:

- `alembic downgrade -1` from the merge head is SAFE (re-exposes the
  three heads; the merge point is schema-empty).
- ANY deeper downgrade is a **data-destroying operation requiring the
  step-5 backup restore** instead: `psql < integration-backup-*.sql`,
  re-pinning `alembic_version` to the recorded value if needed.
- Data written by peer features after integration exists only in the
  backup once its revision is downgraded — there is no downgrade path
  that preserves it.

## 8. Blockers to clear BEFORE integration (see the machine register)

The blocker register (`docs/schemas/blocker-register.json`) is the
authoritative list with owners, evidence and acceptance tests.
Mission 09 freeze verification (2027-01-01, re-frozen): B7 is fixed
AND CONVERGED on BOTH backend branches (Lin M04: threadpool routes +
`@committing`; Eurelia: M08 `f42bff5` + M09 `c1db4bf` — ALL routes
now threadpool `def` on her branch too, plus her unique
`OperationalError`/`PendingRollbackError` honesty handlers; her
`docs/b7-convergence.md` documents the merge resolution: only textual
conflict is `auth.py`); B8 and R3 are CLOSED BY PEER (MORGÆN 810e616
canonical keys; strategy_name required — both pinned by executable
tests). F2 is RESOLVED BY PEER (Eurelia `b37b6b0`, round 3 re-freeze): her
`scripts/market_regression.py` now validates the candidate's OWN
ancestry (graph-walked; exactly one effective head;
`b2d3e4f5a6c7` ancestral with distance proof; the ACTUAL database
checked — market tables, the partial unique index, risk_limits
precision; `alembic check` drift) with 16 regression tests covering
all five mandatory scenarios. Pinned read-only at her recorded tip by
`tests/test_peer_compatibility.py::test_f2_fix_is_pinned_at_the_peer_tip`
(manifest `F2-market-runner-head-assertion`). The only remaining blocker is B0
itself — the unified candidate, whose assembly requires the owner's
written approval of `docs/integration-branch-proposal.md`.

Mission 10 additions (all closed on this branch, all machine-guarded):

- **R8 CLOSED** — `SpecialistOut.evidence` is now STRICTLY TYPED at
  the API boundary (`api.schemas.SpecialistEvidence`, unknown keys
  rejected; typed `evidence_schema_violation` read error; reserved
  provenance keys protected against client forgery; Zhimski's native
  `calculations` translated only by the clearly named
  `moneypulator.integration.zhimski_evidence` adapter — never a global
  alias). Machine-verifiable pre-journey via
  `docs/schemas/openapi-v1.json`.
- **B1 one-backend capability matrix** —
  `docs/candidate-capability-matrix.md`: zero tool-registry
  collisions, zero dependency conflicts, zero settings collisions;
  every route conflict candidate confined to the lin+eurelia surface
  the proposal's step 3 already resolves; Eurelia's `agents.py`
  CONVERGED to lin's exact content (file-level B7 evidence).
- **B7 source-level reconciliation** —
  `tests/test_b7_reconciliation.py`: every sync-DB route handler is
  threadpool `def` on BOTH backend trees; `@committing` retained in
  the auth path; lin registers NEITHER honesty handler so exactly one
  OperationalError/PendingRollbackError layer exists at the union; no
  shared SQLAlchemy Session anywhere (per-request factory only).
- **Merged dependency plan** —
  `docs/schemas/merged-dependency-plan.json`: 14-package union of the
  four branches' declarations (zero conflicts), resolved ONCE from a
  clean environment (never concatenated constraints), clean-installed
  against this branch with the full suite green.
- **Migration rehearsals** —
  `tests/test_migration_map.py::TestPerBranchStartingSchema`: a REAL
  database at EACH branch's head converges to the single merge head
  with every peer table present (plus the existing full-union
  rehearsal).
