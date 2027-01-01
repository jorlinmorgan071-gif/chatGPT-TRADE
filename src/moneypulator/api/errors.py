"""Central HTTP error handling - one problem envelope for every failure."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import OperationalError, PendingRollbackError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse

from ..errors import AppError, ErrorCode
from ..logging import get_logger, request_id_var

log = get_logger("moneypulator.http.errors")

_STATUS_CODES = {
    400: ErrorCode.VALIDATION_FAILED,
    401: ErrorCode.UNAUTHENTICATED,
    403: ErrorCode.FORBIDDEN,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.NOT_FOUND,
    409: ErrorCode.CONFLICT,
    422: ErrorCode.VALIDATION_FAILED,
    429: ErrorCode.RATE_LIMITED,
    500: ErrorCode.INTERNAL,
    503: ErrorCode.UNAVAILABLE,
}


def _problem(
    *,
    http_status: int,
    code: str,
    message: str,
    details=None,
    trace_id: str | None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=http_status,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details,
                "trace_id": trace_id,
            }
        },
        headers=headers,
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return _problem(
            http_status=exc.http_status,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            trace_id=request_id_var.get(),
            headers=exc.headers,
        )

    @app.exception_handler(OperationalError)
    async def _database_busy(request: Request, exc: OperationalError) -> JSONResponse:
        """SQLite write-lock contention (e.g. 'database is locked') is an
        EXPECTED transient state under concurrent writers, not an internal
        bug: surfaced as an honest retryable 503 (never a raw 500) with
        the engine error class logged server-side only. SQLAlchemy wraps
        follow-on failures as PendingRollbackError (whose .orig is the
        ORIGINAL lock error) - same honest treatment."""
        original = getattr(exc, "orig", None) or exc
        log.warning(
            "database busy (retryable)",
            extra={
                "path": request.url.path,
                "exception_class": original.__class__.__name__,
            },
        )
        return _problem(
            http_status=503,
            code=ErrorCode.UNAVAILABLE,
            message=(
                "the database is busy under concurrent writes; retry shortly"
            ),
            trace_id=request_id_var.get(),
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(PendingRollbackError)
    async def _rolled_back(request: Request, exc: PendingRollbackError) -> JSONResponse:
        """A session whose transaction was rolled back after a mid-request
        DB failure (commonly the write-lock error surfacing late). The
        request honestly failed and is retryable - never a raw 500."""
        log.warning(
            "request rolled back after a database error (retryable)",
            extra={"path": request.url.path, "exception_class": exc.__class__.__name__},
        )
        return _problem(
            http_status=503,
            code=ErrorCode.UNAVAILABLE,
            message=(
                "the request was rolled back after a transient database "
                "error; retry shortly"
            ),
            trace_id=request_id_var.get(),
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": [str(p) for p in e.get("loc", [])],
             "message": e.get("msg", ""), "type": str(e.get("type", ""))}
            for e in exc.errors()
        ]
        return _problem(
            http_status=422,
            code=ErrorCode.VALIDATION_FAILED,
            message="request validation failed",
            details=errors,
            trace_id=request_id_var.get(),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _problem(
            http_status=exc.status_code,
            code=_STATUS_CODES.get(exc.status_code, ErrorCode.INTERNAL),
            message=str(exc.detail),
            trace_id=request_id_var.get(),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Full detail server-side only; the client gets a sanitised response.
        log.error(
            "unhandled exception",
            extra={"path": request.url.path, "exception": repr(exc)},
        )
        return _problem(
            http_status=500,
            code=ErrorCode.INTERNAL,
            message="internal server error",
            trace_id=request_id_var.get(),
        )
