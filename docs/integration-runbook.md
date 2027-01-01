# Lead-Run Procedure — Authorised Integration Reconciliation

**Status: PROCEDURE ONLY. Not executed.** The three-way migration fork
(`55a0b68f279a` Zhimski · `a7c94e2bd301` Lin · `b2d3e4f5a6c7` Eurelia,
all parented at `f9897e0e42ab`) is reconciled by the **lead architect
only**, after the authorised peer-branch merges exist. Nothing on any
agent branch executes this. Eurelia's head is re-frozen for Mission 09:
her chain is now `be943b9f6cd8 → a1f2c4d7e8b9` (order idempotency) `→
b2d3e4f5a6c7` (risk_limits precision).

Every step is transaction-safe and repeatable: each command either
succeeds completely or leaves the database at a known checkpoint, and
step 8 restores from the step-1 backup if anything fails.

## Precondition checklist (do not proceed if any fails)

```bash
python scripts/doctor.py                    # environment READY
git status --short                          # CLEAN tree on the integration branch
python scripts/migration_map.py             # expect: heads (3), content conflicts: 0
```

- The doctor must exit 0 (the gate environment is intact).
- The working tree must be clean — reconciliation is never generated
  over uncommitted edits.
- The map must report **zero content conflicts**: a shared-prefix
  revision whose content differs across branches is a REAL conflict
  that a merge revision cannot paper over. Stop and resolve it first.
- The freeze manifest must be CURRENT: every tip in
  `docs/schemas/freeze-manifest.json` equals the live remote
  (`python -m pytest tests/test_freeze_manifest.py -q`). A moved tip
  invalidates the plan — re-verify and re-approve first.

## The procedure

### 1. Backup (restore point)

```bash
# PostgreSQL (production path):
pg_dump "$MONEYPULATOR_DATABASE_URL" > integration-backup-$(date +%Y%m%d%H%M%S).sql
# Keep a copy of the CURRENT alembic version for a targeted restore:
psql "$MONEYPULATOR_DATABASE_URL" -c "SELECT version_num FROM alembic_version"
```

SQLite (dev): copy the database file. The backup is the rollback
plan's source of truth — verify it is non-empty before continuing.

### 2. Inspect the current heads (evidence, not assumption)

```bash
python scripts/migration_map.py --json | jq '.heads, .content_conflicts, .integrity_errors'
alembic heads        # must match the map: exactly the divergent heads, nothing else
```

### 3. Generate the merge revision (deterministic, pure)

```bash
python scripts/migration_map.py --emit-reconciliation alembic/versions
```

The generated revision:
- has **every current head** as its parent tuple (verified through
  alembic's own ScriptDirectory before the tool reports success);
- has a **deterministic id** (sha256 of the sorted heads — re-running
  on the same graph yields the same file; Python's salted `hash()` was
  the M06 implementation and is fixed);
- performs **NO schema operation** (`upgrade()` is a pure merge point;
  the tool asserts the body contains no `op.*`/SQL before finishing);
- is **refused** on malformed graphs (missing parents, cycles,
  duplicate revision ids) and on single-head graphs (nothing to
  reconcile). The tool never guesses.

Commit the generated file on the integration branch.

### 4. Upgrade (transactional per revision)

```bash
alembic upgrade head
```

Alembic runs each revision in its own transaction; the merge revision
itself changes only `alembic_version`. If a peer revision's DDL fails,
the database stays at the last successful revision — go to step 8.

### 5. Drift check (models == head)

```bash
alembic check      # "No new upgrade operations detected" required
```

### 6. Schema smoke tests (the harness, on the reconciled tree)

```bash
python scripts/integration_harness.py
python -m pytest tests/test_integration_harness.py tests/test_integration_contracts.py -q
python -m pytest tests/test_postgres.py -q      # on real PostgreSQL
python -m pytest tests/ -q                      # full default gate
```

The harness is data-driven: the SSE stream surface (absent on the
pre-integration component) is exercised automatically once the merged
candidate carries it.

### 7. Record the reconciliation

Re-run `python scripts/migration_map.py --markdown
docs/migration-map.md` on the reconciled tree (now one head) and
commit the snapshot with the merge-revision SHA in the message.

### 8. Rollback / restore plan (if ANY step fails)

- **Before step 4 committed anything harmful:** the merge revision is
  pure — `alembic downgrade -1` from the merge head re-exposes the
  divergent heads without touching schema.
- **Partial upgrade failure:** the database sits at the last
  successful revision; fix the failing revision, re-run
  `alembic upgrade head`.
- **Full restore:** reload the step-1 backup
  (`psql < integration-backup-*.sql`) and re-pin
  `alembic_version` to the recorded value if the dump's version differs
  from the desired checkpoint.

## What this procedure deliberately does NOT do

- No peer histories are rewritten; the merge revision is additive.
- No downgrade of peer revisions is performed (their downgrade paths
  drop the tables their upgrades created — the map's data-loss triage
  lists them; downgrading is only meaningful per-branch in development).
- No agent branch executes any step here.
