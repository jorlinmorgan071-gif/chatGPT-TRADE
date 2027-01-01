# B7 Convergence — Mission 09 (Eurelia)

**Status:** analysis + implementation on `agent/eurelia-market` post-Mission-08
(`42c011c5…` → this commit). Peer reference: `agent/lin-platform@9cb2e8543f6e`
(read-only). No merges performed; this document is the merge-time briefing for
the lead's integration candidate.

## 1. The two B7 fixes are NOT equivalent — the distinct reproductions

**MORGÆN's live E2E (the original report):** `DELETE /auth/api-keys/{id}`
with an admin principal returned an unexplained **500** on Eurelia's build.

**Eurelia's reproduction (Mission 08, `f42bff5`):** a raw `sqlite3`
connection holding `BEGIN EXCLUSIVE` on the DB file while the admin DELETE
ran reproduced the escaping exception exactly:
`sqlalchemy.exc.OperationalError("(sqlite3.OperationalError) database is
locked")` from `[SQL: UPDATE api_keys SET last_used_at=? …]` — the
authentication write inside the request — surfacing as a raw **500**
because **no exception handler mapped `OperationalError`**. The
deterministic cause was the missing honesty handler, independent of
route execution style.

**Lin's reproduction (Mission 04, his branch):** an 8-writer memory-write
storm + admin DELETE mid-storm against an old Eurelia export produced
**5×500 and a ~25 s stall** — the async routes doing synchronous
SQLAlchemy *on the event loop*: a route whose in-body SQL waits out the
SQLite busy_timeout freezes the entire loop for the whole wait, stalling
every other request (cascade). His fix predates Eurelia's: the whole route
layer moved to threadpool `def` handlers plus an early-commit
(`@committing`) decorator that releases the write lock before the response
is serialised.

**What each fix actually covers:**

| | Lin (`9cb2e8543f6e`) | Eurelia (`42c011c5` → this commit) |
|---|---|---|
| DB routes off the event loop | ALL routes (threadpool `def`) | auth routes (M08) → **ALL routes (this mission)** |
| Early lock release | `@committing` on writes | — (commit at `get_db` teardown) |
| `OperationalError` honesty | none (generic 500 path; detail logged server-side) | **503 `unavailable` + `Retry-After: 1`** |
| `PendingRollbackError` honesty | none | **503 `unavailable` + `Retry-After: 1`** (M08 commit `42c011c`) |
| Lock-injection proof | storm test (his build) | `test_locked_admin_revoke_is_503_then_recovers_204` (deterministic) |

**Mission 09 gap found on Eurelia's branch and closed here:** the M08 fix
converted only the **auth** routes. `memories`, `conversations`, `agents`,
`missions`, `mission_jobs`, `telemetry` and `tools` were still `async def`
with synchronous SQLAlchemy — the same defect class. The in-body SQL
(`db.flush()`, `db.scalars()` …) executes on the event loop whenever a
request's body hits lock contention **after** its (threadpool-run)
authentication dependency already completed — exactly the multi-writer
storm shape. All DB-touching routes are now threadpool `def` handlers
(the SSE route's streaming generator legitimately stays async and
offloads its periodic credential re-validation through
`loop.run_in_executor`). Routes with no DB access (`health/*`,
`whoami`) stay async.

Disclosure: the in-body race window (auth completes lock-free, then body
SQL contends) could not be reproduced deterministically in isolation —
under a lock held for the entire request, the authentication dependency
runs first in the threadpool and absorbs the wait. The conversion is
class elimination + pattern convergence with Lin, not a
newly-reproduced 500 fix; the deterministic 500 reproduction remains
the M08 lock-injection test.

## 2. The conversion exposed a REAL product race — fixed at the DB level

With tool routes in the threadpool, two racing duplicate submissions
(same `idempotency_key`) reliably both passed the SELECT-then-INSERT
duplicate check and both inserted: **two orders, two fills**
(`test_racing_duplicate_submissions_create_one_order`, deterministic
after the conversion; intermittent before it). The lookup in
`demo.order.submit` was advisory only.

