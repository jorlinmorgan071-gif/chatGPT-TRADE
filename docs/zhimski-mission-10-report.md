# Zhimski — Mission 10 Report

**Quant contract hardening, evidence adapter specification and candidate-pack readiness**

- Branch: `agent/zhimski-intelligence`
- Local HEAD at report write: `4c409232afff83f9e73deeab60da1e012f01a9e4`
- Working tree: clean
- Report date: 2027-01-01 22:27 UTC
- Status: **GO / NO-GO: GO** (see §10) — for the next *controlled integration stage* only, subject to the owner decisions in §9. This is **not** a production-readiness claim.

---

## 1. Scope and control boundary compliance

Mission 10 was executed strictly inside the freeze-and-closeout boundary:

- No branch creation, merge, cherry-pick, rebase, force-push, deletion or `main` modification. Only the assigned branch `agent/zhimski-intelligence` received commits; `main` was never touched (`667a7a53966e8aae8847cb0856a1cefedeec502e` at report time, unmodified).
- No integration mutations. No candidate assembly was performed — the owner has not approved candidate assembly; no approval was inferred from the directive PDF.
- No regeneration or hand-union of the shared lock/constraints — the dependency inventory (§6) is the input for exactly one resolver pass over the future merged tree, performed by the lead.
- No real-money execution, no paid-model usage, no fabricated live data or model availability.

---

## 2. Commits made this mission

| # | Full SHA | Subject | Post-commit gate (ruff / mypy / pytest) |
|---|----------|---------|------------------------------------------|
| 1 | `138100a6cfbf8f04cab02fe29fe1c93c82242fca` | feat(contract): evidence adapter spec + reference, candidate facts reporting, dependency inventory | 0 / 0 / **1 (RED — honestly recorded, see §3)** |
| 2 | `4c409232afff83f9e73deeab60da1e012f01a9e4` | fix(test): dependency-inventory SHA assertion uses ancestor check | 0 / 0 / 0 |
| 3 | (this report commit) | docs(zhimski): mission 10 engineering report | 0 / 0 / 0 (gate run post-commit) |

Deliverables in commit 1:

- `docs/evidence-adapter-spec.md` — the strict, versioned mapping specification (`evidence-adapter/1.0`) from Zhimski `{observed_facts, calculations, interpretations, hypotheses, missing_inputs}` to Lin `{observed_facts, deterministic_calculations, interpretations, hypotheses, missing_inputs}`. `calculations → deterministic_calculations` is the **only** rename; nothing inside Zhimski's quant domain was renamed or globally aliased. The adapter lives once, at the integration boundary, with fail-closed validation rules (null / non-list / non-string / empty items / unknown fields each rejected with named violations; empty *lists* are valid), verbatim item copying (no merging, no reformatting, no numeric coercion — original string preserved, `Decimal` untouched), source identifiers (`source_tool`, `source_trace_id`) passed through, and an explicit backwards-compatibility policy (additive fields ignored only when annotated; renames require a deprecation cycle). Platform-owned fields (`tool_references`, `quality`, `veto`, `veto_reason`) are out of scope for the adapter and never fabricated.
- `tests/_evidence_adapter_reference.py` — the executable reference form of the adapter (a test double for the future real integration adapter; nothing in `src/` is aliased).
- `tests/test_evidence_adapter_m10.py` — 27+ tests: round-trip meaning preservation (every item present exactly once, no invention, no loss, duplicates preserved), source-identifier pass-through, numeric content untouched, fail-closed rejections, empty-list validity, unavailability-never-zero, domain-vocabulary pinning (`Decision.model_fields["evidence"].annotation` carries `calculations`, **not** `deterministic_calculations` — proving no global alias), `strategy_name` required exactly where mission-creation schema requires it (`DemoMissionCreateInput` in `missions_alerts.py`; absent from `EvaluateInput` / `Research*` / `DatasetFileInput`), and `TestDependencyInventory` pinning the inventory artifact.
- Candidate-pack `candidate_facts` case + tests (§5).
- `docs/dependency-inventory.json` (§6).

## 3. Post-commit gate failure — honest record and root cause

After commit `138100a`, the post-commit gate was **RED**: `python -m pytest tests/ -q` exit 1, failing test `TestDependencyInventory::test_inventory_is_valid_and_reasoned`.

