"""Demo mission and alert tools.

Missions persist configuration/state/journal and advance ONLY when
explicitly driven — no background scheduler exists and nothing here
promises overnight autonomy. Alerts evaluate only against persisted
observations with cooldowns and user scoping; triggers notify the owner.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ...config import Settings
from ...errors import InvalidInputError, NotFoundError
from ...events.contracts import EventName
from ...market_data.service import MarketDataService
from ...security.permissions import Permission
from ...trading import alerts as alerts_service
from ...trading import missions as missions_service
from ...trading import orders as orders_service
from ...trading import runner as runner_service
from ...trading.accounts import get_account
from ...trading.broker import resolve_broker
from ...trading.missions import MissionError
from ...trading.paper import PaperBroker
from ..types import Tool, ToolContext, ToolStatus

_DEMO_PERMISSIONS = frozenset({Permission.DEMO_TRADE})
_MARKET_PERMISSIONS = frozenset({Permission.MARKET_READ})


# --------------------------------------------------------------------------- #
# Inputs
# --------------------------------------------------------------------------- #


class DemoMissionCreateInput(BaseModel):
    demo_account_id: str = Field(min_length=8, max_length=44)
    name: str = Field(min_length=1, max_length=128)
    strategy_name: str = Field(min_length=1, max_length=128)
    strategy_version: str = Field(default="", max_length=32)
    config: dict[str, Any] = Field(default_factory=dict, max_length=64)


class DemoMissionGetInput(BaseModel):
    mission_id: str = Field(min_length=8, max_length=44)
    include_events: bool = True


class DemoMissionListInput(BaseModel):
    limit: int = Field(default=100, ge=1, le=500)


class DemoMissionTransitionInput(BaseModel):
    mission_id: str = Field(min_length=8, max_length=44)
    reason: str = Field(default="", max_length=255)


class DemoMissionTickInput(BaseModel):
    mission_id: str = Field(min_length=8, max_length=44)


class DemoMissionStartInput(BaseModel):
    mission_id: str = Field(min_length=8, max_length=44)
    reason: str = Field(default="started by user", max_length=255)


class DemoMissionPerformanceInput(BaseModel):
    mission_id: str = Field(min_length=8, max_length=44)


class AlertRuleSetInput(BaseModel):
    instrument: str = Field(min_length=1, max_length=32)
    kind: str = Field(pattern=r"^(price_above|price_below|percent_change)$")
    threshold: float = Field(gt=0, le=1_000_000_000)
    window_minutes: int = Field(default=60, ge=1, le=100_000)
    cooldown_seconds: int = Field(default=300, ge=0, le=86_400)


class AlertRulesListInput(BaseModel):
    pass


class AlertsEvaluateInput(BaseModel):
    pass


# --------------------------------------------------------------------------- #
# Mission tools
# --------------------------------------------------------------------------- #


class _MissionMixin:
    """Shared plumbing for mission tools (each tool derives Tool[ItsInput])."""

    _settings: Settings

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def _own_mission(self, ctx: ToolContext, mission_id: str):
        mission = missions_service.get_mission(ctx.db, ctx.user_id or "", mission_id)
        if mission is None:
            raise NotFoundError(f"mission {mission_id} not found")
        return mission

    def _broker_detail(self) -> str:
        return resolve_broker(self._settings).detail

    def _mission_view(self, mission, ctx: ToolContext) -> dict[str, Any]:
        view = missions_service.mission_view(mission, broker_detail=self._broker_detail())
        view["runner"] = runner_service.runner_status(ctx.db, mission)
        return view


class DemoMissionCreateTool(_MissionMixin, Tool[DemoMissionCreateInput]):
    name = "demo.mission.create"
    description = (
        "Create a persistent demo mission (starts paused) bound to a real "
        "catalog strategy kind and a validated config (instrument, timeframe, "
        "risk_pct, InstrumentSpec). Ticks drive it via demo.mission.tick or "
        "the mission worker; execution routes to the internal PAPER venue."
    )
    input_model = DemoMissionCreateInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionCreateInput, ctx: ToolContext) -> dict[str, Any]:
        account = get_account(ctx.db, ctx.user_id or "", payload.demo_account_id)
        if account is None:
            raise NotFoundError(f"demo account {payload.demo_account_id} not found")
        mission = missions_service.create_mission(
            ctx.db,
            user_id=ctx.user_id or "",
            demo_account_id=account.id,
            name=payload.name,
            strategy_name=payload.strategy_name,
            strategy_version=payload.strategy_version,
            config=payload.config,
        )
        return self._mission_view(mission, ctx)


class DemoMissionGetTool(_MissionMixin, Tool[DemoMissionGetInput]):
    name = "demo.mission.get"
    description = "One mission with its journal (state changes, checkpoints, decisions)."
    input_model = DemoMissionGetInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionGetInput, ctx: ToolContext) -> dict[str, Any]:
        mission = self._own_mission(ctx, payload.mission_id)
        view = self._mission_view(mission, ctx)
        if payload.include_events:
            events = missions_service.mission_events(ctx.db, mission.id, limit=100)
            view["events"] = [
                {
                    "kind": event.kind,
                    "payload": event.payload,
                    "occurred_at": event.occurred_at.isoformat(),
                }
                for event in reversed(events)
            ]
        return view


class DemoMissionListTool(_MissionMixin, Tool[DemoMissionListInput]):
    name = "demo.mission.list"
    description = "List the caller's demo missions."
    input_model = DemoMissionListInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionListInput, ctx: ToolContext) -> dict[str, Any]:
        rows = missions_service.list_missions(ctx.db, ctx.user_id or "", limit=payload.limit)
        return {
            "missions": [
                missions_service.mission_view(row, broker_detail=self._broker_detail())
                for row in rows
            ],
            "count": len(rows),
        }


class DemoMissionPauseTool(_MissionMixin, Tool[DemoMissionTransitionInput]):
    name = "demo.mission.pause"
    description = "Pause a running mission (state machine validated)."
    input_model = DemoMissionTransitionInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionTransitionInput, ctx: ToolContext) -> dict[str, Any]:
        mission = self._own_mission(ctx, payload.mission_id)
        cancelled = runner_service.cancel_scheduled_ticks(ctx.db, mission)
        try:
            missions_service.transition(ctx.db, mission, "paused", reason=payload.reason)
        except MissionError as exc:
            raise InvalidInputError(str(exc)) from None
        view = self._mission_view(mission, ctx)
        view["runner"]["cancelled_jobs"] = cancelled
        return view


class DemoMissionResumeTool(_MissionMixin, Tool[DemoMissionTransitionInput]):
    name = "demo.mission.resume"
    description = (
        "Resume a paused mission. Resumes reconcile broker state first when a "
        "broker adapter is operational; the mission still only advances on ticks."
    )
    input_model = DemoMissionTransitionInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionTransitionInput, ctx: ToolContext) -> dict[str, Any]:
        mission = self._own_mission(ctx, payload.mission_id)
        resolution = resolve_broker(self._settings)
        driver = resolution.driver
        if (
            driver is not None
            and missions_service.reconciliation_needed(mission, broker_operational=True)
        ):
            orders = orders_service.list_orders(
                ctx.db, ctx.user_id or "", account_id=mission.demo_account_id, limit=100
            )
            reconciled = []
            for order in orders:
                if order.broker_order_id and order.status in (
                    "submitted", "accepted", "partially_filled",
                ):
                    if isinstance(driver, PaperBroker):
                        broker_status = driver.order_status(
                            ctx.db, order.broker_order_id, resolution.credentials
                        )
                        orders_service.apply_broker_status(ctx.db, order, broker_status)
                        driver.apply_fills_to_positions(ctx.db, order)
                    else:
                        broker_status = driver.order_status(
                            order.broker_order_id, resolution.credentials
                        )
                        orders_service.apply_broker_status(ctx.db, order, broker_status)
                    reconciled.append({"order_id": order.id, "state": order.status})
            missions_service.append_checkpoint(
                ctx.db, mission,
                "resumed after downtime: broker state reconciled first",
                {"reconciled_orders": reconciled},
            )
        try:
            missions_service.transition(ctx.db, mission, "running", reason=payload.reason)
        except MissionError as exc:
            raise InvalidInputError(str(exc)) from None
        return self._mission_view(mission, ctx)


class DemoMissionCancelTool(_MissionMixin, Tool[DemoMissionTransitionInput]):
    name = "demo.mission.cancel"
    description = "Cancel a mission (terminal state; journal preserves history)."
    input_model = DemoMissionTransitionInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionTransitionInput, ctx: ToolContext) -> dict[str, Any]:
        mission = self._own_mission(ctx, payload.mission_id)
        cancelled = runner_service.cancel_scheduled_ticks(ctx.db, mission)
        reason = payload.reason or "cancelled by user"
        try:
            missions_service.transition(ctx.db, mission, "completed", reason=reason)
        except MissionError as exc:
            raise InvalidInputError(str(exc)) from None
        view = self._mission_view(mission, ctx)
        view["runner"]["cancelled_jobs"] = cancelled
        return view


class DemoMissionStartTool(_MissionMixin, Tool[DemoMissionStartInput]):
    name = "demo.mission.start"
    description = (
        "Start a paused mission on Lin's durable worker queue: transition to "
        "running and schedule the first tick job (idempotent - one queued job "
        "per running mission). Ticks then execute via the mission worker "
        "process; prerequisites are reported by demo.mission.get."
    )
    input_model = DemoMissionStartInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(self, payload: DemoMissionStartInput, ctx: ToolContext) -> dict[str, Any]:
        mission = self._own_mission(ctx, payload.mission_id)
        result = runner_service.start_mission(ctx.db, mission, reason=payload.reason)
        result["runner"] = runner_service.runner_status(ctx.db, mission)
        return result


class DemoMissionPerformanceTool(_MissionMixin, Tool[DemoMissionPerformanceInput]):
    name = "demo.mission.performance"
    description = (
        "SIMULATED performance summary of a mission: realised/unrealised "
        "P&L, equity curve, drawdown, costs, WAIT count, pause/rejection "
        "reasons. All metrics computed by Zhimski's deterministic stats and "
        "persisted to performance_metrics (source eurelia:paper). Paper "
        "performance never predicts live returns."
    )
    input_model = DemoMissionPerformanceInput
    required_permissions = _DEMO_PERMISSIONS
    external = False
    timeout_seconds = None

    def invoke(
        self, payload: DemoMissionPerformanceInput, ctx: ToolContext
    ) -> dict[str, Any]:
        from ...trading import performance as performance_service

        mission = self._own_mission(ctx, payload.mission_id)
        return performance_service.mission_performance(ctx.db, mission)


class DemoMissionTickTool(_MissionMixin, Tool[DemoMissionTickInput]):
    name = "demo.mission.tick"
    description = (
        "Advance a mission by one honest, idempotent step: fresh provider "
        "candles -> Zhimski strategy evaluation -> sizing -> server-side "
        "RiskGuardian -> (only if permitted) SIMULATED paper order -> "
        "journal. WAIT creates no order; failures pause the mission with the "
        "precise error. No execution happens between ticks."
    )
    input_model = DemoMissionTickInput
    required_permissions = _DEMO_PERMISSIONS
    external = True  # fetches fresh provider candles per tick
    timeout_seconds = 15.0

    def __init__(self, settings: Settings, market: MarketDataService) -> None:
        super().__init__(settings)
        self._market = market

    def invoke(self, payload: DemoMissionTickInput, ctx: ToolContext) -> dict[str, Any]:
        mission = self._own_mission(ctx, payload.mission_id)
        result = missions_service.advance_mission(
            ctx.db, mission,
            settings=ctx.settings,
            market=self._market,
            bus=ctx.bus,
            trace_id=ctx.trace_id,
            user_id=ctx.user_id or "",
        )
        result["market_data_status"] = str(self._market.tool_status())
        return result


# --------------------------------------------------------------------------- #
# Alert tools
# --------------------------------------------------------------------------- #


class AlertRuleSetTool(Tool[AlertRuleSetInput]):
    name = "alerts.rule.set"
    description = (
        "Create a market alert rule (price_above / price_below / "
        "percent_change) evaluated against persisted observations."
    )
    input_model = AlertRuleSetInput
    required_permissions = _MARKET_PERMISSIONS
    external = False
    timeout_seconds = None

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: AlertRuleSetInput, ctx: ToolContext) -> dict[str, Any]:
        try:
            row = alerts_service.create_rule(
                ctx.db,
                user_id=ctx.user_id or "",
                instrument=payload.instrument,
                kind=payload.kind,
                threshold=payload.threshold,
                window_minutes=payload.window_minutes,
                cooldown_seconds=payload.cooldown_seconds,
            )
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from None
        return alerts_service.rule_view(row)


class AlertRulesListTool(Tool[AlertRulesListInput]):
    name = "alerts.rules.list"
    description = "List the caller's alert rules."
    input_model = AlertRulesListInput
    required_permissions = _MARKET_PERMISSIONS
    external = False
    timeout_seconds = None

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: AlertRulesListInput, ctx: ToolContext) -> dict[str, Any]:
        rows = alerts_service.list_rules(ctx.db, ctx.user_id or "")
        return {"rules": [alerts_service.rule_view(row) for row in rows], "count": len(rows)}


class AlertsEvaluateTool(Tool[AlertsEvaluateInput]):
    name = "alerts.evaluate"
    description = (
        "Evaluate all of the caller's active alert rules against persisted "
        "observations; triggering rules notify the caller (deduplicated by "
        "cooldowns)."
    )
    input_model = AlertsEvaluateInput
    required_permissions = _MARKET_PERMISSIONS
    external = False
    timeout_seconds = None

    def status(self) -> ToolStatus:
        return ToolStatus.OPERATIONAL

    def invoke(self, payload: AlertsEvaluateInput, ctx: ToolContext) -> dict[str, Any]:
        rules = [
            rule
            for rule in alerts_service.list_rules(ctx.db, ctx.user_id or "")
            if rule.status == "active"
        ]
        results = []
        for rule in rules:
            result = alerts_service.evaluate_rule(ctx.db, rule)
            rule.last_value = result.get("value")
            if result["triggered"]:
                from ...common import utcnow as _utcnow

                rule.last_triggered_at = _utcnow()
                ctx.bus.publish_new(
                    EventName.ALERT_TRIGGERED,
                    producer="alerts",
                    correlation_id=ctx.trace_id,
                    actor_user_id=ctx.user_id,
                    payload={
                        "rule_id": rule.id,
                        "instrument": rule.instrument,
                        "kind": rule.kind,
                        "threshold": float(rule.threshold),
                        "value": result.get("value"),
                        "detail": result.get("note", ""),
                    },
                )
            results.append(result)
        return {
            "evaluated": len(rules),
            "triggered": sum(1 for r in results if r["triggered"]),
            "results": results,
        }
