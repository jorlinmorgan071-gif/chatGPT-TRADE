"""Secure tool registry: registration, discovery, validation and invocation."""

from __future__ import annotations

import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

from pydantic import ValidationError

from ..common import utcnow
from ..db.models import ToolExecution
from ..errors import (
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    ToolExecutionError,
    ToolUnconfiguredError,
)
from ..events.ambient import bind_session
from ..events.contracts import EventName
from ..logging import get_logger
from ..observability.metrics import METRICS
from ..security import audit
from .types import Tool, ToolContext, ToolDescriptor, ToolStatus

log = get_logger("moneypulator.tools")


def _jsonable(value: Any) -> Any:
    """Recursively convert non-JSON-native values (datetime, Decimal, sets)
    so evidence recording can never crash on a tool's rich output - found
    by live testing (a datetime in file.list output broke the INSERT)."""
    from datetime import date, datetime
    from decimal import Decimal

    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (set, frozenset)):
        return sorted(str(v) for v in value)
    return value


class ToolRegistry:
    def __init__(
        self, default_timeout_seconds: float, *, session_factory=None
    ) -> None:
        self._tools: dict[str, Tool] = {}
        self._lock = threading.RLock()
        self._timeout_executor = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="tool-timeout"
        )
        self._default_timeout = default_timeout_seconds
        # Used to persist DENIED/FAILED audit records independently of the
        # (doomed) caller transaction. Optional for pure unit-test usage.
        self._session_factory = session_factory

    def _audit_denied(self, tool_name: str, ctx: ToolContext, *, reason: str,
                      details: dict[str, Any] | None = None, result: str = "denied") -> None:
        """Persist a denial/failure audit record independently of the caller's tx."""
        if self._session_factory is None:
            return
        audit.record_independent(
            self._session_factory,
            action="tool.invoke",
            resource=f"tool:{tool_name}",
            result=result,
            actor_user_id=ctx.user_id,
            reason=reason,
            details=details,
            correlation_id=ctx.trace_id,
        )

    # ------------------------------------------------------------------ #
    # Registration & discovery
    # ------------------------------------------------------------------ #

    def register(self, tool: Tool) -> None:
        if not tool.name or "." not in tool.name:
            raise ValueError(f"tool name must be namespaced ('domain.action'): {tool.name!r}")
        with self._lock:
            self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        tool = self._tools.get(name)
        if tool is None:
            raise NotFoundError(f"tool not found: {name}")
        return tool

    def list_descriptors(self) -> list[ToolDescriptor]:
        with self._lock:
            tools = sorted(self._tools.values(), key=lambda t: t.name)
        return [
            ToolDescriptor(
                name=tool.name,
                description=tool.description,
                status=tool.status(),
                required_permissions=sorted(tool.required_permissions),
                input_schema=tool.input_model.model_json_schema(),
            )
            for tool in tools
        ]

    def any_operational(self) -> bool:
        with self._lock:
            return any(tool.status() is ToolStatus.OPERATIONAL for tool in self._tools.values())

    # ------------------------------------------------------------------ #
    # Invocation
    # ------------------------------------------------------------------ #

    def invoke(self, name: str, payload: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        """Validate -> authorise -> execute -> record. Returns the tool output.

        The caller's session is bound as ambient so event persistence joins
        the caller's transaction (see events/ambient.py).
        """
        with bind_session(ctx.db):
            return self._invoke_bound(name, payload, ctx)

    def _invoke_bound(self, name: str, payload: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        tool = self.get(name)

        # 1. Honest availability check
        status = tool.status()
        if status is not ToolStatus.OPERATIONAL:
            hint = (
                getattr(tool, "status_hint", "")
                or (
                    "configure MONEYPULATOR_MARKET_DATA_PROVIDER"
                    if tool.external
                    else "the tool reported itself unavailable; check server logs"
                )
            )
            # Independent audit FIRST (before the caller's session takes the
            # SQLite write lock via _record, which would deadlock it).
            self._audit_denied(tool.name, ctx, reason=f"tool status: {status}")
            self._record(ctx, tool.name, payload, status.value, error={
                "code": "tool_unconfigured", "message": f"tool status: {status}"
            })
            raise ToolUnconfiguredError(tool.name, status, hint)

        # 2. Permission check
        if not ctx.permissions.issuperset(tool.required_permissions):
            missing = sorted(tool.required_permissions - ctx.permissions)
            self._audit_denied(
                tool.name, ctx, reason="missing permissions", details={"missing": missing}
            )
            raise ForbiddenError(
                f"missing permissions for tool '{tool.name}'",
                details={"missing": missing},
            )

        # 3. Input validation
        try:
            model = tool.input_model.model_validate(payload)
        except ValidationError as exc:
            errors = [
                {"loc": [str(p) for p in e["loc"]], "message": e["msg"], "type": e["type"]}
                for e in exc.errors()
            ]
            self._audit_denied(
                tool.name, ctx, reason="invalid input",
                details={"errors": errors}, result="failure",
            )
            raise InvalidInputError(
                f"invalid input for tool '{tool.name}'", details=errors
            ) from exc

        # 4. Execute with events, timing, timeout and error recording
        ctx.bus.publish_new(
            EventName.TOOL_EXECUTION_STARTED,
            producer="tool-registry",
            correlation_id=ctx.trace_id,
            causation_id=ctx.mission_id,
            actor_user_id=ctx.user_id,
            payload={"tool": tool.name},
        )
        started = utcnow()
        try:
            output = self._execute(tool, model, ctx)
        except FutureTimeoutError:
            self._audit_denied(tool.name, ctx, reason="execution timed out",
                               result="failure")
            self._fail(ctx, tool.name, payload, "timed_out",
                       f"exceeded {self._timeout_for(tool):g}s timeout")
            ctx.bus.publish_new(
                EventName.TOOL_EXECUTION_FAILED,
                producer="tool-registry",
                correlation_id=ctx.trace_id,
                causation_id=ctx.mission_id,
                actor_user_id=ctx.user_id,
                payload={"tool": tool.name, "reason": "timeout"},
            )
            raise ToolExecutionError(tool.name, "execution timed out") from None
        except Exception as exc:
            reason = str(exc) or exc.__class__.__name__
            self._audit_denied(tool.name, ctx, reason=reason, result="failure")
            self._fail(ctx, tool.name, payload, "failed", reason)
            ctx.bus.publish_new(
                EventName.TOOL_EXECUTION_FAILED,
                producer="tool-registry",
                correlation_id=ctx.trace_id,
                causation_id=ctx.mission_id,
                actor_user_id=ctx.user_id,
                payload={"tool": tool.name, "reason": reason},
            )
            raise
        duration_ms = int((utcnow() - started).total_seconds() * 1000)
        self._record(
            ctx, tool.name, payload, "succeeded", output=output, duration_ms=duration_ms
        )
        ctx.bus.publish_new(
            EventName.TOOL_EXECUTION_COMPLETED,
            producer="tool-registry",
            correlation_id=ctx.trace_id,
            causation_id=ctx.mission_id,
            actor_user_id=ctx.user_id,
            payload={"tool": tool.name, "duration_ms": duration_ms},
        )
        audit.record(
            ctx.db, action="tool.invoke", resource=f"tool:{tool.name}", result="allowed",
            actor_user_id=ctx.user_id, correlation_id=ctx.trace_id,
        )
        return output

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    def _timeout_for(self, tool: Tool) -> float:
        return tool.timeout_seconds if tool.timeout_seconds is not None else self._default_timeout

    def _execute(self, tool: Tool, model: Any, ctx: ToolContext) -> dict[str, Any]:
        timeout = self._timeout_for(tool)
        # Fast local tools run inline to avoid thread hopping; tools that
        # opt into timeouts (external calls) run under a wall clock.
        if tool.timeout_seconds is None:
            return tool.invoke(model, ctx)
        # Propagate the caller's context (including the ambient DB session
        # binding, see events/ambient.py) into the worker thread: otherwise
        # event persistence would open a SECOND connection and deadlock
        # against the caller's open SQLite transaction.
        caller_context = contextvars.copy_context()
        future = self._timeout_executor.submit(caller_context.run, tool.invoke, model, ctx)
        return future.result(timeout=timeout)

    def _record(
        self,
        ctx: ToolContext,
        tool_name: str,
        payload: dict[str, Any],
        status: str,
        *,
        output: dict[str, Any] | None = None,
        error: dict[str, Any] | None = None,
        duration_ms: int | None = None,
    ) -> None:
        from ..common import new_id

        METRICS.note_tool_execution(tool=tool_name, status=status)

        ctx.db.add(
            ToolExecution(
                id=new_id("tex"),
                trace_id=ctx.trace_id,
                mission_id=ctx.mission_id,
                tool_name=tool_name,
                principal_user_id=ctx.user_id,
                input=_jsonable(payload),
                status=status,
                output=_jsonable(output),
                error=_jsonable(error),
                duration_ms=duration_ms,
                created_at=utcnow(),
            )
        )
        ctx.db.flush()

    def _fail(
        self, ctx: ToolContext, tool_name: str, payload: dict[str, Any],
        status: str, reason: str,
    ) -> None:
        log.warning("tool execution failed",
                    extra={"tool": tool_name, "status": status, "reason": reason})
        self._record(ctx, tool_name, payload, status, error={"reason": reason})