- **Root cause (test defect, not a source defect):** the inventory artifact is written *before* its own commit lands, so its recorded `verified_at_sha` (`a1c409e…`) is by construction the parent of the commit carrying it; HEAD had moved to `138100a`, and the test's equality-to-HEAD assertion was therefore unsatisfiable.
- **Fix (commit `4c40923`):** the assertion now verifies the recorded SHA resolves to a real commit (`git rev-parse --verify <sha>^{commit}`) **and** is an ancestor of (or equal to) HEAD (`git merge-base --is-ancestor <sha> HEAD`). A foreign or post-hoc SHA still fails the test. Per the always-green rule, feature work stopped at the red gate, the root cause was diagnosed, the fix landed as its own commit, and the gate was re-run to green.
- Post-fix full suite on the committed tree: ruff 0, mypy 0, **964 passed, 4 skipped**.

## 4. Environment, doctor and clean-install guarantee

- `python scripts/doctor.py` → exit 0 (all tools present and importable; actionable diagnostics available via the script).
- Bootstrap not required this mission (environment intact at session start); the constrained bootstrap path remains `scripts/bootstrap.sh` (installs with `-c constraints.txt`, 54-pin complete transitive closure, includes `python-multipart`).
- `bash scripts/verify_clean_install.sh` on the exact final tree → **exit 0**: throwaway fresh venv → constrained bootstrap → doctor → full suite green ("clean-install verification PASSED"). The 54-pin clean-install guarantee is preserved.

## 5. Candidate-pack readiness (§3 of the directive)

The candidate pack (`tests/candidate_probe.py` + `tests/test_candidate_pack_m09.py`) remains **candidate-agnostic**: `CANDIDATE_SHA` is environment-overridable and defaults to the pack's own HEAD resolved from git at runtime. It creates a **detached, read-only worktree** under tmp per run and never reads peer source trees. This mission extended it with the `candidate_facts` case, which reports — from inside the candidate worktree, using the candidate's own git — the candidate's **actual** SHA (resolved at runtime, never inferred from old reports), repository root, dirty-file list, alembic migration heads (read from the probe DB's `alembic_version`; single-head asserted), and source path; it **refuses** stale worktrees and split candidate roots.

Validated capability surface (flows exercised by the pack): tool inventory/scopes, chart upload → file API → `research.chart` (honest 503 when the candidate lacks the file layer), CSV → `dataset.csv` → `research.strategy`, `InstrumentSpec` → `risk.sizing`, evidence vocabulary presence, and distinct failure states (401 unauthenticated / 403 forbidden / 404 not_found / 422 validation_failed / 503 tool_unconfigured / 429 rate_limited — the 429 check runs in a dedicated 1-request tight app *outside* the outer TestClient context to avoid pool corruption).

Safeguards pinned (all green in the suite): no-lookahead mutation invariance, leakage mutation invariance, walk-forward isolation, regime evidence, realistic cost stress (descriptive only), minimum-sample refusal, WAIT first-class, Decimal-safe sizing. Unavailable metrics remain explicit `{"unavailable": true, …}` with notes — never zero as proxy.

The candidate-side contract test for the adapter output exists (`tests/test_evidence_adapter_m10.py`) without changing the source-domain vocabulary; the reference adapter (`tests/_evidence_adapter_reference.py`) is clearly a double.

## 6. Merged dependency & environment readiness

`docs/dependency-inventory.json` (format `dependency-inventory/1.0`) records, machine-readably:

