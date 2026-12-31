"""ZhimskiStrategyEngine: the production StrategyEngine implementation for
Eurelia's demo-mission seam (Zhimski, Mission 03).

Contract conformance (``src/moneypulator/trading/missions.py``)::

    name: str
    def evaluate(self, mission: dict, observations: list[dict]) -> StrategyEvaluation

``mission`` is the mission's config dict (``tick_mission`` passes
``mission.config``); ``observations`` is whatever the platform hands over
(today: the single latest persisted observation). The adapter therefore
loads its own candle window from the platform's persisted normalized
observations (Eurelia's market-data store) through a read-only session -
Zhimski never queries providers directly and never fabricates data.

Decision mapping:
- strategy BUY/SELL signals become ``buy``/``sell`` ONLY when an executable
  quantity can be computed (instrument contract metadata + demo account
  equity in the mission config); otherwise the decision is ``hold`` with
  the signal preserved verbatim in the rationale - no decorative buy/sell;
- WAIT becomes ``hold``;
- invalid mission configuration (permanent) becomes ``pause_mission``;
  insufficient/stale/malformed data (transient) becomes ``hold``.

Strategy selection is deterministic and explained: candidates come from
the configured allowlist (default: the whole catalog) in catalog order;
regime fit is checked per candidate; the first actionable decision wins;
nothing consults historical performance. The full selection trace lands
in ``inputs_digest`` alongside the evidence classes, provenance and
freshness - no arbitrary confidence percentages anywhere.
"""

from __future__ import annotations

from collections.abc import Callable, MutableMapping
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ...common import utcnow
from ...db.models import DemoAccount
from ...errors import InvalidInputError
from ...market_data.contracts import Timeframe
from ...market_data.persistence import list_observations
from ...trading.missions import (
    StrategyDecision,
    StrategyEngine,
    StrategyEvaluation,
)
from ...trading.risk.sizing import position_size
from ..instruments import InstrumentSpec
from ..ta.ohlcv import Candle, CandleSeries, validate_candles
from .catalog import CATALOG, StrategyDefinition
from .engine import evaluate_strategy
from .models import Decision

ENGINE_NAME = "zhimski"
ENGINE_VERSION = "1.1.0"

#: Minimum closed candles any baseline strategy needs (catalog requirement).
_MIN_CANDLES = 65


