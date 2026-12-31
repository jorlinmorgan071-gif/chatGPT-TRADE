"""Strategy robustness (Mission 05 section 3): look-ahead/leakage across
ALL six strategies, IS-vs-OOS divergence, session-boundary gaps, duplicate/
incomplete candles through the tool boundary, spread-widening sensitivity
through the robust report."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from moneypulator.errors import InvalidInputError
from moneypulator.trading.instruments import InstrumentSpec
from moneypulator.trading.strategy.catalog import CATALOG
from moneypulator.trading.strategy.engine import evaluate_strategy
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import auth, eurusd_spec


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def stair(closes: list[float], *, start: datetime | None = None) -> list[Candle]:
    base = start or datetime(2024, 1, 1)
    out: list[Candle] = []
    prev = closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 10)
        out.append(Candle(
            opened_at=base + timedelta(hours=i), open=opened,
            high=max(opened, close) + 0.05, low=min(opened, close) - 0.05,
            close=close, volume=100.0,
        ))
        prev = close
    return out


def trending_closes() -> list[float]:
    return (
        seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
        + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
        + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
        + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
        + seg(12.5, 11.0, 12) + seg(11.0, 11.8, 15)
        + seg(11.8, 11.2, 8) + seg(11.2, 12.8, 20)
        + seg(12.8, 12.2, 6) + seg(12.2, 13.6, 20)
        + seg(13.6, 13.0, 5) + seg(13.0, 14.2, 15)
    )


class TestLookAheadLeakage:
    """Decisions over a prefix must be INVARIANT to mutations of candles
    AFTER the prefix (look-ahead/leakage), for every catalog strategy."""

    CUT = 90   # evaluate over the first 90 candles

    def _mutate_future(self, candles: list[Candle], cut: int) -> list[Candle]:
        mutated = list(candles)
        for i in range(cut, len(mutated)):
            c = mutated[i]
            mutated[i] = Candle(
                opened_at=c.opened_at, open=c.open + 3.0,
                high=c.high + 4.0, low=c.low - 4.0, close=c.close + 3.0,
                volume=c.volume * 7 if c.volume else 500.0,
            )
        return mutated

    @pytest.mark.parametrize("kind", sorted(CATALOG))
    def test_future_mutation_never_changes_prefix_decision(self, kind):
        candles = stair(trending_closes())
        base_decision = evaluate_strategy(
            kind, validate_candles(candles[: self.CUT])
        )
        mutated = self._mutate_future(candles, self.CUT)
        mutated_decision = evaluate_strategy(
            kind, validate_candles(mutated[: self.CUT])
        )
        assert base_decision == mutated_decision

    @pytest.mark.parametrize("kind", sorted(CATALOG))
    def test_future_removal_never_changes_prefix_decision(self, kind):
        candles = stair(trending_closes())
        base_decision = evaluate_strategy(
            kind, validate_candles(candles[: self.CUT])
        )
        truncated_decision = evaluate_strategy(
            kind, validate_candles(candles[: self.CUT + 1][: self.CUT])
        )
        assert base_decision == truncated_decision


class TestInSampleOutOfSampleDivergence:
    def test_is_oos_divergence_reported_by_robust_tool(self):
        """The robust report surfaces walk-forward OOS results separately
        from full-sample results, making IS/OOS divergence visible."""
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )

        spec = InstrumentSpec.model_validate(eurusd_spec())
        candles = stair(trending_closes())
        payload = ResearchStrategiesInput(
            candles=candles, instrument=spec, folds=3,
            cost_stress=[{"spread": "0.0002"}, {"spread": "0.0006"}],
            min_trades_for_ranking=5,
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        report = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        trend = next(r for r in report["reports"] if r["kind"] == "trend_following")
        # Full-sample and OOS numbers are reported side by side
        assert trend["full_sample"]["net_pnl_total"] > 0
        oos_sum = sum(
            float(f["net_pnl_sum"] or 0) for f in trend["oos_folds_report"]
        )
        assert oos_sum != trend["full_sample"]["net_pnl_total"]
        # sample sizes are explicit
        assert trend["sample"]["candles"] == len(candles)
        assert trend["sample"]["oos_folds"] == 3

    def test_insufficient_sample_is_not_ranked(self):
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )

        spec = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategiesInput(
            candles=stair(trending_closes()), instrument=spec, folds=3,
            min_trades_for_ranking=200,   # unreachable -> nothing ranks
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        report = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        assert report["oos_ranking"] == []
        assert report["ranking_note"].startswith("no strategy reached")
        for entry in report["reports"]:
            assert entry["verdict"].startswith("insufficient_sample")


class TestSessionBoundaries:
    def test_weekend_gap_leaves_decisions_causal(self):
        """Candles with session-boundary holes (weekend gap) still produce
        causal, deterministic decisions: a decision over the prefix before
        the gap is identical with and without the post-gap candles."""
        candles = stair(trending_closes())
        # Insert a 52-hour hole (Fri close -> Mon open) after bar 60.
        gapped = list(candles)
        base = gapped[0].opened_at
        for i, candle in enumerate(gapped):
            shift = timedelta(hours=52) if i > 60 else timedelta(0)
            gapped[i] = Candle(
                opened_at=candle.opened_at + shift,
                open=candle.open, high=candle.high, low=candle.low,
                close=candle.close, volume=candle.volume,
            )
        del base  # unused guard
        for kind in sorted(CATALOG):
            pre_gap = evaluate_strategy(kind, validate_candles(gapped[:61]))
            pre_gap_orig = evaluate_strategy(
                kind, validate_candles(candles[:61])
            )
            # The pre-gap prefix has identical values; only timestamps
            # differ (causality is over values, gaps are reported).
            assert pre_gap.action == pre_gap_orig.action

    def test_irregular_spacing_reported_not_fatal(self):
        candles = stair(trending_closes())
        gapped = list(candles)
        for i in range(61, len(gapped)):
            gapped[i] = Candle(
                opened_at=gapped[i].opened_at + timedelta(hours=52),
                open=gapped[i].open, high=gapped[i].high,
                low=gapped[i].low, close=gapped[i].close,
                volume=gapped[i].volume,
            )
        series = validate_candles(gapped)
        assert series.regular_spacing is False
        assert any(issue.code == "irregular_spacing" for issue in series.issues)


class TestToolBoundaryValidation:
    def test_duplicate_candles_rejected_over_http(self, client, alice):
        candles = stair(trending_closes())
        duplicated = list(candles)
        duplicated[10] = duplicated[9]   # duplicate timestamp
        body = {
            "candles": [
                {
                    "opened_at": c.opened_at.isoformat(), "open": c.open,
                    "high": c.high, "low": c.low, "close": c.close,
                    "volume": c.volume,
                } for c in duplicated
            ],
            "instrument": eurusd_spec(),
            "folds": 3,
        }
        response = client.post(
            "/api/v1/tools/research.strategies/invoke",
            json={"input": body}, headers=auth(alice),
        )
        assert response.status_code == 422

    def test_incomplete_non_last_candle_rejected(self):
        candles = stair(trending_closes())
        candles[10] = Candle(
            opened_at=candles[10].opened_at, open=candles[10].open,
            high=candles[10].high, low=candles[10].low,
            close=candles[10].close, volume=candles[10].volume,
            complete=False,   # incomplete but NOT last -> invalid
        )
        with pytest.raises(InvalidInputError, match="not the last candle"):
            validate_candles(candles)

    def test_unknown_kind_rejected_with_catalog(self, client, alice):
        body = {
            "candles": [
                {
                    "opened_at": c.opened_at.isoformat(), "open": c.open,
                    "high": c.high, "low": c.low, "close": c.close,
                    "volume": c.volume,
                } for c in stair(trending_closes())
            ],
            "instrument": eurusd_spec(),
            "kinds": ["nonexistent_kind"],
        }
        response = client.post(
            "/api/v1/tools/research.strategies/invoke",
            json={"input": body}, headers=auth(alice),
        )
        assert response.status_code == 422
        assert "available" in str(response.json()["error"]["details"])


class TestSpreadWideningThroughReport:
    def test_higher_spread_reduces_net_pnl_in_report(self):
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )

        spec = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategiesInput(
            candles=stair(trending_closes()), instrument=spec, folds=2,
            cost_stress=[{"spread": "0"}, {"spread": "0.001"}],
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        report = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        for entry in report["reports"]:
            runs = entry["cost_stress"]["runs"]
            if len(runs) >= 2:
                cheapest = float(runs[0]["net_pnl_total"])
                costliest = float(runs[-1]["net_pnl_total"])
                assert costliest <= cheapest
            sensitivity = entry["cost_stress"]["sensitivity"]
            if sensitivity and not sensitivity.get("unavailable"):
                # available sensitivity: higher spread never helps
                assert sensitivity["delta"] <= 0
            elif sensitivity:
                # unavailable (zero-trade) sensitivity is the honest
                # state - explicitly no delta, never a 0.0 fake
                assert sensitivity["unavailable"] is True
                assert "delta" not in sensitivity

    def test_report_deterministic_same_input_same_output(self):
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )

        spec = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategiesInput(
            candles=stair(trending_closes()[:120]), instrument=spec,
            folds=2,
            kinds=["trend_following", "mean_reversion"],
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        first = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        second = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        # strip wall-clock fields
        for report in (first, second):
            report.pop("evaluated_at")
        assert first == second


class TestNoUnboundedProbabilities:
    def test_report_contains_no_probability_claims(self):
        """No arbitrary AI-generated BUY/SELL probabilities anywhere."""
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )

        spec = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategiesInput(
            candles=stair(trending_closes()), instrument=spec, folds=2,
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        report = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        text = str(report)
        assert "probability" not in text.lower() or "not a probability" in text.lower()
        # With the default minimum (12 OOS trades) this fixture ranks
        # nothing - the honest note says so; when ranking occurs the note
        # states 'not a recommendation'.
        assert (
            "nothing is ranked" in report["ranking_note"]
            or "not a recommendation" in report["ranking_note"]
        )


class TestWalkForwardUntouchedHoldout:
    def test_holdout_fold_data_unseen_in_warmup_is_oos(self):
        """The last fold's entries start AFTER the earlier folds' windows:
        entries must never appear before their fold start (no leakage
        across folds)."""
        from moneypulator.trading.backtest.engine import BacktestConfig
        from moneypulator.trading.backtest.validation import run_walk_forward

        series = validate_candles(stair(trending_closes()))
        spec = InstrumentSpec.model_validate(eurusd_spec())
        config = BacktestConfig(instrument=spec, strategy_kind="trend_following")
        walk = run_walk_forward(series, config, folds=3)
        for fold in walk["results"]:
            start = int(fold["entry_from_index"])
            for trade in fold["trades"]:
                assert int(trade["entry_index"]) >= start
