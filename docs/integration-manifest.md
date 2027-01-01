# Integration Manifest — Mission 05

> **SUPERSEDED (kept as history).** This Mission 05 narrative records
> the state and method of its time. Its reconciliation recipe
> (re-parenting peer heads) was superseded in Mission 07 by the
> **pure merge revision** with a deterministic sha256 id, and its peer
> SHAs are long stale. The current authorities are:
> `docs/schemas/integration-manifest.json` (machine-readable, drift-
> guarded) · `docs/integration-runbook.md` (procedure) ·
> `docs/migration-map.md` (generated graph snapshot) ·
> `docs/integration-branch-proposal.md` (the approval-gated candidate
> plan) · `docs/lead-execution-packet.md` (execution packet). Do not
> follow this document's recipe.

**Prepared by:** Lin (platform principal / integration contracts)
**Branch:** `agent/lin-platform`
**Date:** 2026-12-31 · all peer SHAs verified read-only via
`git fetch origin` + `git ls-remote` + source inspection (no peer
branch was merged, per directive).

## 1. Branch inventory (exact SHAs)

| Branch | SHA (remote head, verified) | Integrated into my branch at | Mission-04/05 delta on top of that |
|---|---|---|---|
| `agent/lin-platform` | Mission 05 head (this commit series; start `29959cd21c08c97450fdfbbba8ffc8ecc8714cf3` = Mission 04 final) | — | M05: adapter hardening, governance, evidence controls, file safety, metrics, PG proof, contracts |
| `agent/zhimski-intelligence` | `730f6ce1f4f8a005eeee1c2f2abe9bf28b3bf3f9` | `0c65c936…` (Mission 02 state, merged in Mission 03) | 12 commits: forward engine, strategy engine adapter, quant fixes, vol_squeeze/ema_pullback, backtest metrics, **chart OCR intelligence**, **CSV/XLSX dataset import + typed document evidence**, docs |
| `agent/eurelia-market` | `a467e28b64a95d2fc8e11013ffdd958f1fb27ee0` | `97ba57db…` (Mission 02 state, merged in Mission 03) | 9 commits: PaperBroker, mission runner on Lin's worker queue, strategy wiring, performance journal, Frankfurter FX, **Binance WebSocket + SSE API**, mission recovery + versioned risk limits, broker docs |
| `agent/morgaen-experience` | `56897c14d9cc1741a491a8eb7e62a43ed886db4d` | `1147b48…` (Mission 02 state, merged in Mission 03) | Merged my `0f9b89c` checkpoint; M04: conversational surface, agent timeline, background research jobs, chart quality, mobile/a11y, E2E with real worker |
| `main` | `667a7a53966e8aae8847cb0856a1cefedeec502e` (untouched) | — | — |

**Key structural fact (resolves the checkpoint mismatch):** all three
peer branches have `git merge-base` = `0f9b89c31c5ab8aac225674fc6ca2fa3b0a071fb`
— they all merged my Mission 03 integration checkpoint and built
Mission 04 on top of it. Nobody but me has my Mission 04/05 work
(`29959cd…` onwards); my AI/file/metrics surface is ADDITIVE from
every peer's point of view.

## 2. Verified peer contracts (from source, not report prose)

| Contract | Owner | Verified at | Source file(s) |
|---|---|---|---|
| `chart.parse`, `chart.analyze` | Zhimski | `730f6ce` | `tools/builtin/trading/chart_tools.py` |
| `dataset.csv`, `dataset.xlsx`, `documents.verify` | Zhimski | `730f6ce` | `tools/builtin/trading/dataset_tools.py` |
| `GET /api/v1/market/stream` (SSE) | Eurelia | `a467e28` | `api/routes/market_stream.py` (StreamingResponse, `text/event-stream`) |
| `market.stream.subscribe/unsubscribe/status` | Eurelia | `a467e28` | `tools/builtin/market_stream.py` |
| UI consumption surface | MORGÆN | `56897c1` | `frontend/src/api/endpoints.ts` (29 apiFetch calls) |

