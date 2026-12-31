# Error Handling

## Single problem envelope

Every failure — expected or unexpected — returns one JSON shape:

```json
{
  "error": {
    "code": "not_found",
    "message": "conversation not found",
    "details": null,
    "trace_id": "req_1a2b3c4d"
  }
}
```

`trace_id` equals the request correlation id (`X-Request-ID` honoured,
echoed on every response) — give it to operators when debugging; server
logs carry the same id.

## Error codes

| HTTP | Code | Meaning |
|---|---|---|
| 422 | `validation_failed` | Input failed schema validation (`details.errors[]` with `loc`/`message`/`type`). Also tool-level invalid input (e.g. bad arithmetic expression). |
| 401 | `unauthenticated` | Missing/invalid/expired/revoked credentials. |
| 403 | `forbidden` | Authenticated but missing permissions (`details.missing[]`). |
| 404 | `not_found` | Resource missing **or owned by another user** (isolation: no existence leak). |
| 409 | `conflict` | E.g. username already exists. |
| 429 | `rate_limited` | Token bucket empty; `Retry-After` header + `details.retry_after_seconds`. |
| 409 | `risk_limit_reached` | Order refused by the server-side risk guardian (`details.limit`, `details.reason`); a `RISK_LIMIT_REACHED` event and user notification are emitted. |
| 503 | `provider_failure` | External market-data/broker call failed (network, HTTP 5xx, malformed payload, stale data, rate limit with `details.retry_after_seconds`). Never fabricated as success. |
| 503 | `tool_unconfigured` | Tool is honest about not being operational (`details.status`, `details.hint`). |
| 503 | `no_agent_available` | No operational agent advertises the requested capability. |
| 500 | `tool_execution_failed` | Tool raised unexpectedly or timed out (`details.reason` sanitised). |
| 500 | `config_invalid` | Runtime configuration is inconsistent. |
| 500 | `internal_error` | Unexpected failure; details logged server-side only. |

## Server-side discipline

1. **Central handling.** Route code raises typed `AppError`s; the
   exception handlers in `api/errors.py` render the envelope. FastAPI's
   own validation errors are converted to the same shape.
2. **Sanitised externally, verbose internally.** Unhandled exceptions log
   full detail (JSON logs with `exception` field and `trace_id`) and
   return a generic `internal_error`.
3. **Mission isolation.** Task failures are recorded as failed outcomes;
   the mission aggregates and continues (`partial`/`failed` statuses) —
   one bad task never kills the run.
4. **Failure evidence survives.** Failed tool invocations commit their
   execution records even though the HTTP request fails; security
   denials/failures are audited in independent transactions.
5. **Honest degradation.** Readiness reflects real component state —
   a running process never reports healthy by itself
   (`docs/architecture.md`, observability section).
6. **Structured logging.** One JSON line per event: level, logger,
   message, request/trace ids, redacted extras; sensitive keys
   (`secret`, `token`, `password`, `api_key`, …) are replaced with
   `[redacted]`.
