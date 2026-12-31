# R1 — Watchlist & Memory Contract Proposal (DESIGN ONLY)

**Status: PROPOSAL. Nothing here is implemented, migrated or claimed to
exist.** No migration is added on this branch; the schema below lands
only after lead-controlled migration integration is authorised
(Mission 08 boundary). Verified current state: **no server-side
watchlist surface exists anywhere in the codebase** (grep-verified;
the adjacent real surface is the price-alert rules).

**Owner of the eventual implementation:** Lin (`agent/lin-platform`).
**Verified-at:** `agent/lin-platform@1faef5f` (2027-01-01).

## 1. Design constraints (from the platform's existing patterns)

- **Per-user enforced isolation**: every row carries `user_id`; all
  queries filter by the caller; foreign ids are indistinguishable from
  missing ones (404, no existence leak) — identical to memories,
  files, alert rules and jobs.
- **Stable opaque ids**: `new_id("wli")` → `wli_<24 hex>` — the same
  shape every other resource uses (`fil_`, `mem_`, `msn_`).
- **Instrument validation**: the authoritative validator ALREADY
  EXISTS — `trading/instruments.py:InstrumentSpec` (symbol pattern
  `^[A-Z0-9./\-]+$`, 1–32 chars, uppercase; full coherence checks:
  pip/tick expressibility, volume bounds, conversion-rate presence).
  The watchlist reuses it; no new validation logic is invented, and
  the platform never fabricates quotes for listed instruments.
- **Agent access mirrors the alerts pattern**: alert rules are tools
  (`alerts.rule.set/list/evaluate`); watchlist items get the same
  tool trio so specialists can read a watchlist with evidence.

## 2. Proposed minimal contract (v1, additive)

Flat per-user items — no nested list resource in v1 (the UI's
"lists" need is served by a `list_label` string until real demand
exists; fewer resources = smaller tenancy surface).

### HTTP surface (auth: bearer; scope `market:read` for reads,
`market:write`** **NEW PERMISSION — additive to the user role)

| Method & route | Semantics |
|---|---|
| `POST /api/v1/watchlist/items` | add `{symbol, list_label?, note?, instrument_spec?, position?}` → 201 item; symbol validated by the InstrumentSpec pattern; `instrument_spec` (optional) validated by the full InstrumentSpec model so downstream sizing works; position defaults to append (max+1) |
| `GET /api/v1/watchlist/items` | the caller's items ordered by `(position, created_at)`; never another user's |
| `PATCH /api/v1/watchlist/items/{id}` | update `note?/list_label?/position?` (symbol immutable after create — changing an instrument is a delete+add, keeping audit clean) |
| `DELETE /api/v1/watchlist/items/{id}` | 204; idempotent 404 for foreign/missing |
| `POST /api/v1/watchlist/reorder` | `{item_ids: [...]}` — EXPLICIT whole-list ordering; the caller must own every id; the full new order is applied atomically |

### Tool surface (registry-enforced, same permission tiers)

`watchlist.add`, `watchlist.list`, `watchlist.remove` — mirroring the
alerts trio; allowlisted for `market_news` (read) and
`mission_operator`.

### Request/response schema (pydantic, `extra="forbid"` everywhere)

```python
class WatchlistItemIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=32,
                        pattern=r"^[A-Z0-9./\-]+$")
    list_label: str = Field(default="default", max_length=64)
    note: str = Field(default="", max_length=2000)
    instrument_spec: InstrumentSpec | None = None
    position: int | None = Field(default=None, ge=0)

class WatchlistItemOut(BaseModel):
    id: str                      # wli_<24 hex>
    symbol: str
    list_label: str
    note: str
    position: int
    has_instrument_spec: bool    # the spec itself is NOT echoed in
                                 # list responses (payload bounding)
    created_at: datetime
    updated_at: datetime
```

### Ordering & concurrency semantics (explicit, deterministic)

- `position` is a dense integer per (user, list_label); create without
  position appends at `max(position)+1`.
- **Reorder is the only bulk mutation** and takes the FULL ordered id
  list: one atomic transaction assigns `0..n-1`. Concurrent reorders
  are last-write-wins WHOLE-LIST (never interleaved) — the simplest
  semantics that cannot corrupt ordering; clients re-GET after 409s.
- Single-item PATCH is last-write-wins per field with `updated_at`
  (TimestampMixin) — no optimistic concurrency in v1; an `If-Match:
  <updated_at>` stage is proposed later only if real conflicts appear.

### Errors

Standard envelope: 401 `unauthenticated`; 403 `forbidden` (missing
scope, audited); 404 `not_found` (foreign/missing item — no existence
leak); 422 `validation_failed` (bad symbol/spec); 409 `conflict`
(reorder names an id not owned or not in the caller's list set).

## 3. Migration impact (PROPOSAL — NOT ADDED)

One new table, one revision, chained after the head that exists at
lead-integration time (today `a7c94e2bd301` on this branch; on the
integrated candidate it chains after the three-way merge revision —
see docs/lead-execution-packet.md):

```
watchlist_items:
  id            String(44) PK          -- wli_<24 hex>
  user_id       String(44) FK users.id ON DELETE CASCADE, NOT NULL
  symbol        String(32) NOT NULL
  list_label    String(64) NOT NULL DEFAULT 'default'
  note          Text NOT NULL DEFAULT ''
  position      Integer NOT NULL
  instrument_spec JSON NULL            -- full validated InstrumentSpec
  created_at    DateTime NOT NULL
  updated_at    DateTime NOT NULL
  UNIQUE (user_id, list_label, symbol)  -- no duplicate listings
  INDEX (user_id, list_label, position)
```

Downgrade: drops only this table (created by the same revision) —
**data-loss on downgrade is the table itself**; the lead packet's
restore rules apply.

## 4. Current conversation/memory persistence — honest statement

- Conversations, messages (incl. persisted specialist evidence),
  memories, AI-turn provenance, alert rules, jobs and paper accounts
  are ALL **server-side and per-user**. Any device presenting the
  user's bearer credential sees identical server state — that is
  server-side consistency, which is the platform's actual (and
  sufficient) cross-device story.
- What does NOT exist and is NOT claimed: Google sign-in (the
  `auth_identities` table is schema-reserved ONLY), any device-sync or
  offline protocol, third-party auth, or account merging.
- Existing export affordance: `GET /api/v1/memories/export` (per-user
  JSON) — the honest data-portability path today.

## 5. Staged account-scoped rollout (proposal)

1. **Stage 1 (this proposal)** — watchlist CRUD + tools, bearer-auth,
   account-scoped; memory/conversation unchanged (already server-side).
2. **Stage 2 (after lead approval)** — the migration + implementation
   on this branch, with the full tenancy/audit/contract-test battery
   (mirroring test_tenancy.py: cross-user 404 indistinguishability,
   reorder atomicity, audit attribution).
3. **Stage 3 (only with real credentials + explicit authorisation)** —
   Google OIDC on the reserved `auth_identities` seam; until then it
   stays schema-reserved and unclaimed.

**Acceptance test (for the register):** the Stage-2 suite must prove
cross-user isolation on all five operations, reorder atomicity under
concurrency, symbol/spec rejection, and tool-path permission checks —
the same evidence bar as every existing surface.