Fix (this commit): the **database is the arbiter** — a UNIQUE PARTIAL
index `uq_orders_user_idempotency ON orders(user_id, idempotency_key)
WHERE idempotency_key IS NOT NULL` (migration `a1f2c4d7e8b9`, works on
SQLite and PostgreSQL) + IntegrityError recovery in the tool: roll back,
re-read the original order, return it as the duplicate response — the
same recovery pattern as the mission-job enqueue. NULL keys (no
duplicate protection requested) are excluded from the index and remain
unrestricted. The mission-tick path is additionally protected (the
runner's at-most-one-tick serialization is the application guard; the
index is the database guard).

Migration note: the upgrade FAILS if existing rows contain duplicate
(user_id, idempotency_key) pairs — deliberately: integration must not
silently dedupe history.

## 3. Canonical integration implementation (the lead's merge decision)

- **Route style:** both branches are now identical in approach
  (threadpool `def` for every DB route). Take either side per file;
  there is no behavioural difference left. `auth.py` is the ONLY
  textual conflict (both branches changed the same signature lines);
  resolution: `def` handlers (both agree) + `@committing` decorators
  (Lin's hunks — take them, they only commit earlier).
- **Lock-window minimisation:** Lin's `@committing` (write routes commit
  before the response is built). Recommended: keep it — with Eurelia's
  503 honesty handlers it is pure improvement.
