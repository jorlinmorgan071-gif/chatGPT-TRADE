"""HTTP middleware: request correlation ids, access logging, rate limiting."""

from __future__ import annotations

import time

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ..common import new_request_id
from ..errors import RateLimitedError
from ..logging import get_logger, request_id_var

log = get_logger("moneypulator.http")

_EXEMPT_PATHS = {"/health/live"}


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assigns a request id (honouring X-Request-ID), logs one access line."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request_id = request.headers.get("x-request-id") or new_request_id()
        token = request_id_var.set(request_id)
        started = time.monotonic()
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        duration_ms = int((time.monotonic() - started) * 1000)
        response.headers["X-Request-ID"] = request_id
        principal = getattr(request.state, "principal", None)
        log.info(
            "http_request",
            extra={
                "http": {
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                    "request_id": request_id,
                    "user": getattr(principal, "user_id", None),
                }
            },
        )
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Token bucket per bearer credential (hashed) or client IP."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in _EXEMPT_PATHS:
            return await call_next(request)
        limiter = request.app.state.rate_limiter
        auth_header = request.headers.get("authorization", "")
        token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        client_ip = request.client.host if request.client else "unknown"
        allowed, retry_after = limiter.allow(limiter.key_for(token or None, client_ip))
        if not allowed:
            error = RateLimitedError(retry_after)
            return JSONResponse(
                status_code=error.http_status,
                content={
                    "error": {
                        "code": error.code,
                        "message": error.message,
                        "details": error.details,
                    }
                },
                headers=error.headers,
            )
        return await call_next(request)