class EngineConfig(BaseModel):
    """Validated mission config accepted by the engine.

    Unknown keys are tolerated (collected into a digest warning) because
    ``demo.mission.create`` accepts arbitrary config; every KNOWN key is
    strictly validated.
    """

    model_config = ConfigDict(extra="allow")

    instrument: str = Field(min_length=1, max_length=32)
    timeframe: Timeframe
    allowlist: list[str] | None = None
    strategy_params: dict[str, dict[str, float | int]] = Field(default_factory=dict)
    max_candles: int = Field(default=150, ge=_MIN_CANDLES, le=600)
    max_observation_age_seconds: int | None = Field(default=None, ge=1)
    risk_pct: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)
    demo_account_id: str | None = Field(default=None, max_length=44)
    instrument_spec: dict[str, Any] | None = None

    @field_validator("allowlist")
    @classmethod
    def _validate_allowlist(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        unknown = [kind for kind in value if kind not in CATALOG]
        if unknown:
            raise ValueError(f"unknown strategy kinds in allowlist: {unknown}")
        return value


def _hold(rationale: str, digest: dict[str, Any]) -> StrategyEvaluation:
    return StrategyEvaluation(
        engine=ENGINE_NAME,
        decision=StrategyDecision(
            action="hold", quantity=0.0, rationale=rationale[:2000],
            inputs_digest=digest,
        ),
    )


def _pause(rationale: str, digest: dict[str, Any]) -> StrategyEvaluation:
    return StrategyEvaluation(
        engine=ENGINE_NAME,
        decision=StrategyDecision(
            action="pause_mission", quantity=0.0, rationale=rationale[:2000],
            inputs_digest=digest,
        ),
    )


class ZhimskiStrategyEngine:
    """Production StrategyEngine for demo missions (thin mapping adapter)."""

    name = ENGINE_NAME

    def __init__(self, session_factory: Callable[[], Any]) -> None:
        self._session_factory = session_factory
        self.version = ENGINE_VERSION

    # -- data access ----------------------------------------------------- #

    def _load_window(
        self, config: EngineConfig,
    ) -> tuple[list[Candle] | None, dict[str, Any]]:
        """Load the newest closed candle window from persisted observations.

        Returns ``(None, provenance)`` when the observation store cannot be
        read (e.g. no schema in a throwable in-memory database) - surfaced as
        an honest hold, never as fabricated data.
        """
        try:
            with self._session_factory() as session:
                rows = list_observations(
                    session, instrument=config.instrument,
                    timeframe=config.timeframe.value, kind="candle",
                    limit=config.max_candles,
                )
        except Exception as exc:  # noqa: BLE001 - honest degradation
            return None, {
                "source": "platform persisted market observations (Eurelia seam)",
                "error": f"observation store unreadable: {exc}",
            }
        payloads = [(row.observed_at, dict(row.payload or {})) for row in rows]
        candles: list[Candle] = []
        for observed_at, payload in payloads:
            if payload.get("kind") != "candle" or not payload.get("complete", True):
                continue
            candles.append(Candle(
                opened_at=observed_at,
                open=float(payload["open"]),
                high=float(payload["high"]),
                low=float(payload["low"]),
                close=float(payload["close"]),
                volume=float(payload.get("volume") or 0.0),
                complete=True,
            ))
        candles.sort(key=lambda candle: candle.opened_at)
        providers = sorted({
            row.provider for row in rows
        }) if rows else []
        quality = sorted({
            str((dict(row.payload or {})).get("quality")) for row in rows
        }) if rows else []
        provenance = {
            "source": "platform persisted market observations (Eurelia seam)",
            "providers": providers,
            "data_quality_states": quality,
            "requested_limit": config.max_candles,
        }
        return candles, provenance

    def _validate_passed_observations(
        self, observations: list[dict[str, Any]],
    ) -> list[str]:
        """Cross-check the platform-passed observation list; notes only."""
        notes: list[str] = []
        usable = [o for o in observations if isinstance(o, dict) and o]
        if not usable:
            notes.append("platform passed no usable observation payload")
        for observation in usable:
            instrument = observation.get("instrument")
            timeframe = observation.get("timeframe")
            observed_at = observation.get("observed_at")
            if instrument is None or observed_at is None:
                notes.append("passed observation lacks instrument/observed_at")
                continue
            if timeframe is None or timeframe == "":
                notes.append(
                    f"latest platform observation is a quote for {instrument} "
                    "(not a candle); used for context only"
                )
                break
        return notes

    # -- evaluation ------------------------------------------------------ #

    def evaluate(
        self, mission: dict[str, Any], observations: list[dict[str, Any]]
    ) -> StrategyEvaluation:
        digest: dict[str, Any] = {
            "engine": ENGINE_NAME,
            "engine_version": ENGINE_VERSION,
            "evaluated_at": utcnow().isoformat(timespec="seconds"),
            "deterministic": True,
        }
        if not isinstance(mission, dict):
            return _pause(
                f"mission config must be a dict, got {type(mission).__name__}",
                digest | {"invalid_config": True},
            )
        try:
            config = EngineConfig.model_validate(mission)
        except Exception as exc:  # pydantic ValidationError -> honest pause
            return _pause(
                f"invalid mission config: {exc}", digest | {"invalid_config": True}
            )
        known = set(EngineConfig.model_fields)
        unknown_keys = sorted(set(mission) - known)
        if unknown_keys:
            digest["config_unknown_keys"] = unknown_keys
        digest["config"] = config.model_dump(mode="json")
        digest["passed_observation_notes"] = self._validate_passed_observations(
            observations if isinstance(observations, list) else []
        )

        # 1. Candle window + freshness
        candles, provenance = self._load_window(config)
        digest["data_provenance"] = provenance
        if candles is None:
            return _hold(
                "observation store could not be read for this deployment; "
                "no decision was fabricated",
                digest | {"store_unreadable": True},
            )
        if len(candles) < _MIN_CANDLES:
            return _hold(
                f"insufficient data: {len(candles)} closed candles persisted for "
                f"{config.instrument} {config.timeframe.value}, "
                f"{_MIN_CANDLES} required; no decision was fabricated",
                digest | {"insufficient_data": True, "closed_candles": len(candles)},
            )
        now = utcnow()
        newest_open = candles[-1].opened_at
        max_age = config.max_observation_age_seconds or (
            2 * config.timeframe.seconds
        )
        age = (now - newest_open).total_seconds()
        digest["freshness"] = {
            "newest_candle_opened_at": newest_open.isoformat(),
            "age_seconds": age,
            "max_age_seconds": max_age,
            "rule": "2 closed bars of the timeframe (configurable)",
        }
        if age > max_age:
            return _hold(
                f"stale data: newest closed candle is {age / 3600:.1f}h old "
                f"(limit {max_age}s); no decision was fabricated",
                digest | {"stale_data": True},
            )

        series = self._to_series(candles)
        if series is None:
            return _hold(
                "persisted candle window failed validation (ordering/OHLC); "
                "no decision was fabricated",
                digest | {"malformed_data": True},
            )

        # 2. Deterministic strategy selection over the allowlist
        selection, chosen = self._select(config, series)
        digest["selection_trace"] = selection
        if chosen is None:
            return _hold(
                "no actionable strategy signal: " + "; ".join(
                    f"{entry['kind']}: {entry['result']}" for entry in selection
                )[:1500],
                digest,
            )
        decision, kind = chosen
        digest["selected_strategy"] = {
            "kind": kind,
            "version": decision.strategy_version,
        }
        digest["decision_evidence"] = decision.evidence.model_dump()
        digest["decision_window"] = decision.window.model_dump()
        if decision.action == "WAIT":
            return _hold(
                f"{kind} WAIT: " + (
                    decision.evidence.conflicting_evidence[0]
                    if decision.evidence.conflicting_evidence
                    else decision.evidence.evidence_strength_reason
                )[:1500],
                digest,
            )
        return self._actionable(config, decision, kind, digest)

    # -- helpers --------------------------------------------------------- #

    def _to_series(self, candles: list[Candle]) -> CandleSeries | None:
        try:
            return validate_candles(candles, minimum=_MIN_CANDLES)
        except InvalidInputError:
            return None

    def _select(
        self, config: EngineConfig, series: CandleSeries,
    ) -> tuple[list[dict[str, Any]], tuple[Decision, str] | None]:
        """Deterministic selection: catalog order, regime fit, first signal."""
        from ..ta.structure import market_structure

        allowlist = config.allowlist or list(CATALOG)
        structure: dict[str, Any] = market_structure(series)
        trend = structure["trend"]
        trend_state = str(trend["state"]) if isinstance(trend, dict) else "unknown"
        trace: list[dict[str, Any]] = []
        for kind in allowlist:
            if kind not in CATALOG:
                trace.append({"kind": kind, "result": "unknown kind (skipped)"})
                continue
            definition: StrategyDefinition = CATALOG[kind]
            fit = definition.regime_fit.get(trend_state, "unknown")
            if "unfit" in fit:
                trace.append({
                    "kind": kind, "result": f"rejected: regime {trend_state} ({fit})",
                })
                continue
            decision = evaluate_strategy(
                kind, series, config.strategy_params.get(kind)
            )
            if decision.action in ("BUY", "SELL"):
                trace.append({
                    "kind": kind,
                    "result": f"signal {decision.action} "
                    f"({decision.evidence.evidence_strength} evidence)",
                })
                return trace, (decision, kind)
            trace.append({
                "kind": kind,
                "result": f"no signal (WAIT: {decision.evidence.evidence_strength_reason})",
            })
        return trace, None

    def _actionable(
        self, config: EngineConfig, decision: Decision, kind: str,
        digest: dict[str, Any],
    ) -> StrategyEvaluation:
        """Compute the executable quantity; hold honestly when sizing fails."""
        entry, stop = decision.entry, decision.stop
        if entry is None or stop is None:
            return _hold(
                f"{kind} {decision.action} recorded without levels: entry/stop "
                "missing; no executable quantity",
                digest | {"missing_levels": True},
            )
        if config.instrument_spec is None:
            return _hold(
                f"{kind} {decision.action} signal, but mission config carries no "
                "instrument contract metadata: quantity cannot be computed without "
                "fabricating contract terms",
                digest | {"sizing_unavailable": "instrument_spec missing"},
            )
        try:
            spec = InstrumentSpec.model_validate(config.instrument_spec)
        except Exception as exc:
            return _hold(
                f"instrument contract metadata invalid: {exc}",
                digest | {"sizing_unavailable": "invalid instrument_spec"},
            )
        if config.demo_account_id is None:
            return _hold(
                f"{kind} {decision.action} signal, but mission config has no "
                "demo_account_id: no equity input for sizing",
                digest | {"sizing_unavailable": "demo_account_id missing"},
            )
        with self._session_factory() as session:
            account = session.get(DemoAccount, config.demo_account_id)
            if account is None:
                return _hold(
                    "demo account not found for sizing",
                    digest | {"sizing_unavailable": "account not found"},
                )
            equity = Decimal(str(account.current_balance))
            currency = account.currency
        if currency != spec.account_currency:
            return _hold(
                f"account currency {currency} != instrument account currency "
                f"{spec.account_currency}: balance conversion is not modelled; "
                "quantity cannot be computed honestly",
                digest | {"sizing_unavailable": "currency mismatch"},
            )
        stop_distance = abs(Decimal(str(entry)) - Decimal(str(stop)))
        try:
            sizing = position_size(
                spec, equity, config.risk_pct, stop_distance,
                reference_price=Decimal(str(entry)),
            )
        except InvalidInputError as exc:
            return _hold(
                f"risk sizing rejected: {exc}",
                digest | {"sizing_unavailable": str(exc)},
            )
        digest["sizing"] = {
            "equity": str(equity),
            "risk_pct": str(config.risk_pct),
            "requested_risk": str(sizing.requested_risk),
            "actual_risk": str(sizing.actual_risk),
            "value_per_pip": str(sizing.value_per_pip),
            "notes": sizing.notes,
        }
        return StrategyEvaluation(
            engine=ENGINE_NAME,
            decision=StrategyDecision(
                action="buy" if decision.action == "BUY" else "sell",
                quantity=float(sizing.volume),
                rationale=(
                    f"{kind} {decision.action} at {entry}: "
                    f"{decision.evidence.evidence_strength_reason}; stop {stop}"
                )[:2000],
                inputs_digest=digest,
            ),
        )


# --------------------------------------------------------------------------- #
# Registration hook (documented wiring for Eurelia / the platform)
# --------------------------------------------------------------------------- #

def register_zhimski_strategy_engine(
    engines: MutableMapping[str, StrategyEngine],
    *,
    session_factory: Callable[[], Any],
) -> ZhimskiStrategyEngine:
    """Register the production engine under the name ``zhimski``.

    This is the integration hook Eurelia (or any platform wiring) calls -
    it imports nothing from the tools layer, so no circular dependency is
    possible. Ownership: Zhimski owns the adapter; the caller owns WHEN it
    is registered into ``STRATEGY_ENGINES``.
    """
    engine = ZhimskiStrategyEngine(session_factory)
    engines[engine.name] = engine
    return engine


_READONLY_SESSION_FACTORIES: dict[str, Any] = {}


def build_readonly_session_factory(database_url: str) -> Any:
    """Session factory for read-only observation access.

    The engine reads persisted observations through its own short-lived
    sessions. NullPool keeps zero connections open between evaluations so
    per-test / per-app wiring never leaks file handles. SQLite pragmas
    mirror ``db.session.build_engine`` (foreign keys, busy timeout, WAL).
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.pool import NullPool

    from ...db.session import build_session_factory

    if database_url in _READONLY_SESSION_FACTORIES:
        return _READONLY_SESSION_FACTORIES[database_url]
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args = {"check_same_thread": False, "timeout": 30}
    engine_obj = create_engine(
        database_url, pool_pre_ping=True, connect_args=connect_args,
        poolclass=NullPool,
    )
    if database_url.startswith("sqlite"):

        @event.listens_for(engine_obj, "connect")
        def _set_sqlite_pragmas(dbapi_connection: object, _record: object) -> None:
            cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=5000")
            if not str(database_url).endswith(":memory:"):
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    factory = build_session_factory(engine_obj)
    _READONLY_SESSION_FACTORIES[database_url] = factory
    return factory
