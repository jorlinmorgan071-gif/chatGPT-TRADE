"""Honest health reporting.

The system must distinguish: operational, degraded, unavailable, unconfigured,
authentication-failure and provider-failure states. A running process never
implies health - every component is probed and reported truthfully.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from ..common import utcnow

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine

    from ..agents.registry import AgentRegistry
    from ..config import Settings
    from ..tools.registry import ToolRegistry


class ComponentStatus(StrEnum):
    OPERATIONAL = "operational"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNCONFIGURED = "unconfigured"
    AUTH_FAILURE = "auth_failure"
    PROVIDER_FAILURE = "provider_failure"
    DISABLED = "disabled"


@dataclass
class ComponentReport:
    name: str
    status: ComponentStatus
    detail: str
    critical: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": str(self.status), "detail": self.detail}


class HealthService:
    def __init__(
        self,
        *,
        engine: Engine,
        settings: Settings,
        tools: ToolRegistry,
        agents: AgentRegistry,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._tools = tools
        self._agents = agents

    def components(self) -> list[ComponentReport]:
        reports: list[ComponentReport] = []

        # Database - the only critical component for readiness.
        try:
            from ..db.session import ping

            if ping(self._engine):
                reports.append(
                    ComponentReport("database", ComponentStatus.OPERATIONAL,
                                    "connection verified", critical=True)
                )
            else:
                reports.append(
                    ComponentReport("database", ComponentStatus.UNAVAILABLE,
                                    "connection probe failed", critical=True)
                )
        except Exception as exc:  # noqa: BLE001 - health must never raise
            reports.append(
                ComponentReport("database", ComponentStatus.UNAVAILABLE,
                                f"connection error: {exc}", critical=True)
            )

        # Auth - ephemeral secret keys are a degraded (dev-only) state.
        if self._settings.secret_key_ephemeral:
            reports.append(
                ComponentReport(
                    "auth", ComponentStatus.DEGRADED,
                    "ephemeral secret key (generated at startup); configure "
                    "MONEYPULATOR_SECRET_KEY for persistent sessions",
                )
            )
        else:
            reports.append(
                ComponentReport("auth", ComponentStatus.OPERATIONAL,
                                "secret key configured")
            )

        # Market data - unconfigured is the honest default state.
        if not self._settings.market_data_provider:
            reports.append(
                ComponentReport(
                    "market_data", ComponentStatus.UNCONFIGURED,
                    "no provider configured; market tools refuse to serve",
                )
            )
        elif not self._settings.market_data_api_key:
            reports.append(
                ComponentReport(
                    "market_data", ComponentStatus.UNCONFIGURED,
                    "provider selected but API key missing: "
                    f"{self._settings.market_data_provider}",
                )
            )
        else:
            reports.append(
                ComponentReport(
                    "market_data", ComponentStatus.PROVIDER_FAILURE,
                    "provider configured but no driver implemented yet (planned: Eurelia)",
                )
            )

        # Real trading boundary.
        if self._settings.real_trading_enabled:
            reports.append(
                ComponentReport("real_trading", ComponentStatus.OPERATIONAL,
                                "real-money trading is ENABLED - treat with extreme care")
            )
        else:
            reports.append(
                ComponentReport("real_trading", ComponentStatus.DISABLED,
                                "real-money trading disabled (safe default)")
            )

        # Tools & agents.
        if self._tools.any_operational():
            reports.append(
                ComponentReport("tools", ComponentStatus.OPERATIONAL,
                                "at least one tool operational")
            )
        else:
            reports.append(
                ComponentReport("tools", ComponentStatus.DEGRADED,
                                "no operational tool registered")
            )

        builtin_operational = any(
            a.is_builtin and a.status() for a in self._agents.list_agents()
        )
        if builtin_operational:
            reports.append(
                ComponentReport("agents", ComponentStatus.OPERATIONAL,
                                "builtin agents registered and operational")
            )
        else:
            reports.append(
                ComponentReport("agents", ComponentStatus.DEGRADED,
                                "no operational builtin agent")
            )

        return reports

    def readiness(self) -> tuple[int, dict[str, Any]]:
        """(http_status, payload) for GET /health/ready."""
        reports = self.components()
        critical_failures = [
            r for r in reports if r.critical and r.status is not ComponentStatus.OPERATIONAL
        ]
        degraded = [
            r for r in reports
            if not r.critical and r.status is not ComponentStatus.OPERATIONAL
            and r.status is not ComponentStatus.DISABLED
            and r.status is not ComponentStatus.UNCONFIGURED
        ]
        if critical_failures:
            aggregate = "not_ready"
            http_status = 503
        elif degraded:
            aggregate = "degraded"
            http_status = 200
        else:
            aggregate = "ready"
            http_status = 200
        payload = {
            "status": aggregate,
            "checked_at": utcnow().isoformat(timespec="milliseconds"),
            "components": [r.as_dict() for r in reports],
        }
        return http_status, payload
