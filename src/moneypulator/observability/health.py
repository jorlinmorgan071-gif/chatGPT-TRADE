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
from ..errors import NotFoundError
from ..tools.types import ToolStatus

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.orm import Session, sessionmaker

    from ..agents.registry import AgentRegistry
    from ..ai.router import AIRouter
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
        session_factory: sessionmaker[Session],
        ai_router: AIRouter | None = None,
    ) -> None:
        self._engine = engine
        self._settings = settings
        self._tools = tools
        self._agents = agents
        self._session_factory = session_factory
        self._ai_router = ai_router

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

        # Mission queue (async jobs). Honest about what the API process can
        # see: the queue TABLE, not the worker processes. Worker liveness is
        # OBSERVABLE, never claimed: active leases (running jobs with an
        # unexpired lease) and the last completed job timestamp are facts;
        # their absence is reported as "no worker activity observed" - the
        # platform never labels a worker deployed or operational.
        try:
            from sqlalchemy import select

            from ..common import utcnow
            from ..db.models import MissionJob
            from ..worker.queue import queue_depth

            depth = queue_depth(self._session_factory)
            pending = depth.get("queued", 0) + depth.get("running", 0)
            with self._session_factory() as session:
                active_leases = len(list(session.scalars(
                    select(MissionJob.id).where(
                        MissionJob.status == "running",
                        MissionJob.lease_expires_at.isnot(None),
                        MissionJob.lease_expires_at > utcnow(),
                    )
                )))
                last_finished = session.scalar(
                    select(MissionJob.finished_at)
                    .where(MissionJob.finished_at.isnot(None))
                    .order_by(MissionJob.finished_at.desc())
                    .limit(1)
                )
            activity = (
                f"worker activity observed: {active_leases} active lease(s)"
                + (f", last completed job at {last_finished.isoformat()}"
                   if last_finished is not None else "")
                if active_leases or last_finished is not None
                else "no worker activity observed (a worker EXECUTABLE "
                     "exists; nothing on this machine is claimed as a "
                     "DEPLOYED worker)"
            )
            reports.append(
                ComponentReport(
                    "mission_queue", ComponentStatus.OPERATIONAL,
                    f"queue table reachable; pending jobs: {pending} "
                    "(depth by state: "
                    + ", ".join(f"{k}={v}" for k, v in sorted(depth.items()))
                    + f"); {activity}",
                )
            )
        except Exception as exc:  # noqa: BLE001 - health must never raise
            reports.append(
                ComponentReport(
                    "mission_queue", ComponentStatus.UNAVAILABLE,
                    f"queue query failed: {exc}",
                )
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

        # Market data - derived from the live tool status (the source of
        # truth). Unconfigured is the honest default state.
        if not self._settings.market_data_provider:
            reports.append(
                ComponentReport(
                    "market_data", ComponentStatus.UNCONFIGURED,
                    "no provider configured; market tools refuse to serve",
                )
            )
        else:
            market_status = self._market_tool_status()
            if market_status is ToolStatus.OPERATIONAL:
                reports.append(
                    ComponentReport(
                        "market_data", ComponentStatus.OPERATIONAL,
                        f"provider {self._settings.market_data_provider} active "
                        "(REST polling; not a stream)",
                    )
                )
            elif market_status is ToolStatus.UNAVAILABLE:
                reports.append(
                    ComponentReport(
                        "market_data", ComponentStatus.PROVIDER_FAILURE,
                        f"provider {self._settings.market_data_provider} configured "
                        "but no driver is implemented",
                    )
                )
            elif market_status is ToolStatus.DEGRADED:
                reports.append(
                    ComponentReport(
                        "market_data", ComponentStatus.PROVIDER_FAILURE,
                        "provider failing (circuit breaker open)",
                    )
                )
            else:
                reports.append(
                    ComponentReport(
                        "market_data", ComponentStatus.UNCONFIGURED,
                        f"provider {self._settings.market_data_provider} requires "
                        "an API key (MONEYPULATOR_MARKET_DATA_API_KEY)",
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

        # AI providers (Mission 04): honest per-provider state; a dead
        # provider degrades AI features but NEVER takes the API down.
        if self._ai_router is not None:
            try:
                summary = self._ai_router.health_summary()
                free = summary["free_models"]
                operational = [
                    kind for kind, state in summary["providers"].items()
                    if state == "operational"
                ]
                if free == 0:
                    reports.append(
                        ComponentReport(
                            "ai_providers", ComponentStatus.UNCONFIGURED,
                            "no free-tier model in the roster; AI turns "
                            "will honestly refuse",
                        )
                    )
                elif operational:
                    reports.append(
                        ComponentReport(
                            "ai_providers", ComponentStatus.OPERATIONAL,
                            f"{free} free model(s); operational providers: "
                            + ", ".join(sorted(operational)),
                        )
                    )
                else:
                    reports.append(
                        ComponentReport(
                            "ai_providers", ComponentStatus.DEGRADED,
                            "free models exist but no provider is currently "
                            "operational; AI turns will honestly refuse",
                        )
                    )
            except Exception as exc:  # noqa: BLE001 - health must not raise
                reports.append(
                    ComponentReport(
                        "ai_providers", ComponentStatus.UNAVAILABLE,
                        f"router probe failed: {exc}",
                    )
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

    def _market_tool_status(self) -> ToolStatus:
        """Live status of the market-data seam (source of truth for health)."""
        try:
            market_tool = self._tools.get("market.quote")
        except NotFoundError:  # pragma: no cover - tool always registered
            return ToolStatus.UNAVAILABLE
        try:
            return market_tool.status()
        except Exception:  # noqa: BLE001 - health must never raise
            return ToolStatus.UNAVAILABLE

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