- **Error honesty:** Eurelia's `OperationalError` and
  `PendingRollbackError` handlers in `api/errors.py` are **canonical and
  unique** — Lin's branch has neither (his `errors.py` is untouched
  since the merge base `0f9b89c`), so no duplicate/conflicting handlers
  exist at merge time. Keep exactly one set (Eurelia's).
- **No other overlapping files:** from the merge base, Lin changed
  `deps.py` + `auth.py`; Eurelia changed `errors.py` + `auth.py` +
  (this mission) the seven route files + the orders model/migration.
  The only textual conflict is `auth.py`.

## 4. Merge-time regression matrix (all on this branch, `tests/test_b7_revocation.py`)

| Scenario | Test | Expected after integration |
|---|---|---|
| Owner self-revoke | `test_owner_self_revocation` | 204, key dead |
| Admin revoke (key + session principals) | `test_authorised_admin_revokes_user_key`, `test_admin_session_principal_revokes_user_key` | 204 with audit attribution to the acting principal |
| Scoped/narrowed admin | `test_scoped_admin_without_permission_is_403` | 403 before service |
| Unknown key | `test_missing_key_is_404_without_existence_leak` | 404 |
| Double revoke | `test_already_revoked_key_is_idempotent_204` | 204 idempotent |
| Unauthenticated / revoked session | `test_unauthenticated_revoke_is_401`, `test_revoked_session_cannot_revoke` | 401 |
| Concurrent write lock (deterministic) | `test_locked_admin_revoke_is_503_then_recovers_204` | 503 `unavailable` + `Retry-After: 1`, then 204 |
| Client retry | `test_client_honours_503_retry_after_and_succeeds` | Retry-After honoured ⇒ 204 |
| Multi-writer storm + admin revoke (Lin's scenario, real HTTP) | `test_admin_revoke_under_write_storm_zero_500_and_fast` | 8 writers all 201, revoke 204 fast, **zero 500s** |
| Event-loop freedom under lock wait | `test_loop_stays_responsive_while_a_route_waits_on_the_write_lock` | `/health/live` probes stay < 0.5 s while a request waits out its busy_timeout |
| Racing duplicate submissions | `test_paper_safety.py::TestAdversarialConcurrency` | exactly one order + one fill (DB-level arbiter) |

**Note for Lin's `TestAdminRevokeUnderStorm`:** it asserts every storm
write is exactly `201`. On the integrated tree, an unlucky write that
exhausts busy_timeout surfaces as honest **503** (Eurelia's handlers)
rather than 201. That is correct behaviour, not a failure of the fix; if
integration observes it, the assertion should accept `201 | (503 after
retry)`. It did not trigger in any run on this branch.

## 5. Mission 10 — canonical merge hunks (final, for the assembly step)

The exact resolution for the single textual conflict (`auth.py`), plus
the canonical winners for every overlapping concern:

1. **`api/routes/auth.py` (the only textual conflict):** take the
   sync `def` handlers (both branches agree on the conversion); within
   them take **Lin's `@committing` decorator hunks** (early write-lock
   release before the response is built — pure improvement; commit
   markers: `from ..deps import … committing` and one `@committing`
   line per write route). Eurelia's route bodies (owner/admin policy
   with audit attribution) are identical in intent on both branches —
   either body passes the shared regression matrix.
2. **`api/errors.py`:** Eurelia's `OperationalError` and
   `PendingRollbackError` handlers are the canonical, UNIQUE honesty
   layer (Lin's branch has none — `errors.py` unchanged since the
   merge base, so no duplicate/conflicting handlers can meet). Keep
   exactly one set.
3. **Route style everywhere:** all DB-touching routes are threadpool
   `def` handlers on Eurelia's branch since Mission 09's class
   elimination (agents, conversations, memories, mission_jobs,
   missions, telemetry, tools, auth); Lin's whole route layer is `def`
   + `@committing` on write routes. Where the merge presents both,
   take `def` + `@committing`. The SSE route stays `async` (streaming
   generator; its periodic credential re-validation is already
   `loop.run_in_executor`-offloaded). `health/*` and `whoami` (no DB)
   stay `async`.
4. **Idempotency arbiter (keep, both halves):** the unique partial
   index `uq_orders_user_idempotency (user_id, idempotency_key)
   WHERE idempotency_key IS NOT NULL` (migration `a1f2c4d7e8b9`) and
   the IntegrityError recovery in `demo.order.submit` (rollback,
   re-read the original order, `duplicate: true` response). Proven
   under concurrency on both SQLite and PostgreSQL: the loser of the
   race returns the SAME order id; exactly one order + one fill
   persist (`tests/test_paper_safety.py`,
   `tests/test_paper_pg.py`).
5. **Lock-contention honesty:** retryable 503 `unavailable` +
   `Retry-After: 1` (never a raw 500) for `OperationalError` and
   `PendingRollbackError` — the handlers above.

## 6. Session lifecycle verification (Mission 10)

"No SQLAlchemy Session is shared concurrently across threads/tasks"
— verified against the actual dependency-injection and lifecycle
code, not just route signatures:

- **HTTP requests:** `api/deps.py::get_db` opens ONE session per
  request from `app.state.session_factory`, binds it as the ambient
  session (event subscribers join this exact transaction), commits
  or rolls back, closes. FastAPI/Starlette resolve sync dependencies
  per request, and threadpool `def` routes run inside the request's
  dependency context — each concurrent request owns an isolated
  session. The 8-writer storm test is 8 concurrent requests = 8
  isolated sessions; the racing-duplicate test is 2 requests = 2
  sessions (their collision is the SQLite WRITE LOCK, which the
  unique index arbitrates — never a shared Session).
- **Mission worker (`worker/runner.py`):** holds the
  `session_factory` (a sessionmaker, thread-safe by design); every
  queue/lease/recovery operation opens its own scoped session via
  `with session_factory() as session:` (`worker/queue.py` ×6 sites).
  A worker thread never reuses another's session.
- **SSE re-validation (`routes/market_stream.py::_reauthenticated`):**
  opens its own SHORT session from the factory inside the function,
  and the function itself runs via `loop.run_in_executor` — one
  throwaway session per heartbeat validation, never the streaming
  request's session.
- **Tools (`tools/types.py::ToolContext.db`):** the request's own
  session, used only on the request's thread; the registry's
  `invoke` executes the tool synchronously in that same context.

No cross-thread Session sharing exists in the platform; the only
cross-thread coordination point is the SQLite write lock itself,
arbitrated by the DB (unique index) and surfaced honestly (503).