MORGÆN's UI consumes ONLY contracts that exist on my branch:
`/auth/*`, `/conversations/*`, `/memories/*`, `/mission-jobs/*`,
`/missions/*`, `/notifications/*`, `/tools/*/invoke`, `/agents`,
`/health/ready` + tools `market.quote/candles/health`, `strategy.list`,
`demo.*`, `risk.*`, `demo.mission.*`, `alerts.*`. **No frontend
consumes `/api/v1/ai/*` yet** — the conversational surface uses plain
message persistence. Adoption of the agent-turn endpoint is an
additive, non-breaking step for MORGÆN (see
docs/integration-contracts.md §1).

## 3. Compatibility and conflict map (for the lead architect)

### 3.1 Alembic chain FORK — the critical merge-order constraint

All three backend branches fork the migration chain from the same
parent `f9897e0e42ab` (Mission 03 head):

```
7ea7be7 → fdd0a4f2 → 1c919828 → f9897e0e ─┬─ ffc887dbbea6 → a7c94e2bd301   (Lin: ai_turns+stored_files, mime widen)
                                          ├─ 55a0b68f279a                   (Zhimski)
                                          └─ be943b9f6cd8                   (Eurelia: paper broker/execution source)
```

A plain `alembic upgrade head` after merging any two branches will
fail with multiple heads. **Reconciliation recipe (deterministic):**
after merging, create ONE merge revision whose `down_revision`
references the last merged head, e.g.
`down_revision = <tip of the final branch in the order below>`, or
re-parent the later-merged branch's first forked revision. The
reconciliation order should follow the merge order in §4 so each
branch's upgrade runs exactly once.

### 3.2 File-level conflict surface (predicted, from diff intersection)

| Peer | Files both sides changed since `0f9b89c` |
|---|---|
| Eurelia | `api/routes/__init__.py`, `app.py`, `config.py`, `db/models.py`, `tools/builtin/__init__.py`, 5 docs files |
| Zhimski | `db/models.py`, `pyproject.toml`, 4 docs files |
| MORGÆN | none in src (frontend + e2e only; shares `docs/` and CI file) |

Resolution guidance: all peer changes in these files are ADDITIVE
(registrations, settings fields, doc sections, model classes) —
union-merge both sides; the only structural work is the Alembic
reconciliation (§3.1) and re-running
`alembic upgrade head && alembic check` per merged branch.

### 3.3 Contract compatibility with my Mission 04/05 additions

- Additive for every peer: `/api/v1/ai/*`, `/api/v1/files`,
  `/api/v1/metrics`, governance roster fields, specialist evidence,
  risk_veto, probe endpoint.
- One documented behavior change: `file.image.analyze.vision`
  defaults to `false` (consent) — no current consumer passes it
  implicitly.
- My z-ai adapter/AI core does not touch any surface the peers
  modify; `tools/builtin/__init__.py` conflicts are pure
  registration-union.

## 4. Recommended integration order (lead architect)

1. **Base:** `agent/lin-platform` at Mission 05 head (this series).
   Rationale: it carries the platform spine (worker, AI core, file
   intelligence, metrics, deadlock fix) that both other backend
   branches already depend on (they built on `0f9b89c`).
2. **Merge `agent/zhimski-intelligence` @ `730f6ce`** — pure tool+
   engine additions; resolve `db/models.py`/`pyproject.toml` by
   union; re-parent `55a0b68f279a` after `a7c94e2bd301`.
3. **Merge `agent/eurelia-market` @ `a467e28`** — adds the SSE route
   + stream tools + PaperBroker + runner; union registrations; her
   runner extends my worker queue (same interfaces — she compiled
   against `0f9b89c`'s queue API, unchanged in M04/M05); re-parent
   `be943b9f6cd8` after the Zhimski reconciliation head.
4. **Merge `agent/morgaen-experience` @ `56897c1`** last — frontend
   + e2e only; verify their E2E against the fully merged backend
   (their harness boots the real API + real worker).
5. After each merge: `alembic upgrade head && alembic check`,
   backend gate (ruff/mypy/pytest), frontend gate, E2E; publish an
   updated OpenAPI artifact (`python scripts/export_openapi.py`).

## 5. Open items for the lead architect

- Adopt or decline generated TypeScript types (MORGÆN currently
  hand-writes them; artifact + policy in integration-contracts.md).
- Decide the AI-surface UI adoption (agent-turn endpoint + evidence
  fields are ready and un-consumed).
- The three-way Alembic reconciliation (§3.1) needs one authored
  merge revision at final integration.
