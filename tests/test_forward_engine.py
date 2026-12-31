"""Forward observation engine: recording, evaluation, honesty invariants."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from moneypulator.common import utcnow
from moneypulator.db.models import ForwardDecisionRow, ForwardEvaluationRow
from moneypulator.errors import InvalidInputError
from moneypulator.market_data.contracts import Candle as MdCandle
from moneypulator.market_data.contracts import CandleSeries as MdCandleSeries
from moneypulator.market_data.contracts import (
    DataQuality,
    Timeframe,
)
from moneypulator.market_data.persistence import persist_candles
from moneypulator.trading.forward.evaluation import (
    default_observation_loader,
    evaluate_forward_decision,
    evaluate_pending,
    evaluate_scenario,
)
from moneypulator.trading.forward.recording import (
    get_forward_decision,
    list_forward_decisions,
    record_forward_decision,
)
from moneypulator.trading.forward.stats import forward_stats, wilson_interval
from moneypulator.trading.strategy.engine import evaluate_strategy
from moneypulator.trading.ta.ohlcv import Candle, validate_candles

from .conftest import UP_CLOSES, candle_dicts

TF_SECONDS = 3600  # 1h candles


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def to_candles(dicts: list[dict]) -> list[Candle]:
    return [Candle.model_validate(d) for d in dicts]


def buy_decision(candles: list[Candle]):
    series = validate_candles(candles)
    return evaluate_strategy("trend_following", series), series


def post_candles(base: datetime, ohlc: list[tuple[float, float, float, float]]) -> list[Candle]:
    """Post-decision candles starting one timeframe after ``base``."""
    out = []
    for i, (o, h, low, c) in enumerate(ohlc, start=1):
        out.append(Candle(
            opened_at=base + timedelta(seconds=TF_SECONDS * i),
            open=o, high=h, low=low, close=c, volume=100.0,
        ))
    return out


def static_loader(candles: list[Candle]):
    def loader(session, *, instrument, timeframe, after, until):
        return [c for c in candles if after < c.opened_at <= until]
    return loader


def record_buy(session_factory, alice, closes: list[float] | None = None):
    dicts = candle_dicts(closes or UP_CLOSES)
    decision, series = buy_decision(to_candles(dicts))
    with session_factory() as db:
        row = record_forward_decision(
            db, user_id=alice["user_id"], decision=decision, series=series,
            instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
            horizon_bars=5, data_source="unit-test candles",
        )
        db.commit()
        return row.id, decision, series


class TestRecording:
    def test_record_buy_freezes_levels_and_horizon(self, session_factory, alice):
        decision_id, decision, _ = record_buy(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            assert row.action == "BUY"
            assert float(row.entry_price) == pytest.approx(decision.entry)
            assert float(row.stop_price) == pytest.approx(decision.stop)
            assert row.horizon_bars == 5
            last_open = datetime.fromisoformat(row.market_snapshot["last_opened_at"])
            expected_decided = last_open + timedelta(seconds=TF_SECONDS)
            assert row.decided_at == expected_decided
            assert row.horizon_end_at == expected_decided + timedelta(seconds=5 * TF_SECONDS)
            assert row.market_snapshot["regime"] == "up"
            assert row.evaluation_rules["stop_before_target_in_same_bar"] is True
            assert row.evidence["probability"] is None

    def test_record_wait_has_no_levels(self, session_factory, alice):
        dicts = candle_dicts(seg(10.0, 10.6, 40) + seg(10.6, 10.3, 20))
        decision, series = buy_decision(to_candles(dicts))
        assert decision.action == "WAIT"
        with session_factory() as db:
            row = record_forward_decision(
                db, user_id=alice["user_id"], decision=decision, series=series,
                instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                horizon_bars=3, data_source="unit-test candles",
            )
            db.commit()
            assert row.action == "WAIT"
            assert row.entry_price is None and row.stop_price is None

    def test_future_decision_time_rejected(self, session_factory, alice):
        decision, series = buy_decision(to_candles(candle_dicts(UP_CLOSES)))
        with session_factory() as db:
            with pytest.raises(InvalidInputError) as err:
                record_forward_decision(
                    db, user_id=alice["user_id"], decision=decision, series=series,
                    instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                    horizon_bars=5, data_source="unit-test candles",
                    decided_at=utcnow() + timedelta(days=10),
                )
            assert "future" in str(err.value)

    def test_horizon_bounds_enforced(self, session_factory, alice):
        decision, series = buy_decision(to_candles(candle_dicts(UP_CLOSES)))
        for bad in (0, 501):
            with session_factory() as db, pytest.raises(InvalidInputError):
                record_forward_decision(
                    db, user_id=alice["user_id"], decision=decision, series=series,
                    instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                    horizon_bars=bad, data_source="unit-test candles",
                )

    def test_isolation_and_listing(self, session_factory, alice, bob):
        decision_id, _, _ = record_buy(session_factory, alice)
        with session_factory() as db, pytest.raises(InvalidInputError):
            get_forward_decision(db, user_id=bob["user_id"], decision_id=decision_id)
        assert list_forward_decisions(
            session_factory(), user_id=alice["user_id"]
        )  # own listing works


class TestScenarioEvaluation:
    def _buy_row(self, session_factory, alice, *, entry=10.0, stop=9.0, target=11.0):
        dicts = candle_dicts(UP_CLOSES)
        decision, series = buy_decision(to_candles(dicts))
        with session_factory() as db:
            row = record_forward_decision(
                db, user_id=alice["user_id"], decision=decision, series=series,
                instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                horizon_bars=5, data_source="unit-test candles",
            )
            db.commit()
            row.entry_price = entry
            row.stop_price = stop
            row.target_price = target
            db.commit()
            return row.id

    def test_target_hit(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            candles = post_candles(
                row.decided_at, [(10.0, 10.4, 9.8, 10.2), (10.2, 11.5, 10.1, 11.2)]
            )
            result = evaluate_scenario(row, candles)
        assert result["outcome"] == "target_hit"
        assert result["terminal_price"] == 11.0
        assert result["elapsed_bars"] == 2
        assert result["mfe_price"] == pytest.approx(1.5)
        assert result["mae_price"] == pytest.approx(0.2)
        assert result["mfe_pct"] == pytest.approx(0.15)

    def test_invalidation(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            candles = post_candles(row.decided_at, [(10.0, 10.2, 8.9, 9.1)])
            result = evaluate_scenario(row, candles)
        assert result["outcome"] == "invalidated"
        assert result["terminal_price"] == 9.0

    def test_stop_before_target_in_same_bar(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            # One bar touches BOTH the stop (low) and the target (high).
            candles = post_candles(row.decided_at, [(10.0, 11.5, 8.9, 10.0)])
            result = evaluate_scenario(row, candles)
        assert result["outcome"] == "invalidated"
        assert result["elapsed_bars"] == 1

    def test_neither_within_horizon(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            candles = post_candles(
                row.decided_at, [(10.0, 10.4, 9.7, 10.2)] * 3
            )
            result = evaluate_scenario(row, candles)
        assert result["outcome"] == "neither"
        assert result["terminal_price"] == 10.2
        assert result["elapsed_bars"] == 3

    def test_no_post_observations_unevaluable(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            result = evaluate_scenario(row, [])
        assert result["outcome"] == "unevaluable"
        assert "no closed candle observations" in result["reason"]

    def test_sell_mirror(self, session_factory, alice):
        dicts = candle_dicts([22.0 - c for c in UP_CLOSES])
        decision, series = buy_decision(to_candles(dicts))
        with session_factory() as db:
            row = record_forward_decision(
                db, user_id=alice["user_id"], decision=decision, series=series,
                instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                horizon_bars=5, data_source="unit-test candles",
            )
            db.commit()
            row.entry_price = 12.0
            row.stop_price = 13.0
            row.target_price = 10.0
            db.commit()
            # Short: high stays under the stop; low reaches the target.
            candles = post_candles(row.decided_at, [(12.0, 12.4, 9.9, 10.5)])
            result = evaluate_scenario(row, candles)
        assert result["outcome"] == "target_hit"
        assert result["terminal_price"] == 10.0
        assert result["mfe_price"] == pytest.approx(2.1)

    def test_wait_abstention_baselines(self, session_factory, alice):
        dicts = candle_dicts(seg(10.0, 10.6, 40) + seg(10.6, 10.3, 20))
        decision, series = buy_decision(to_candles(dicts))
        with session_factory() as db:
            row = record_forward_decision(
                db, user_id=alice["user_id"], decision=decision, series=series,
                instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                horizon_bars=5, data_source="unit-test candles",
            )
            db.commit()
            candles = post_candles(
                row.decided_at, [(10.3, 10.9, 10.1, 10.6), (10.6, 11.0, 10.2, 10.8)]
            )
            result = evaluate_scenario(row, candles)
        assert result["outcome"] == "abstained"
        reference = row.market_snapshot["last_close"]
        long_mfe = result["detail"]["hypothetical_long"]
        assert long_mfe["mfe_price"] == pytest.approx(11.0 - reference)
        assert long_mfe["mae_price"] == pytest.approx(reference - 10.1)

    def test_out_of_window_candle_rejected(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            # Candle AT the decision time (not strictly after) -> rejected.
            early = Candle(
                opened_at=row.decided_at, open=10.0, high=10.5, low=9.5, close=10.2,
                volume=100.0,
            )
            with pytest.raises(InvalidInputError):
                evaluate_scenario(row, [early])

    def test_replay_determinism(self, session_factory, alice):
        decision_id = self._buy_row(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            candles = post_candles(
                row.decided_at, [(10.0, 10.4, 9.8, 10.2), (10.2, 11.5, 10.1, 11.2)]
            )
            first = evaluate_scenario(row, candles)
            second = evaluate_scenario(row, candles)
        assert first == second


class TestPersistenceEvaluation:
    def test_horizon_guard(self, session_factory, alice):
        decision_id, _, _ = record_buy(session_factory, alice)
        with session_factory() as db:
            with pytest.raises(InvalidInputError) as err:
                evaluate_forward_decision(
                    db, user_id=alice["user_id"], decision_id=decision_id,
                    now=datetime(2024, 1, 1),
                )
            assert "horizon has not elapsed" in str(err.value)

    def test_idempotent_double_evaluation(self, session_factory, alice):
        decision_id, _, _ = record_buy(session_factory, alice)
        now = utcnow() + timedelta(days=3)
        with session_factory() as db:
            post = post_candles_from_row(db, decision_id, alice["user_id"])
            first = evaluate_forward_decision(
                db, user_id=alice["user_id"], decision_id=decision_id,
                now=now, loader=static_loader(post),
            )
            db.commit()
        with session_factory() as db:
            second = evaluate_forward_decision(
                db, user_id=alice["user_id"], decision_id=decision_id,
                now=now + timedelta(hours=1), loader=static_loader(post),
            )
            db.commit()
            rows = list(db.scalars(select(ForwardEvaluationRow).where(
                ForwardEvaluationRow.decision_id == decision_id)))
        assert first["already_evaluated"] is False
        assert second["already_evaluated"] is True
        assert second["outcome"] == first["outcome"]
        assert len(rows) == 1

    def test_decision_row_immutable_through_evaluation(self, session_factory, alice):
        decision_id, _, _ = record_buy(session_factory, alice)
        with session_factory() as db:
            before = db.get(ForwardDecisionRow, decision_id)
            snapshot_before = dict(before.market_snapshot or {})
            post = post_candles_from_row(db, decision_id, alice["user_id"])
            evaluate_forward_decision(
                db, user_id=alice["user_id"], decision_id=decision_id,
                now=utcnow() + timedelta(days=1), loader=static_loader(post),
            )
            db.commit()
        with session_factory() as db:
            after = db.get(ForwardDecisionRow, decision_id)
            assert after.market_snapshot == snapshot_before
            assert after.entry_price == before.entry_price
            assert after.horizon_bars == before.horizon_bars

    def test_evaluate_pending_only_elapsed_and_unevaluated(self, session_factory, alice):
        record_buy(session_factory, alice)                       # long-past decision
        with session_factory() as db:
            decision, series = buy_decision(to_candles(candle_dicts(UP_CLOSES)))
            recent = record_forward_decision(
                db, user_id=alice["user_id"], decision=decision, series=series,
                instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                horizon_bars=5, data_source="unit-test candles",
                decided_at=utcnow() - timedelta(hours=2),   # horizon still open
            )
            db.commit()
        with session_factory() as db:
            results = evaluate_pending(db, user_id=alice["user_id"], now=utcnow())
            db.commit()
            assert {r["decision_id"] for r in results} == {
                d.id for d in list(db.scalars(select(ForwardDecisionRow)))
                if d.id != recent.id
            }

    def test_default_loader_reads_persisted_observations(self, session_factory, alice):
        decision_id, _, _ = record_buy(session_factory, alice)
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            base_time = row.decided_at + timedelta(hours=1)  # first horizon bar
        md_candles = [
            MdCandle(opened_at=base_time + timedelta(hours=i),
                     open=10.0, high=10.6, low=9.9, close=10.3, volume=100.0)
            for i in range(3)
        ]
        with session_factory() as db:
            persist_candles(db, MdCandleSeries(
                instrument="EURUSD", timeframe=Timeframe.H1, provider="test-provider",
                quality=DataQuality.HISTORICAL, candles=md_candles,
            ))
            db.commit()
        with session_factory() as db:
            row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
            candles = default_observation_loader(
                db, instrument="EURUSD", timeframe="1h",
                after=row.decided_at, until=row.horizon_end_at,
            )
        assert len(candles) == 3
        assert candles[0].open == 10.0
        # The decision candle window (before decided_at) must not leak in.
        assert all(c.opened_at > row.decided_at for c in candles)


def post_candles_from_row(db, decision_id, user_id) -> list[Candle]:
    row = get_forward_decision(db, user_id=user_id, decision_id=decision_id)
    return post_candles(
        row.decided_at, [(10.0, 10.4, 9.8, 10.2), (10.2, 11.5, 10.1, 11.2)]
    )


class TestStats:
    def _seed_group(self, session_factory, alice, outcomes: list[str]):
        """Record BUY decisions and evaluate to the given outcomes.

        Post-candles are built from each record's OWN levels so the outcome
        is exactly the requested one."""
        ids = []
        for _ in outcomes:
            ids.append(record_buy(session_factory, alice)[0])
        now = utcnow() + timedelta(days=1)
        for decision_id, outcome in zip(ids, outcomes, strict=True):
            with session_factory() as db:
                row = get_forward_decision(db, user_id=alice["user_id"], decision_id=decision_id)
                entry, stop = float(row.entry_price), float(row.stop_price)
                # trend_following has no target by design; give the seeded
                # record one so target_hit is representable.
                row.target_price = entry + 2.0 * (entry - stop)
                db.commit()
                if outcome == "target_hit":
                    # Bar crosses the target; low stays well above the stop.
                    ohlc = [(entry, row.target_price + 0.05, entry - 0.1, entry + 0.05)]
                elif outcome == "invalidated":
                    ohlc = [(entry, entry + 0.05, stop - 0.05, stop + 0.05)]
                else:
                    ohlc = [(entry, entry + 0.05, entry - 0.05, entry)]
                post = post_candles(row.decided_at, ohlc)
                evaluate_forward_decision(
                    db, user_id=alice["user_id"], decision_id=decision_id,
                    now=now, loader=static_loader(post),
                )
                db.commit()
        return ids

    def test_grouped_stats_with_wilson_interval(self, session_factory, alice):
        self._seed_group(session_factory, alice, ["target_hit"] * 8 + ["invalidated"] * 2)
        with session_factory() as db:
            stats = forward_stats(db, user_id=alice["user_id"], group_by="strategy")
        group = stats["groups"][0]
        assert group["key"] == "trend_following@1.0.0"
        assert group["by_outcome"] == {"target_hit": 8, "invalidated": 2}
        assert group["hit_rate"] == 0.8
        interval = group["hit_rate_ci95_wilson"]
        assert interval[0] < 0.8 < interval[1]
        expected = wilson_interval(8, 10)
        assert interval == [pytest.approx(expected[0]), pytest.approx(expected[1])]
        assert group["small_sample_warning"] is not None  # 10 < 30
        assert "calibrated probability" in stats["disclaimer"]
        assert "never counted as trades" in stats["disclaimer"]

    def test_wait_kept_separate_from_hit_rates(self, session_factory, alice):
        self._seed_group(session_factory, alice, ["target_hit", "invalidated"])
        dicts = candle_dicts(seg(10.0, 10.6, 40) + seg(10.6, 10.3, 20))
        decision, series = buy_decision(to_candles(dicts))
        now = utcnow() + timedelta(days=1)
        with session_factory() as db:
            row = record_forward_decision(
                db, user_id=alice["user_id"], decision=decision, series=series,
                instrument="EURUSD", timeframe="1h", timeframe_seconds=TF_SECONDS,
                horizon_bars=2, data_source="unit-test candles",
            )
            db.commit()
            post = post_candles(row.decided_at, [(10.3, 10.9, 10.1, 10.6)])
            evaluate_forward_decision(
                db, user_id=alice["user_id"], row=row, now=now,
                loader=static_loader(post),
            )
            db.commit()
        with session_factory() as db:
            stats = forward_stats(db, user_id=alice["user_id"], group_by="strategy")
        group = stats["groups"][0]
        assert group["wait"] == 1
        # WAIT abstention must not inflate the resolved sample.
        assert group["by_outcome"] == {"target_hit": 1, "invalidated": 1}
        assert group["hit_rate"] == 0.5

    def test_grouping_and_filters(self, session_factory, alice):
        self._seed_group(session_factory, alice, ["target_hit"])
        with session_factory() as db:
            by_tf = forward_stats(db, user_id=alice["user_id"], group_by="timeframe")
            by_regime = forward_stats(db, user_id=alice["user_id"], group_by="regime")
            filtered = forward_stats(
                db, user_id=alice["user_id"], group_by="instrument", instrument="EURUSD"
            )
            other = forward_stats(
                db, user_id=alice["user_id"], group_by="instrument", instrument="GBPUSD"
            )
        assert by_tf["groups"][0]["key"] == "1h"
        assert by_regime["groups"][0]["key"] == "up"
        assert filtered["groups"][0]["key"] == "EURUSD"
        assert other["groups"] == []

    def test_wilson_interval_edges(self):
        assert wilson_interval(0, 0) is None
        low, high = wilson_interval(0, 10)
        # Wilson upper bound for 0/10 at 95%: ~0.278 (hand-checked).
        assert low == 0.0 and high == pytest.approx(0.2775, abs=1e-3)
        with pytest.raises(InvalidInputError):
            wilson_interval(11, 10)

    def test_isolation_between_users(self, session_factory, alice, bob):
        self._seed_group(session_factory, alice, ["target_hit"])
        with session_factory() as db:
            stats = forward_stats(db, user_id=bob["user_id"], group_by="strategy")
        assert stats["groups"] == []
