# API Conventions

Base URL: `/api/v1`. Health lives outside the prefix (`/health/live`,
`/health/ready`). Machine-readable OpenAPI: `/openapi.json`; interactive
docs: `/docs`.

## Authentication

`Authorization: Bearer <token>` with either credential type:

- API key token `mpk_<key_id>.<secret>` (programmatic clients)
- Session token `mps_<secret>` (interactive clients; issue via
  `POST /api/v1/auth/sessions` using an API key)

Missing/invalid credentials ⇒ `401 unauthenticated`. Resources owned by
other users are `404`, not `403` (no existence leaks).

## Response shapes

- Single resources: the resource object.
- Collections: `{"items": [...], "limit": n, "offset": n}` with `limit` /
  `offset` query parameters (ranges documented per endpoint in `/docs`).
- Timestamps: ISO-8601 UTC (`created_at`, …).
- Ids: prefixed opaque strings (`usr_…`, `cnv_…`, `mem_…`, `msn_…`).
- Creation endpoints return `201`; deletion returns `204` with empty body.

## Error envelope (all errors, single shape)

```json
{
  "error": {
    "code": "validation_failed",
    "message": "human-readable summary",
    "details": {},
    "trace_id": "req_…"
  }
}
```

`trace_id` echoes the request correlation id (send `X-Request-ID` to
supply your own; the response carries it back). See
[error-handling.md](error-handling.md) for the code catalogue.

## Rate limiting

Token bucket per credential (or client IP when unauthenticated):
`MONEYPULATOR_RATE_LIMIT_REQUESTS` per `…_WINDOW_SECONDS` (default 240/60s).
Exceeded ⇒ `429 rate_limited` with `Retry-After` and
`details.retry_after_seconds`. `/health/live` is exempt.

## Endpoints

| Group | Endpoints |
|---|---|
| Health | `GET /health/live` · `GET /health/ready` (200 ready/degraded, 503 not_ready, with per-component status) |
| Auth | `GET /auth/whoami` · `POST /auth/api-keys` (admin) · `GET /auth/api-keys` · `DELETE /auth/api-keys/{key_id}` (owner/admin) · `POST /auth/sessions` (api-key only) · `GET /auth/sessions` · `DELETE /auth/sessions/{id}` |

**`DELETE /auth/api-keys/{key_id}` — corrected contract (B7, Mission
08, published for Lin and MORGÆN):** the OWNER (matching `user_id`) or
an authorised ADMIN (`admin:users` in the effective permission set —
full admin role, or a session minted from it) may revoke any key;
the audit row records the acting principal. Outcomes: owner/admin ⇒
`204` (idempotent — an already-revoked key is `204` again); a
non-owner, non-admin principal (including an admin-role key NARROWED
below `admin:users`) ⇒ `403` before service invocation; unknown key_id
⇒ `404`; unauthenticated ⇒ `401`. **No principal ever receives an
unexplained 500:** transient SQLite write-lock contention during the
request maps to `503 unavailable` with `Retry-After: 1` (retryable;
the same request succeeds after contention clears). The route executes
in the request threadpool (synchronous handlers), so lock waits never
block the event loop.
| Users | `POST /users` (admin) · `GET /users` (admin) |
| Conversations | `POST /conversations` · `GET /conversations` · `GET /conversations/{id}` · `POST /conversations/{id}/messages` · `GET /conversations/{id}/messages` |
| Memories | `POST /memories` · `GET /memories?q=&kind=&tag=` · `GET /memories/export` · `GET /memories/{id}` · `PATCH /memories/{id}` · `DELETE /memories/{id}` |
| Agents | `GET /agents` · `GET /agents/{id}` · `POST /agents` (agents:write) · `DELETE /agents/{id}` · `POST /agents/{id}/heartbeat` |
| Tools | `GET /tools` · `POST /tools/{name}/invoke` |
| Orchestrator | `GET /missions/workflows` · `POST /missions` (synchronous, unchanged) · `GET /missions` · `GET /missions/{id}` |
| Mission jobs (async) | `POST /mission-jobs` (202, non-blocking; `idempotency_key`?, `max_attempts`?) · `GET /mission-jobs` · `GET /mission-jobs/{job_id}` (includes linked mission) · `POST /mission-jobs/{job_id}/cancel` (queued only) |
| Telemetry | `GET /events?name=&limit=` (events:read) · `GET /audit-events` (admin:audit) · `GET /notifications` · `POST /notifications/{id}/read` |

## Example: run a mission

```bash
curl -X POST .../api/v1/missions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{
        "workflow": "research_question",
        "input": {
          "question": "position sizing sanity check",
          "expressions": ["100000 * 0.01", "sqrt(2)**2"],
          "cross_check": true,
          "memory_query": "risk rules"
        }
      }'
```

Response (abbreviated):

```json
{
  "mission_id": "msn_…",
  "workflow": "research_question",
  "status": "succeeded",
  "trace_id": "trc_…",
  "error_count": 0,
  "summary": {
    "question": "position sizing sanity check",
    "answers": {"100000 * 0.01": 1000.0, "sqrt(2)**2": 2.0},
    "cross_check_conflicts": [],
    "memory": {"count": 0, "memories": []},
    "computed_count": 2
  },
  "tasks": [
    {"task_key": "expr-0", "capability": "math", "status": "succeeded",
     "assigned_agent": "analyst", "attempts": 1,
     "output": {"expression": "100000 * 0.01", "value": 1000.0},
     "duration_ms": 2}
  ]
}
```

Mission semantics: `succeeded` (all tasks ok) · `partial` (some failed) ·
`failed` (all failed). Missions run synchronously in the foundation; the
record (and per-task rows, tool executions, events) is persisted either
way.

## Versioning policy

- Breaking changes require a new prefix (`/api/v2`) — never in-place.
- Additive changes (new optional fields, new endpoints, new event names)
- are non-breaking; clients must ignore unknown fields.
