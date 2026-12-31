"""Forward performance statistics by strategy/version, instrument, timeframe
and regime.

Honesty rules:
- hit rate is a RAW SAMPLE PROPORTION of pre-registered scenarios - never a
  calibrated probability; the Wilson interval is a frequentist CI on that
  proportion and is labelled as such;
- groups with tiny samples carry explicit warnings (n < 30);
- WAIT abstentions are reported separately and never counted as trades;
- this layer measures hypothetical forward scenarios - paper-execution
  performance (demo accounts) is a different system and is never merged here.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from sqlalchemy import select

from ...common import utcnow
from ...db.models import ForwardDecisionRow, ForwardEvaluationRow
from ...errors import InvalidInputError

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

#: Below this many resolved (target/invalidated) scenarios, group statistics
#: carry an explicit small-sample warning.
_MIN_RELIABLE_SAMPLES = 30
_Z_95 = 1.959963984540054  # two-sided normal quantile for 95% confidence


def wilson_interval(successes: int, total: int, *, z: float = _Z_95) -> tuple[float, float] | None:
    """Wilson score interval for a binomial proportion (deterministic).

    Returns ``None`` when ``total`` is 0 (undefined, never fabricated).
    """
    if total <= 0:
        return None
    if not 0 <= successes <= total:
        raise InvalidInputError(
            f"invalid counts: {successes}/{total}",
        )
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    spread = (
        z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    )
    return max(0.0, center - spread), min(1.0, center + spread)


def forward_stats(
    session: Session,
    *,
    user_id: str,
    group_by: str = "strategy",
    instrument: str | None = None,
    timeframe: str | None = None,
    include_wait: bool = True,
) -> dict[str, Any]:
    """Aggregate forward-evaluation statistics for the calling user.

    ``group_by`` selects the aggregation key: ``strategy`` (kind+version),
    ``instrument``, ``timeframe`` or ``regime`` (the market snapshot's regime
    assessment at decision time).
    """
    if group_by not in ("strategy", "instrument", "timeframe", "regime"):
        raise InvalidInputError(
            "group_by must be one of strategy/instrument/timeframe/regime",
            details={"got": group_by},
        )

    decisions: list[ForwardDecisionRow] = list(
        session.scalars(
            select(ForwardDecisionRow).where(ForwardDecisionRow.user_id == user_id)
        )
    )
    if instrument:
        decisions = [d for d in decisions if d.instrument == instrument]
    if timeframe:
        decisions = [d for d in decisions if d.timeframe == timeframe]

    evaluations: dict[str, ForwardEvaluationRow] = {
        row.decision_id: row
        for row in session.scalars(
            select(ForwardEvaluationRow).where(ForwardEvaluationRow.user_id == user_id)
        )
    }

    groups: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        key = _group_key(decision, group_by)
        bucket = groups.setdefault(key, _empty_bucket(key))
        bucket["total_decisions"] += 1
        evaluation = evaluations.get(decision.id)
        if evaluation is None:
            bucket["pending"] += 1
            continue
        bucket["evaluated"] += 1
        outcome = evaluation.outcome
        if decision.action == "WAIT":
            bucket["wait"] += 1
            detail = evaluation.detail or {}
            for side in ("hypothetical_long", "hypothetical_short"):
                excursion = detail.get(side)
                if excursion and excursion.get("mfe_pct") is not None:
                    bucket["wait_baseline_mfe_pct"][side].append(
                        float(excursion["mfe_pct"])
                    )
            continue
        bucket["by_outcome"][outcome] = bucket["by_outcome"].get(outcome, 0) + 1
        if outcome in ("target_hit", "invalidated"):
            bucket["_resolved"] += 1
            if outcome == "target_hit":
                bucket["_targets"] += 1
        if evaluation.mfe_pct is not None:
            bucket["mfe_pct"].append(float(evaluation.mfe_pct))
        if evaluation.mae_pct is not None:
            bucket["mae_pct"].append(float(evaluation.mae_pct))

    rendered: list[dict[str, Any]] = []
    for key in sorted(groups):
        bucket = groups[key]
        resolved = bucket.pop("_resolved")
        targets = bucket.pop("_targets")
        bucket["wait_baseline_mfe_pct"] = {
            side: _summarize(values)
            for side, values in bucket["wait_baseline_mfe_pct"].items()
        }
        bucket["mfe_pct"] = _summarize(bucket["mfe_pct"])
        bucket["mae_pct"] = _summarize(bucket["mae_pct"])
        if resolved > 0:
            interval = wilson_interval(targets, resolved)
            bucket["hit_rate"] = targets / resolved
            bucket["hit_rate_ci95_wilson"] = (
                None if interval is None else [interval[0], interval[1]]
            )
        else:
            bucket["hit_rate"] = None
            bucket["hit_rate_ci95_wilson"] = None
        bucket["small_sample_warning"] = (
            f"only {resolved} resolved scenarios (<{_MIN_RELIABLE_SAMPLES}): "
            "estimates are unstable; collect more pre-registered decisions"
            if 0 < resolved < _MIN_RELIABLE_SAMPLES
            else None
        )
        rendered.append(bucket)

    return {
        "group_by": group_by,
        "filters": {"instrument": instrument, "timeframe": timeframe},
        "groups": rendered,
        "generated_at": utcnow().isoformat(timespec="seconds"),
        "disclaimer": (
            "hit_rate is a raw sample proportion of pre-registered scenarios; the "
            "Wilson interval is a frequentist confidence interval on that proportion. "
            "Neither is a calibrated probability for future trades. WAIT decisions are "
            "abstentions and are never counted as trades."
        ),
        "method": "pre-registered forward decisions evaluated at their horizons",
    }


def _group_key(decision: ForwardDecisionRow, group_by: str) -> str:
    if group_by == "strategy":
        return f"{decision.strategy_kind}@{decision.strategy_version}"
    if group_by == "instrument":
        return decision.instrument
    if group_by == "timeframe":
        return decision.timeframe
    snapshot = decision.market_snapshot or {}
    return str(snapshot.get("regime") or decision.strategy_kind)


def _empty_bucket(key: str) -> dict[str, Any]:
    return {
        "key": key,
        "total_decisions": 0,
        "evaluated": 0,
        "pending": 0,
        "wait": 0,
        "by_outcome": {},
        "_resolved": 0,
        "_targets": 0,
        "mfe_pct": [],
        "mae_pct": [],
        "wait_baseline_mfe_pct": {"hypothetical_long": [], "hypothetical_short": []},
    }


def _summarize(values: list[float]) -> dict[str, Any] | None:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    return {
        "n": n,
        "mean": sum(ordered) / n,
        "median": ordered[n // 2] if n % 2 == 1 else (ordered[n // 2 - 1] + ordered[n // 2]) / 2,
        "min": ordered[0],
        "max": ordered[-1],
    }
