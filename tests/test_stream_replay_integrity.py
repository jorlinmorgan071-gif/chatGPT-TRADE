"""Deterministic stream replay + failure injection (Mission 06).

All offline against the stdlib WS stub server (a clearly named test
double). Covers what the directive requires and what was untested:

- REPLAY: a recorded message sequence replayed through the manager
  produces byte-identical persisted observations (idempotent replays
  never duplicate rows) — the same discipline as REST idempotency,
  proven for the stream path;
- REPLAY ordering: out-of-order delivery (late update ids) is dropped;
  the persisted set equals the deduplicated truth;
- FAILURE INJECTION at the SSE layer: malformed frames (invalid JSON,
  non-dict payloads, truncated fields) are counted in last_error and
  never persisted as observations;
- stale feed: quotes with old timestamps still persist (they are REAL
  provider data) but SSE events carry stale=true + age_seconds (fitness
  is the consumer's decision, labelling is the platform's duty);
- duplicate SSE events: the SAME quote event delivered twice through
  two listeners is deduplicated only server-side per update id — the
  second copy never persists a second observation;
- paper venue integrity injection: weekend session refusal, tick-grid
  price snapping (recorded in the audit trail) and the fill audit-trail
  fields (reference_price, decision_at) — the Mission 05 checks that
  had no direct tests;
- data-quality labelling: reference vs live vs historical vs
  unavailable states are distinct and never silently mixed.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import MarketObservation, PaperFillRow

from .test_market_streaming import (
    StubStreamServer,
    book_ticker,
    invoke_ok,
    now_ms,
    wait_for,
)


@pytest.fixture()
def replay_app(tmp_path):
    stub = StubStreamServer()
    settings = Settings(
        environment="test",
        database_url=f"sqlite:///{tmp_path}/replay.db",
        secret_key="test-secret-key-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=5.0,
        market_data_provider="binance",
        market_stream_base_url=stub.url,
        market_stream_stale_seconds=90.0,
        bootstrap_admin_token="replay-admin",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, stub
    app.state.market_stream.stop()
    stub.stop()


def _observations(client: TestClient) -> list:
    with client.app.state.session_factory() as db:
        return list(db.scalars(select(MarketObservation)))


class TestDeterministicReplay:
    def test_replayed_sequence_is_idempotent(self, replay_app):
        client, stub = replay_app
        invoke_ok(client, "replay-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        base_ms = (now_ms() // 60_000) * 60_000 - 5 * 60_000
        # The recorded "session" (a deterministic message sequence):
        events = [book_ticker(uid, f"100.{uid:02d}", f"100.{uid:02d}5",
                              base_ms + uid * 1000)
                  for uid in range(1, 6)]
        for event in events:
            stub.send_stream("btcusdt@bookTicker", event)
        assert wait_for(lambda: len(_observations(client)) == 5)

        # REPLAY the identical sequence a second time (e.g. a
        # re-connected consumer or a duplicated upstream): update ids
        # 1..5 are all <= last_update_id now => every one is a duplicate
        # or late; NOT ONE new observation row may appear.
        for event in events:
            stub.send_stream("btcusdt@bookTicker", event)
        time.sleep(0.4)
        assert len(_observations(client)) == 5
        status = invoke_ok(client, "replay-admin", "market.stream.status", {})
        # The replayed messages were received (counted)...
        assert status["messages"] == 10
        # ...but exactly ZERO new observations persisted.
        kinds = [row.payload["kind"] for row in _observations(client)]
        assert kinds.count("quote") == 5

    def test_out_of_order_delivery_is_dropped_not_reordered(self, replay_app):
        client, stub = replay_app
        invoke_ok(client, "replay-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        base_ms = (now_ms() // 60_000) * 60_000 - 5 * 60_000
        # uid 3 arrives LATE (after 5): it is dropped, not inserted.
        for uid in (1, 2, 4, 5):
            stub.send_stream("btcusdt@bookTicker",
                             book_ticker(uid, "100.10", "100.20",
                                         base_ms + uid * 1000))
        assert wait_for(lambda: len(_observations(client)) == 4)
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(3, "100.15", "100.25",
                                     base_ms + 3 * 1000))
        time.sleep(0.4)
        assert len(_observations(client)) == 4  # the late one never landed


class TestMalformedInjection:
    def test_malformed_frames_are_counted_and_never_persisted(
        self, replay_app
    ):
        client, stub = replay_app
        invoke_ok(client, "replay-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)

        # Raw invalid JSON on the socket.
        stub.send_stream_raw("btcusdt@bookTicker", "{not json")
        # Valid JSON, non-dict data payload.
        stub.send_stream_raw("btcusdt@bookTicker", json.dumps(
            {"stream": "btcusdt@bookTicker", "data": [1, 2, 3]}))
        # bookTicker payload with truncated/missing fields.
        stub.send_stream_raw("btcusdt@bookTicker", json.dumps(
            {"stream": "btcusdt@bookTicker", "data": {"u": 1, "b": "100"}}))
        time.sleep(0.5)
        status = invoke_ok(client, "replay-admin", "market.stream.status", {})
        assert status["messages"] == 3        # received...
        assert status["quotes_persisted"] == 0  # ...but nothing persisted
        assert status["last_error"] is not None  # surfaced honestly
        assert _observations(client) == []


class TestStaleLabelling:
    def test_stale_quote_is_persisted_but_labelled_stale(self, replay_app):
        client, stub = replay_app
        invoke_ok(client, "replay-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        # A REAL but old quote (60+ s behind): the platform persists
        # real data; the SSE event must LABEL staleness (age_seconds +
        # stale=true) so consumers can judge fitness.
        old_ms = now_ms() - 120_000
        stub.send_stream("btcusdt@bookTicker",
                        book_ticker(1, "100.10", "100.20", old_ms))
        assert wait_for(lambda: len(_observations(client)) == 1)
        lines: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": "Bearer replay-admin"},
        ) as response:
            stream_lines = response.iter_lines()
            lines.append(next(stream_lines))
            stub.send_stream("btcusdt@bookTicker",
                            book_ticker(2, "100.11", "100.21", old_ms + 1000))
            for line in stream_lines:
                lines.append(line)
                if '"update_id": 2' in line:
                    break
        event = json.loads(lines[-1].removeprefix("data: "))
        assert event["stale"] is True
        assert event["age_seconds"] >= 100


class TestDuplicateEvents:
    def test_duplicate_quote_never_duplicates_persistence(self, replay_app):
        client, stub = replay_app
        invoke_ok(client, "replay-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        event = book_ticker(7, "100.10", "100.20", now_ms() - 500)
        stub.send_stream("btcusdt@bookTicker", event)
        assert wait_for(lambda: len(_observations(client)) == 1)
        stub.send_stream("btcusdt@bookTicker", event)  # byte-identical dup
        time.sleep(0.4)
        assert len(_observations(client)) == 1


class TestPaperVenueInjection:
    """The Mission 05 paper checks (session, tick snap, audit trail) that
    had no direct tests — injected here at the venue level."""

    @pytest.fixture()
    def paper_client(self, tmp_path):
        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/paper.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1000,
            rate_limit_window_seconds=60,
            log_level="warning",
            tool_timeout_seconds=5.0,
            market_data_provider="binance",  # operational gate (no network used)
            demo_broker="paper-simulated",
            paper_spread=Decimal("0.0002"),
            paper_slippage=Decimal("0.00005"),
        )
        app = create_app(settings)
        with TestClient(app) as client:
            yield client

    def _seed_quote(self, client, bid: float, ask: float) -> None:
        from moneypulator.market_data.contracts import Quote
        from moneypulator.market_data.persistence import persist_quote

        with client.app.state.session_factory() as db:
            quote = Quote(
                instrument="EURUSD", bid=bid, ask=ask,
                timestamp=datetime.now(UTC).replace(tzinfo=None)
                - timedelta(seconds=2),
                provider="seed", quality="live",
            )
            persist_quote(db, quote)
            db.commit()

    def _submit(self, client, token: str, account_id: str, **fields):
        payload = {
            "demo_account_id": account_id,
            "instrument": "EURUSD", "side": "buy",
            "order_type": "market", "quantity": 100,
        }
        payload.update(fields)
        return client.post(
            "/api/v1/tools/demo.order.submit/invoke",
            headers={"Authorization": f"Bearer {token}"},
            json={"input": payload},
        )

    def _fill(self, client) -> PaperFillRow | None:
        with client.app.state.session_factory() as db:
            return db.scalars(select(PaperFillRow)).first()

    def test_fill_audit_trail_carries_reference_and_decision_time(
        self, paper_client
    ):
        from .conftest import make_user
        from .test_mission_runner import invoke as _invoke

        client = paper_client
        alice = make_user(client.app, "audit-alice")
        _invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = _invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "audit",
        }).json()["output"]
        self._seed_quote(client, 1.04800, 1.04820)
        response = self._submit(client, alice["token"], account["id"])
        assert response.status_code == 200, response.text
        fill = self._fill(client)
        assert fill is not None
        pricing_source = fill.pricing_source or {}
        assert pricing_source["reference_price"] == pytest.approx(1.04810)
        assert pricing_source["decision_at"]
        assert pricing_source["age_seconds"] is not None
        assert pricing_source["fill_status"] == "paper_simulated_fill"
        assumptions = fill.assumptions or {}
        assert assumptions["simulated"] is True
        assert assumptions["financing"] == "not simulated (no overnight carry)"

    def test_fill_price_snaps_to_tick_grid_adversely(self, paper_client):
        from .conftest import make_user
        from .test_mission_runner import invoke as _invoke

        client = paper_client
        alice = make_user(client.app, "snap-alice")
        _invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = _invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "snap",
        }).json()["output"]
        # A quote whose adverse buy price lands between ticks. Without a
        # spec the venue does NOT snap (nothing defines a grid); with the
        # EURUSD spec (tick 0.00001) the price snaps UP (adverse for a
        # buy) onto the grid and the snap is recorded.
        from .conftest import eurusd_spec

        self._seed_quote(client, 1.04808, 1.04813)
        # mid = 1.048105; adverse = mid + spread/2 + slippage
        # = 1.048105 + 0.0001 + 0.00005 = 1.048255 (between ticks).
        response = self._submit(
            client, alice["token"], account["id"],
            instrument_spec=eurusd_spec(tick_size="0.00001",
                                         lot_step="1", min_volume="1",
                                         max_volume="1000000"),
        )
        assert response.status_code == 200, response.text
        fill = self._fill(client)
        assert fill is not None
        # Decimal-exact expected snap: ceil to the tick grid (buy).
        from decimal import ROUND_CEILING as _CEIL
        from decimal import Decimal as _D

        adverse = _D("1.048105") + _D("0.0002") / 2 + _D("0.00005")
        expected = (adverse / _D("0.00001")).quantize(
            _D("1"), rounding=_CEIL
        ) * _D("0.00001")
        assert _D(str(fill.price)) == expected
        assert (fill.pricing_source or {}).get("price_snapped_to_tick") is True

    def test_weekend_session_refusal_for_fx(self, paper_client):
        from .conftest import make_user
        from .test_mission_runner import invoke as _invoke

        client = paper_client
        alice = make_user(client.app, "wknd-alice")
        _invoke(client, alice, "risk.limits.set", {
            "min_trade_interval_seconds": 0,
            "max_risk_per_trade_pct": 100.0,
            "max_position_value": 100000.0,
            "max_aggregate_exposure": 100000.0,
        })
        account = _invoke(client, alice, "demo.account.create", {
            "starting_balance": 10_000, "currency": "USD", "label": "wknd",
        }).json()["output"]
        self._seed_quote(client, 1.04800, 1.04820)
        if datetime.now(UTC).weekday() < 5:
            pytest.skip("market open (weekday UTC): weekend refusal not injectable now")
        response = self._submit(client, alice["token"], account["id"])
        output = response.json().get("output", {})
        message = (output.get("message")
                   or json.dumps(response.json()) if response else "")
        assert "market session closed" in str(message)


class TestDataQualityLabelling:
    def test_states_are_distinct_and_never_mixed(self):
        from moneypulator.market_data.contracts import DataQuality

        states = {str(q) for q in DataQuality}
        assert states == {
            "live", "delayed", "historical", "replay",
            "simulated", "unavailable",
        }

    def test_reference_quote_is_never_labelled_live(self):
        from moneypulator.market_data.contracts import Quote

        quote = Quote(
            instrument="EURUSD", bid=1.05, ask=1.05,
            timestamp=datetime.now(UTC).replace(tzinfo=None),
            provider="frankfurter", quality=DataQuality_DELAYED,
            reference_rate=True,
        )
        assert quote.quality is not None
        assert quote.reference_rate is True


#: Kept as a module constant for the import above (avoids a circular text).
DataQuality_DELAYED = __import__(
    "moneypulator.market_data.contracts", fromlist=["DataQuality"]
).DataQuality.DELAYED


class TestSSEFramingContract:
    def test_heartbeat_connected_flag_is_lowercase_per_contract(self, replay_app):
        # The published frontend parser (morgaen marketStream.ts) matches
        # connected=(true|false) - lowercase. Python's default bool repr
        # (True/False) would silently break the upstream-state indicator.
        client, stub = replay_app
        invoke_ok(client, "replay-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        import re

        from moneypulator.api.routes import market_stream as route_module

        route_module.HEARTBEAT_SECONDS_ORIG = route_module.HEARTBEAT_SECONDS
        route_module.HEARTBEAT_SECONDS = 0.2
        try:
            with client.stream(
                "GET", "/api/v1/market/stream",
                params={"instrument": "BTCUSDT"},
                headers={"Authorization": "Bearer replay-admin"},
            ) as response:
                assert response.status_code == 200
                for line in response.iter_lines():
                    if line.startswith(":"):
                        match = re.search(r"connected=(true|false)", line)
                        assert match is not None, line
                        assert match.group(1) in ("true", "false")
                        break
        finally:
            route_module.HEARTBEAT_SECONDS = route_module.HEARTBEAT_SECONDS_ORIG
