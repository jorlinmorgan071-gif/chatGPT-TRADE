"""Time tool - timezone-aware current time."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from ...errors import InvalidInputError
from ...security.permissions import Permission
from ..types import Tool, ToolContext, ToolStatus


class ClockInput(BaseModel):
    timezone: str = Field(default="UTC", max_length=64)


class ClockTool(Tool[ClockInput]):
    name = "time.now"
    description = "Return the current UTC time and its rendering in a requested timezone."
    input_model = ClockInput
    required_permissions = frozenset({Permission.TOOLS_INVOKE})

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: ClockInput, ctx: ToolContext) -> dict[str, Any]:
        now_utc = datetime.now(UTC)
        try:
            tz = ZoneInfo(payload.timezone)
        except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
            raise InvalidInputError(
                f"unknown timezone: {payload.timezone}",
                details={"timezone": payload.timezone},
            ) from exc
        local = now_utc.astimezone(tz)
        return {
            "utc_iso": now_utc.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "timezone": payload.timezone,
            "local_iso": local.isoformat(timespec="milliseconds"),
            "epoch_seconds": now_utc.timestamp(),
        }
