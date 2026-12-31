# Authentication and Security

## Identity model

- **Users** (`users` table) with roles: `admin`, `user`, `service`.
- **API keys** — programmatic credentials, format `mpk_<key_id>.<secret>`.
  Only `sha256(secret)` is stored; the raw value is shown exactly once on
  creation. Keys can carry `scopes` that **narrow** the role's permission
  set (never widen; service keys start with nothing and are granted
  explicitly).
- **Sessions** — interactive credentials `mps_<secret>` with expiry
  (default 7 days), issued only against API-key authentication, revocable,
  hash-only storage.
- **Bootstrap admin** — `MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN` ensures an
  `admin` user keyed to that token on startup (rotates on restart with a
  new value; unset ⇒ no bootstrap).
- **Google sign-in** — the `auth_identities` schema is reserved for OIDC
  identities; the sign-in flow itself is not implemented in the
  foundation (honest status, no half-working auth). Identity from any
  future provider will map to the same `users` + permissions model.

## Permission model

Roles map to permission sets (`security/permissions.py`):

- `user`: memory/conversations read+write, tools read+invoke,
  agents:read, orchestrator:run, notifications read+write, market:read,
  demo:trade.
- `admin`: everything incl. `admin:users`, `admin:audit`, `events:read`,
  `agents:write`, `real:trade`.
- `service`: explicit scopes only.

**Trading tiers are separate permissions:** `market:read` (read-only
market data), `demo:trade` (simulated only), `real:trade` (real money).
`real:trade` is additionally gated at configuration level:
`MONEYPULATOR_REAL_TRADING_ENABLED=true` requires the exact
acknowledgement string — see `docs/environment-variables.md`. The
platform ships with real trading **disabled**, and no code path can
enable it without both the flag and the acknowledgement.

## Enforced guarantees

1. **Fail-closed authentication.** Unknown, malformed, revoked or expired
   credentials are indistinguishable (constant-time hash comparison).
2. **Cross-user isolation by construction.** Every user-owned query
   filters by the authenticated `user_id`; other users' resources return
   `404`. Tested (`tests/test_isolation.py`).
3. **Secret hygiene.** No secret is ever stored in plaintext, logged
   (JSON logger redacts sensitive keys), returned twice, or committed.
   Configuration summaries mask database credentials.
4. **Audit trail.** Auth failures, permission denials, tool invocations
   and credential lifecycle are recorded in `audit_events` with actor,
   resource, result, reason and correlation id. **Denials/failures are
   written in independent transactions** so they survive the failing
   request.
5. **Rate limiting.** Per-credential (hashed key) or per-IP token bucket;
   `/health/live` exempt.
6. **Input validation everywhere.** Pydantic models at the API boundary,
   in tool inputs and in workflow inputs; list envelopes constrain
   `limit`/`offset`.
7. **Sanitised errors.** Clients receive code + message + `trace_id`;
   internal details (stack traces, SQL) stay in server logs.
8. **Session hygiene.** Expiry enforced at every authentication,
   revocation immediate, sessions cannot mint sessions.
9. **Injection-proof evaluation.** The arithmetic tool uses its own
   tokenizer/evaluator — `eval`/`exec` are never used (tested against
   `__import__`, `exec`, `eval` payloads).

## Operational notes

- Run behind TLS in production (reverse proxy); the server binds
  `127.0.0.1` by default.
- Set a strong `MONEYPULATOR_SECRET_KEY` in production (startup refuses
  without it); ephemeral keys are reported as a degraded health state.
- Rotate bootstrap tokens by changing the env var and restarting.
- Review `GET /api/v1/audit-events` (admin) for anomaly triage.

## Remaining concerns (tracked)

- No account lockout/brute-force counters beyond rate limiting yet.
- No CAPTCHA or email verification (no email subsystem yet).
- Google OIDC flow pending (`auth_identities` ready).
- Rate limiter state is per-process (single-process deployment assumed —
  matches the modular-monolith decision).