- `runtime_direct`: fastapi / uvicorn / sqlalchemy / alembic / pydantic / pydantic-settings — each with a reason; the fastapi entry carries the pinned evidence (unconstrained fastapi floats 0.128 → 0.170.9, under which Lin's app fails to import — the 54-pin set is proven necessary, not stylistic).
- `dev_direct`: pytest / httpx / ruff / mypy / reportlab (with reasons).
- `optional_extras`: intake extras (docx, PIL/openpyxl) + bootstrap-installed tooling.
- `peer_probe_dependency`: `python-multipart` (Lin's files-route dependency, required by the cross-branch probes).
- `duplicates_and_conflicts`: analysis performed — no duplicate direct requirements; no incompatible ranges found within the inventory; the cross-branch picture is **not** unioned here on purpose.
- `resolver_instructions`: **one resolver pass over the merged union of all four pyprojects, against the actual merged backend tree, by the lead** — per-branch constraints are never hand-united.
- `verified_at_sha` records the SHA at write time; the guarding test now verifies it is a real ancestor of HEAD (§3).

## 7. Evidence classification (per §5 of the directive)

- **Self-branch readiness (real, local):** ruff 0, mypy 0, full suite 964 passed + 4 skipped ×2 on the exact final tree; fresh-venv `verify_clean_install.sh` exit 0; doctor exit 0; evidence-adapter spec/reference/tests; dependency inventory; candidate pack self-hosted run (pack runs against its own branch as the stand-in candidate).
- **Fixtures / doubles (clearly named):** `_evidence_adapter_reference.py` (test double for the future real integration adapter); `_lin_file_contract.py`, `lin_tools_catalogue.json` (Lin-contract fixtures, pinned SHAs, env-overridable); probe DBs created fresh per run under tmp.
- **Requires the future unified candidate (NOT proven here):** the adapter's real integration form at the boundary; cross-branch end-to-end behavior; one-resolver-pass lock regeneration over the merged tree; alembic migration-head reconciliation across branches (Lin's integration manifest documents the fork); any claim of integrated proof. **No integrated proof is claimed — a branch-local pass is not unified integration proof.**
- **Live provider tests:** opt-in only; **not run** this mission (the 4 skipped are exactly these opt-in live tests). Vision provider availability is reported separately from the deterministic chart/OHLC evidence; no live data or model availability was fabricated.

## 8. Peers, fetches and SHA movement

- Fetch 1 (mission start): `git fetch origin` at **Fri Jan 1 21:40:19 UTC 2027** — `agent/lin-platform` `1e135a708c8c31799a227fa91c8109446bdccc37`, `agent/eurelia-market` `60830a5c343294d631dfb8e30e2e1747ddd714e4`, `agent/morgaen-experience` `b4938d13b95e39b54349bfdd7771dc29695892a8`.
- Fetch 2 (report time): `git fetch origin` at **Fri Jan 1 22:27:15 UTC 2027** (exit 0) — Lin **unchanged** at `1e135a7…`; Eurelia **moved** to `b37b6b07464d026a66a175a013d1f7ad8de4cf12`; MORGÆN **moved** to `c15da40902b986c4eb8e1d4c45e1eef4d5d308e5`. `main` at `667a7a53966e8aae8847cb0856a1cefedeec502e`.
- **Peer movement during the mission window: yes** (two of three peers advanced). All peers were inspected read-only; nothing was merged or cherry-picked. Any future integration stage must re-fetch and re-resolve peer SHAs immediately before it starts — the values above are already historical the moment this report is read.

## 9. Open blockers, residual risks, dependencies and required owner decisions

**Blockers (all owner-side, none technical on this branch):**
1. Candidate assembly approval — the owner must approve assembly of the unified candidate. If written approval is supplied, it must name the exact candidate branch, the exact frozen SHAs and the exact operation sequence; approval is never inferred from this or any report.
2. Lock/constraints regeneration — one resolver pass over the merged union of all four pyprojects, executed by the lead; this branch's 54-pin constraints remain the fallback guarantee for branch-local work.
3. CI adoption decision for the clean-install verification chain (optional but recommended).

**Residual risks:**
- Peer movement (§8): Eurelia and MORGÆN advanced during the window; their new surfaces have not been re-audited here and may add inventory the dependency-union must cover.
- Alembic migration chain forks per agent; reconciliation is documented (Lin's integration manifest) but unproven until the unified candidate runs a single-head check against the merged tree.
- The evidence adapter's *real* integration implementation is future work; only its specification and a validated reference double exist. Renames without a deprecation cycle remain forbidden by the spec's backwards-compatibility policy.
- Cross-branch end-to-end behavior (file layer → research tools, permission surface) is proven only against pinned fixtures/probes, not against a merged process.

**Dependencies:** the future unified candidate, one-resolver-pass lock regeneration, and the owner's operation sequence.

## 10. GO / NO-GO recommendation

**GO for the next controlled integration stage** — with the following strict framing: this branch is fully frozen, green and verified (ruff 0, mypy 0, 964 passed + 4 skipped twice, fresh-venv clean-install verification exit 0, clean tree, honest post-commit gate record including the one RED and its root-cause fix); the evidence adapter specification, the candidate-agnostic candidate pack with actual-SHA/root/migration-head facts, and the machine-readable dependency inventory give the integration stage everything it needs to start without re-deriving branch state.

The GO is conditional on the owner decisions in §9 (assembly approval naming exact branch/SHAs/sequence, single resolver pass, re-fetch immediately before the stage). It is **not** a production-readiness label, and no integrated proof is claimed: the unified candidate does not exist yet, and nothing here should be read as one.

---

*Zhimski, agent/zhimski-intelligence — Mission 10 closeout.*
