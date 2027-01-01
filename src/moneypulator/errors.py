"""Central error taxonomy.

Every error surfaced by the API uses the problem envelope::

    {"error": {"code": "...", "message": "...", "details": ..., "trace_id": "..."}}

Internal details are logged server-side; clients receive sanitised messages.
"""

from __future__ import annotations

from typing import Any


class ErrorCode:
    """Stable machine-readable error codes (API contract, see docs/api-conventions.md)."""

    CONFIG_INVALID = "config_invalid"
    VALIDATION_FAILED = "validation_failed"
    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    RATE_LIMITED = "rate_limited"
    TOOL_UNCONFIGURED = "tool_unconfigured"
    TOOL_EXECUTION_FAILED = "tool_execution_failed"
    NO_AGENT_AVAILABLE = "no_agent_available"
    PROVIDER_FAILURE = "provider_failure"
    RISK_LIMIT_REACHED = "risk_limit_reached"
    UNAVAILABLE = "unavailable"
    #: Persisted specialist evidence failed the strict wire schema on
    #: read (data integrity violation — actionable message included).
    EVIDENCE_SCHEMA_VIOLATION = "evidence_schema_violation"
    INTERNAL = "internal_error"


class AppError(Exception):
    """Base class for all expected platform errors."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ErrorCode.INTERNAL,
        http_status: int = 500,
        details: Any = None,
        retryable: bool = False,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.details = details
        self.retryable = retryable
        self.headers = headers


class ConfigInvalidError(AppError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(
            message, code=ErrorCode.CONFIG_INVALID, http_status=500, details=details
        )


class InvalidInputError(AppError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(
            message, code=ErrorCode.VALIDATION_FAILED, http_status=422, details=details
        )


class UnauthenticatedError(AppError):
    def __init__(self, message: str = "authentication required") -> None:
        super().__init__(
            message, code=ErrorCode.UNAUTHENTICATED, http_status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )


class ForbiddenError(AppError):
    def __init__(self, message: str = "permission denied", details: Any = None) -> None:
        super().__init__(message, code=ErrorCode.FORBIDDEN, http_status=403, details=details)


class NotFoundError(AppError):
    def __init__(self, message: str = "resource not found", details: Any = None) -> None:
        super().__init__(message, code=ErrorCode.NOT_FOUND, http_status=404, details=details)


class ConflictError(AppError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(message, code=ErrorCode.CONFLICT, http_status=409, details=details)


class RateLimitedError(AppError):
    def __init__(self, retry_after_seconds: float) -> None:
        super().__init__(
            "rate limit exceeded",
            code=ErrorCode.RATE_LIMITED,
            http_status=429,
            details={"retry_after_seconds": round(retry_after_seconds, 3)},
            retryable=True,
            headers={"Retry-After": str(int(retry_after_seconds) + 1)},
        )


class ToolUnconfiguredError(AppError):
    def __init__(self, tool_name: str, status: str, hint: str) -> None:
        super().__init__(
            f"tool '{tool_name}' is not operational (status: {status})",
            code=ErrorCode.TOOL_UNCONFIGURED,
            http_status=503,
            details={"tool": tool_name, "status": status, "hint": hint},
        )


class ToolExecutionError(AppError):
    def __init__(self, tool_name: str, reason: str) -> None:
        super().__init__(
            f"tool '{tool_name}' failed",
            code=ErrorCode.TOOL_EXECUTION_FAILED,
            http_status=500,
            details={"tool": tool_name, "reason": reason},
        )


class NoAgentAvailableError(AppError):
    def __init__(self, capability: str) -> None:
        super().__init__(
            f"no operational agent provides capability '{capability}'",
            code=ErrorCode.NO_AGENT_AVAILABLE,
            http_status=503,
            details={"capability": capability},
        )


class RiskRejectedError(AppError):
    """An order was refused by the server-side risk guardian (409)."""

    def __init__(
        self,
        limit: str,
        reason: str,
        observed: dict[str, object] | None = None,
    ) -> None:
        super().__init__(
            f"order rejected by risk limit '{limit}': {reason}",
            code=ErrorCode.RISK_LIMIT_REACHED,
            http_status=409,
            details={"limit": limit, "reason": reason, **(observed or {})},
        )


class InternalError(AppError):
    def __init__(self, message: str = "internal error") -> None:
        super().__init__(message, code=ErrorCode.INTERNAL, http_status=500)
