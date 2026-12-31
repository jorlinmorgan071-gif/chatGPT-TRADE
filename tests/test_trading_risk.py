"""RiskGuardian: every server-side limit, emergency stop, defaults.

Unit-level tests with a real database session (no broker, no network): the
guardian is deterministic and every denial cites its limit.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from moneypulator.common import utcnow
from moneypulator.db.base import Base
from moneypulator.trading import accounts as accounts_service
from moneypulator.trading.risk_guardian import (
    DEFAULT_MAX_AGGREGATE_EXPOSURE,
    DEFAULT_MAX_OPEN_POSITIONS,
    DEFAULT_MAX_POSITION_VALUE,
    DEFAULT_MAX_RISK_PER_TRADE_PCT,
    RiskGuardian,
)

USER = "usr_risktest0000000000000001"


@pytest.fixture()
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        from moneypulator.db.models import User

        db.add(User(id=USER, username="risktester", role="user", is_active=True))
        db.flush()
        yield db


@pytest.fixture()
def guardian():
    return RiskGuardian()


def make_account(session, *, starting=10_000, current=None) -> object:
    return accounts_service.create_account(
        session, USER, starting_balance=Decimal(str(starting))
    )


def check(guardian, session, account, *, quantity=1.0, price=100.0,
          instrument="BTCUSDT", order_type="market", age=1.0):
    return guardian.check_order(
        session,
        user_id=USER,
        account=account,
        instrument=instrument,
        order_type=order_type,
        quantity=quantity,
        reference_price=price,
        reference_price_age_seconds=age,
        market_data_operational=True,
    )


class TestDefaults:
    def test_defaults_are_conservative(self, session, guardian):
        row = guardian.limits_for(session, USER)
        assert float(row.max_risk_per_trade_pct) == float(DEFAULT_MAX_RISK_PER_TRADE_PCT)
        assert float(row.max_position_value) == float(DEFAULT_MAX_POSITION_VALUE)
        assert int(row.max_open_positions) == DEFAULT_MAX_OPEN_POSITIONS
        assert float(row.max_aggregate_exposure) == float(DEFAULT_MAX_AGGREGATE_EXPOSURE)
        assert row.emergency_stop is False
        assert row.allowed_instruments is None

    def test_limits_row_is_per_user(self, session, guardian):
        other = "usr_risktest0000000000000002"
        from moneypulator.db.models import User

        session.add(User(id=other, username="other", role="user", is_active=True))
        row_a = guardian.limits_for(session, USER)
        row_b = guardian.limits_for(session, other)
        assert row_a.id != row_b.id
        guardian.set_limits(session, USER, {"max_open_positions": 9})
        assert int(guardian.limits_for(session, other).max_open_positions) == 5


class TestAllow:
    def test_small_order_within_limits_allowed(self, session, guardian):
        account = make_account(session)
        decision = check(guardian, session, account, quantity=1.0, price=100.0)
        assert decision.allowed is True
        assert decision.reason == "risk limits satisfied"


class TestDenials:
    def test_per_trade_risk(self, session, guardian):
        account = make_account(session)  # equity 10000, 1% -> 100
        decision = check(guardian, session, account, quantity=2.0, price=100.0)
        assert decision.allowed is False
        assert decision.limit == "max_risk_per_trade_pct"
        assert decision.observed == {
            "at_risk": 200.0, "risk_basis": "notional",
            "equity": 10000.0, "limit_pct": 1.0,
        }

    def test_per_trade_risk_with_stop_uses_stop_based_loss(self, session, guardian):
        account = make_account(session)  # equity 10000, 1% -> 100
        # Strategy-sized order: honest max loss = quantity * stop distance.
        # Exactly at the cap (10*10=100 == 1% of 10000) is allowed - the
        # denial boundary is strictly above the cap.
        at_cap = guardian.check_order(
            session, user_id=USER, account=account, instrument="BTCUSDT",
            order_type="market", quantity=10.0, reference_price=100.0,
            reference_price_age_seconds=1.0, market_data_operational=True,
            stop_distance=10.0,
        )
        assert at_cap.allowed is True
        decision = guardian.check_order(
            session, user_id=USER, account=account, instrument="BTCUSDT",
            order_type="market", quantity=11.0, reference_price=100.0,
            reference_price_age_seconds=1.0, market_data_operational=True,
            stop_distance=10.0,
        )
        assert decision.allowed is False  # 11*10=110 at-risk > 100 cap
        assert decision.limit == "max_risk_per_trade_pct"
        assert decision.observed["risk_basis"] == "stop_distance"
        assert decision.observed["at_risk"] == 110.0

    def test_position_value(self, session, guardian):
        account = make_account(session)
        guardian.set_limits(session, USER, {"max_risk_per_trade_pct": 100.0})
        decision = check(guardian, session, account, quantity=60.0, price=100.0)
        assert decision.limit == "max_position_value"
        assert decision.observed["notional"] == 6000.0

    def test_allowed_instruments(self, session, guardian):
        account = make_account(session)
        guardian.set_limits(session, USER, {"allowed_instruments": ["ETHUSDT"]})
        decision = check(guardian, session, account, instrument="BTCUSDT")
        assert decision.limit == "allowed_instruments"

    def test_stale_market_data(self, session, guardian):
        account = make_account(session)
        decision = check(guardian, session, account, age=120.0)
        assert decision.limit == "stale_market_data"

    def test_missing_price(self, session, guardian):
        account = make_account(session)
        decision = guardian.check_order(
            session, user_id=USER, account=account, instrument="BTCUSDT",
            order_type="market", quantity=1.0, reference_price=None,
            reference_price_age_seconds=None, market_data_operational=True,
        )
        assert decision.limit == "stale_market_data"

    def test_market_data_down(self, session, guardian):
        account = make_account(session)
        decision = guardian.check_order(
            session, user_id=USER, account=account, instrument="BTCUSDT",
            order_type="market", quantity=1.0, reference_price=100.0,
            reference_price_age_seconds=1.0, market_data_operational=False,
        )
        assert decision.limit == "provider_health"

    def test_limit_order_does_not_need_market_data(self, session, guardian):
        account = make_account(session)
        decision = guardian.check_order(
            session, user_id=USER, account=account, instrument="BTCUSDT",
            order_type="limit", quantity=1.0, reference_price=None,
            reference_price_age_seconds=None, market_data_operational=False,
        )
        assert decision.allowed is True

    def test_min_trade_interval(self, session, guardian):
        from moneypulator.db.models import Order

        account = make_account(session)
        now = utcnow()
        session.add(
            Order(
                id="ord_intervaltest00000000000001",
                demo_account_id=account.id,
                user_id=USER,
                instrument="BTCUSDT", side="buy", order_type="market",
                quantity=1.0, status="submitted",
                submitted_at=now,
                created_at=now,
            )
        )
        session.flush()
        decision = check(guardian, session, account)
        assert decision.limit == "min_trade_interval_seconds"
        assert decision.observed["limit_seconds"] == 60

    def test_equity_drawdown(self, session, guardian):
        account = make_account(session, starting=10_000, current=None)
        guardian.set_limits(session, USER, {"max_risk_per_trade_pct": 100.0})
        account.current_balance = 8900.0  # 11% drawdown >= 10% limit
        decision = check(guardian, session, account)
        assert decision.limit == "max_equity_drawdown_pct"
        assert decision.observed["drawdown_pct"] == pytest.approx(11.0, abs=0.01)

    def test_daily_loss(self, session, guardian):
        from moneypulator.db.models import Position

        account = make_account(session)
        now = utcnow()
        session.add(
            Position(
                id="pos_dailylosstest0000000000001",
                demo_account_id=account.id,
                user_id=USER,
                instrument="BTCUSDT", side="buy", quantity=1.0,
                avg_price=100.0, realized_pnl=-350.0, status="closed",
                opened_at=now, closed_at=now,
            )
        )
        session.flush()
        decision = check(guardian, session, account)
        assert decision.limit == "max_daily_loss_pct"  # 350 >= 3% of 10000
        assert decision.observed["daily_loss"] == 350.0

    def test_aggregate_exposure_and_open_positions(self, session, guardian):
        from moneypulator.db.models import Position

        account = make_account(session)
        guardian.set_limits(
            session, USER,
            {"max_risk_per_trade_pct": 100.0, "max_open_positions": 1},
        )
        now = utcnow()
        session.add(
            Position(
                id="pos_aggregatetest000000000001",
                demo_account_id=account.id,
                user_id=USER,
                instrument="BTCUSDT", side="buy", quantity=50.0,
                avg_price=100.0, status="open", opened_at=now,
            )
        )
        session.flush()
        decision = check(guardian, session, account, quantity=1.0)
        # 5000 open + 100 new <= 20000 aggregate, but open positions == 1
        assert decision.limit == "max_open_positions"
        assert decision.observed["open_positions"] == 1

    def test_aggregate_exposure_breach(self, session, guardian):
        from moneypulator.db.models import Position

        account = make_account(session)
        guardian.set_limits(
            session, USER,
            {"max_risk_per_trade_pct": 100.0, "max_position_value": 30000.0},
        )
        now = utcnow()
        session.add(
            Position(
                id="pos_aggregate2test000000000001",
                demo_account_id=account.id,
                user_id=USER,
                instrument="BTCUSDT", side="buy", quantity=195.0,
                avg_price=100.0, status="open", opened_at=now,
            )
        )
        session.flush()
        decision = check(guardian, session, account, quantity=60.0)
        assert decision.limit == "max_aggregate_exposure"
        assert decision.observed["aggregate"] == 25500.0  # 19500 open + 6000 new


class TestEmergencyStop:
    def test_stop_denies_everything(self, session, guardian):
        account = make_account(session)
        guardian.emergency_stop(session, USER, "manual test")
        decision = check(guardian, session, account)
        assert decision.allowed is False
        assert decision.limit == "emergency_stop"
        assert "manual test" in decision.reason

    def test_clear_restores(self, session, guardian):
        account = make_account(session)
        guardian.emergency_stop(session, USER, "x")
        guardian.clear_emergency_stop(session, USER)
        assert check(guardian, session, account).allowed is True
        row = guardian.limits_for(session, USER)
        assert row.emergency_stop is False

    def test_stop_is_recorded_with_timestamp(self, session, guardian):
        guardian.emergency_stop(session, USER, "reason here")
        row = guardian.limits_for(session, USER)
        assert row.emergency_stop_at is not None
        assert row.emergency_stop_reason == "reason here"
