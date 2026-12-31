"""Streaming layer: WS client, manager reliability, SSE subscription API.

All tests run against a local stdlib WebSocket STUB server (a clearly
named test double, no network) and verify the full reliability contract:
handshake, ping/pong heartbeat, quote/kline ingestion + persistence with
websocket provenance, developing-candle handling, update-id and interval
sequence-gap detection + REST backfill with provenance, bounded queues /
counted backpressure drops, stale-timeout force reconnect, abrupt-
disconnect reconnect + resubscription, reference-counted subscriptions,
unsubscribe idling, honest status, tool honesty for non-streaming
providers, and SSE endpoint behaviour (auth, events, cleanup).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import queue
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from moneypulator.app import create_app
from moneypulator.config import Settings
from moneypulator.db.models import EventRecord, MarketObservation
from moneypulator.events.ambient import bind_session
from moneypulator.market_data.streaming import BinanceStreamManager
from moneypulator.market_data.ws import (
    OP_CLOSE,
    OP_PING,
    OP_PONG,
    OP_TEXT,
    encode_frame,
    read_frame,
)


def now_ms() -> int:
    return int(time.time() * 1000)


def wait_for(predicate, timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result:
            return result
        time.sleep(0.02)
    return None


def book_ticker(update_id: int, bid: str, ask: str, event_ms: int) -> dict:
    return {
        "e": "bookTicker", "u": update_id, "s": "BTCUSDT",
        "b": bid, "a": ask, "E": event_ms,
    }


def kline(open_ms: int, close_price: str, closed: bool, interval: str = "1m") -> dict:
    return {
        "e": "kline", "E": open_ms + 1000, "s": "BTCUSDT",
        "k": {
            "t": open_ms, "T": open_ms + 59_999, "i": interval, "x": closed,
            "o": "100.00", "h": "101.00", "l": "99.00",
            "c": close_price, "v": "12.5",
        },
    }


class StubStreamServer:
    """A tiny stdlib WebSocket server - a TEST DOUBLE (no real exchange).

    Supports: the HTTP upgrade handshake, unmasked text/ping/close frames
    to connected clients, reading client (masked) frames, and abrupt
    client-side closes. Serves any stream name; combined-stream JSON
    messages sent via ``send_stream``.
    """

    def __init__(self) -> None:
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(8)
        self.port = self._server.getsockname()[1]
        self.clients: list[socket.socket] = []
        self._locks: list[threading.Lock] = []
        self.handshakes: list[str] = []
        self.controls: list[dict[str, Any]] = []
        self.pongs: list[bytes] = []
        self._stop = threading.Event()
        threading.Thread(target=self._accept_loop, daemon=True).start()

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.port}"

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _addr = self._server.accept()
            except OSError:
                return
            threading.Thread(
                target=self._handle_client, args=(conn,), daemon=True
            ).start()

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(30)
        lock = threading.Lock()
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            request_line = data.split(b"\r\n")[0].decode()
            path = request_line.split(" ")[1]
            key = ""
            for line in data.split(b"\r\n"):
                if line.lower().startswith(b"sec-websocket-key:"):
                    key = line.split(b":", 1)[1].strip().decode()
            accept = base64.b64encode(
                hashlib.sha1(
                    (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
                ).digest()
            ).decode()
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode()
            )
            self.handshakes.append(path)
            self.clients.append(conn)
            self._locks.append(lock)
            while not self._stop.is_set():
                opcode, _fin, payload = read_frame(conn)
                if opcode == OP_TEXT:
                    try:
                        self.controls.append(json.loads(payload))
                    except ValueError:
                        self.controls.append({"raw": payload.decode(errors="replace")})
                elif opcode == OP_PING:
                    self._send_to(conn, OP_PONG, payload, lock)
                elif opcode == OP_PONG:
                    self.pongs.append(payload)
                elif opcode == OP_CLOSE:
                    self._send_to(conn, OP_CLOSE, b"", lock)
                    break
        except Exception:  # noqa: BLE001 - test double: any teardown is fine
            pass
        finally:
            with contextlib.suppress(OSError):
                conn.close()
            if conn in self.clients:
                index = self.clients.index(conn)
                self.clients.pop(index)
                self._locks.pop(index)

    def _send_to(
        self, conn: socket.socket, opcode: int, payload: bytes, lock: threading.Lock
    ) -> None:
        with lock, contextlib.suppress(OSError):
            conn.sendall(encode_frame(opcode, payload, mask=False))

    def send_stream(self, stream: str, payload: dict[str, Any]) -> None:
        """Push a combined-stream message to all connected clients."""
        message = json.dumps({"stream": stream, "data": payload})
        for index, conn in enumerate(list(self.clients)):
            self._send_to(conn, OP_TEXT, message.encode(), self._locks[index])

    def send_stream_raw(self, _stream: str, raw: str) -> None:
        """Push a RAW text frame (failure injection: invalid JSON,
        truncated payloads, non-dict data) straight to the wire."""
        for index, conn in enumerate(list(self.clients)):
            self._send_to(conn, OP_TEXT, raw.encode(), self._locks[index])

    def send_ping(self, payload: bytes = b"heartbeat") -> None:
        for index, conn in enumerate(list(self.clients)):
            self._send_to(conn, OP_PING, payload, self._locks[index])

    def close_client(self, index: int = 0) -> None:
        """Abruptly close one connection (triggers manager reconnect).

        shutdown() (not just close()) is essential: a plain close from
        another thread does NOT wake a peer blocked in recv on Linux, so
        the manager would never observe the disconnect. shutdown always
        delivers the FIN.
        """
        conn = self.clients[index]
        self.clients.pop(index)
        self._locks.pop(index)
        with contextlib.suppress(OSError):
            conn.shutdown(socket.SHUT_RDWR)
        with contextlib.suppress(OSError):
            conn.close()

    def stop(self) -> None:
        self._stop.set()
        for conn in list(self.clients):
            with contextlib.suppress(OSError):
                conn.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                conn.close()
        with contextlib.suppress(OSError):
            self._server.close()


class StubRestServer:
    """Tiny stdlib REST server for REST-backfill tests (a TEST DOUBLE)."""

    def __init__(self, routes: dict[str, Any]) -> None:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                key = urlparse(self.path).path
                status, body = parent.routes.get(key, (404, {"error": "no route"}))
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args: object) -> None:
                pass

        self.routes = routes
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def make_stream_settings(tmp_path, stub: StubStreamServer, rest: StubRestServer | None,
                          **overrides: Any) -> Settings:
    rest_base = f"http://127.0.0.1:{rest.port}" if rest is not None else ""
    values: dict[str, Any] = {
        "environment": "test",
        "database_url": f"sqlite:///{tmp_path}/stream.db",
        "secret_key": "test-secret-key-0123456789abcdef",
        "run_migrations": True,
        "rate_limit_requests": 1000,
        "rate_limit_window_seconds": 60,
        "log_level": "warning",
        "tool_timeout_seconds": 5.0,
        "market_data_provider": "binance",
        "market_data_base_url": rest_base,
        "market_stream_base_url": stub.url,
        "market_stream_stale_seconds": 90.0,
        "market_stream_queue_bound": 2000,
        "bootstrap_admin_token": "stream-admin",
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture()
def stream_app(tmp_path):
    """App wired to a stub WS stream server and a stub REST server."""
    stub = StubStreamServer()
    rest_routes: dict[str, Any] = {}
    rest = StubRestServer(rest_routes)
    settings = make_stream_settings(tmp_path, stub, rest)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, stub, rest_routes
    app.state.market_stream.stop()
    stub.stop()
    rest.stop()


def invoke(client: TestClient, token: str, tool: str, payload: dict) -> Any:
    return client.post(
        f"/api/v1/tools/{tool}/invoke",
        headers={"Authorization": f"Bearer {token}"},
        json={"input": payload},
    )


def invoke_ok(client: TestClient, token: str, tool: str, payload: dict) -> dict:
    response = invoke(client, token, tool, payload)
    assert response.status_code == 200, response.text
    return response.json()["output"]


def manager_status(client: TestClient) -> dict:
    return invoke_ok(client, "stream-admin", "market.stream.status", {})


def _observations(client: TestClient) -> list[MarketObservation]:
    with client.app.state.session_factory() as db:
        return list(db.scalars(select(MarketObservation)))


def _rows_with_transport(client: TestClient, transport: str) -> list:
    return [r for r in _observations(client)
            if (r.payload or {}).get("transport") == transport]


class TestIngestion:
    def test_quote_stream_persists_with_provenance_and_events(self, stream_app):
        client, stub, _routes = stream_app
        subscribed = invoke_ok(
            client, "stream-admin", "market.stream.subscribe",
            {"instrument": "BTCUSDT"},
        )
        assert subscribed["transport"] == "websocket"
        assert subscribed["already_subscribed"] is False
        wait_for(lambda: len(stub.handshakes) == 1)

        event_ms = now_ms() - 500
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(1, "100.10", "100.20", event_ms))
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(2, "100.11", "100.21", event_ms + 100))
        assert wait_for(lambda: len(_observations(client)) == 2)

        rows = sorted(_observations(client), key=lambda r: r.observed_at)
        assert all(r.payload["transport"] == "websocket" for r in rows)
        assert all(r.payload["kind"] == "quote" for r in rows)
        assert rows[0].payload["spread"] == pytest.approx(0.10, abs=1e-9)
        assert rows[0].provider == "binance"
        with client.app.state.session_factory() as db:
            events = list(db.scalars(
                select(EventRecord).where(EventRecord.name == "MARKET_DATA_UPDATED")
            ))
            assert len(events) == 2
            assert events[0].producer == "stream-manager"
            assert events[0].payload["transport"] == "websocket"
        status = manager_status(client)
        assert status["quotes_persisted"] == 2

    def test_kline_stream_persists_only_closed_candles(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT", "timeframe": "1m"})
        wait_for(lambda: len(stub.handshakes) == 1)
        minute = 60_000
        base = (now_ms() // minute) * minute - 10 * minute

        # Developing candle (x=false): fanned out, never persisted.
        stub.send_stream("btcusdt@kline_1m",
                         kline(base + 4 * minute, "100.50", False))
        time.sleep(0.3)
        assert _observations(client) == []
        # Closed candle (x=true): persisted with websocket provenance.
        stub.send_stream("btcusdt@kline_1m",
                         kline(base + 3 * minute, "100.40", True))
        assert wait_for(lambda: len(_observations(client)) == 1)
        row = _observations(client)[0]
        assert row.payload["kind"] == "candle"
        assert row.payload["transport"] == "websocket"
        assert row.payload["complete"] is True
        assert manager_status(client)["candles_persisted"] == 1

    def test_duplicate_and_late_quote_updates_are_dropped(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        event_ms = now_ms() - 500
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(1, "100.10", "100.20", event_ms))
        # duplicate update id and a LATE update id: both must be dropped
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(1, "100.10", "100.20", event_ms))
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(0, "100.10", "100.20", event_ms))
        assert wait_for(lambda: manager_status(client)["messages"] == 3)
        assert wait_for(lambda: len(_observations(client)) == 1)


class TestGapsAndBackfill:
    def test_update_id_gap_is_counted(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        event_ms = now_ms() - 500
        stub.send_stream("btcusdt@bookTicker", book_ticker(1, "100.10", "100.20", event_ms))
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(5, "100.11", "100.21", event_ms + 100))
        assert wait_for(lambda: len(_observations(client)) == 2)
        assert manager_status(client)["sequence_gaps"] == 1

    def test_kline_gap_triggers_rest_backfill_with_provenance(self, stream_app):
        client, stub, routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT", "timeframe": "1m"})
        wait_for(lambda: len(stub.handshakes) == 1)
        minute = 60_000
        base = (now_ms() // minute) * minute - 10 * minute

        # Closed candle at T, then one at T+3m: two intervals are missing.
        stub.send_stream("btcusdt@kline_1m", kline(base, "100.00", True))
        assert wait_for(lambda: len(_observations(client)) == 1)
        routes["/api/v3/klines"] = (
            200,
            [
                [base, "100.00", "101.00", "99.00", "100.00", "10.0",
                 0, "1", "1", "1", "1", "0"],
                [base + minute, "100.00", "101.50", "99.50", "100.50", "11.0",
                 0, "1", "1", "1", "1", "0"],
                [base + 2 * minute, "100.50", "101.50", "99.50", "101.00", "12.0",
                 0, "1", "1", "1", "1", "0"],
            ],
        )
        stub.send_stream("btcusdt@kline_1m",
                         kline(base + 3 * minute, "101.00", True))

        backfilled = wait_for(
            lambda: _rows_with_transport(client, "rest_backfill_after_gap")
        )
        assert backfilled, "expected REST backfill rows"
        rows = _rows_with_transport(client, "rest_backfill_after_gap")
        # The T row already existed (websocket) - only the 2 missing
        # intervals are inserted, idempotently.
        assert len(rows) == 2
        status = manager_status(client)
        assert status["sequence_gaps"] == 1
        assert status["backfills"] == 1


class TestReliability:
    def test_server_ping_is_answered_with_pong(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        stub.send_ping(b"hb-1")
        assert wait_for(lambda: len(stub.pongs) == 1)
        assert stub.pongs[0] == b"hb-1"

    def test_abrupt_disconnect_reconnects_and_resubscribes(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        stub.close_client(0)  # abrupt close -> reconnect with backoff
        assert wait_for(lambda: len(stub.handshakes) == 2, timeout=8.0)
        # The reconnect re-requests the stream in its handshake URL.
        assert "btcusdt@bookTicker" in stub.handshakes[1]
        assert manager_status(client)["reconnects"] >= 1

    def test_server_pings_keep_the_socket_alive_no_stale_reconnect(self):
        # Liveness counts EVERY frame: a quiet connection kept alive by
        # server pings alone must NOT be force-reconnected.
        stub = StubStreamServer()
        try:
            manager = BinanceStreamManager(
                rest_provider=None,
                stream_base=stub.url,
                stale_seconds=2.0,
                queue_bound=100,
                session_factory=None,
                bus=None,
            )
            manager.subscribe("BTCUSDT", None)
            wait_for(lambda: len(stub.handshakes) == 1)
            for _ in range(6):  # ~3s of ping-only liveness > stale window
                stub.send_ping(b"hb")
                time.sleep(0.5)
            assert len(stub.handshakes) == 1
            status = manager.status()
            assert "stale timeout" not in (status["last_error"] or "")
            assert status["connected"] is True
            manager.stop()
        finally:
            stub.stop()

    def test_stale_timeout_forces_reconnect(self):
        # Direct manager (no app): silence past the stale timeout is a
        # force-reconnect, never fabricated data.
        stub = StubStreamServer()
        try:
            manager = BinanceStreamManager(
                rest_provider=None,
                stream_base=stub.url,
                stale_seconds=2.0,
                queue_bound=100,
                session_factory=None,
                bus=None,
            )
            manager.subscribe("BTCUSDT", None)
            wait_for(lambda: len(stub.handshakes) == 1)
            stub.send_stream("btcusdt@bookTicker",
                             book_ticker(1, "100.0", "100.1", now_ms()))
            time.sleep(2.5)  # > stale window; watchdog polls every ~1s
            assert wait_for(lambda: len(stub.handshakes) == 2, timeout=8.0)
            status = manager.status()
            assert "stale timeout" in (status["last_error"] or "")
            assert status["reconnects"] >= 1
            manager.stop()
        finally:
            stub.stop()

    def test_bounded_queue_counts_backpressure_drops(self, stream_app):
        # A slow persister + a fast burst: overflow drops the OLDEST events
        # and counts them - backpressure is surfaced, never hidden.
        client, stub, _routes = stream_app

        class SlowSessionFactory:
            def __init__(self, inner: Any) -> None:
                self._inner = inner

            def __call__(self) -> Any:
                time.sleep(0.05)  # the "slow" part
                return self._inner()

        manager = BinanceStreamManager(
            rest_provider=None,
            stream_base=stub.url,
            queue_bound=10,
            session_factory=SlowSessionFactory(client.app.state.session_factory),
            bus=None,
        )
        try:
            manager.subscribe("BTCUSDT", None)
            wait_for(lambda: len(stub.handshakes) == 1)
            event_ms = now_ms() - 500
            for i in range(60):
                stub.send_stream(
                    "btcusdt@bookTicker",
                    book_ticker(i + 1, "100.10", "100.20", event_ms + i),
                )
            assert wait_for(
                lambda: manager.status()["dropped_events"] >= 5, timeout=10.0
            ), f"expected counted drops, got {manager.status()['dropped_events']}"
            assert wait_for(
                lambda: manager.status()["quotes_persisted"] >= 1, timeout=10.0
            )
        finally:
            manager.stop()

    def test_subscriptions_are_reference_counted(self, stream_app):
        # Two holders of one stream: one leaving must not kill the other's
        # data flow; the last holder leaving idles the manager.
        client, stub, _routes = stream_app
        manager = client.app.state.market_stream
        first = invoke_ok(client, "stream-admin", "market.stream.subscribe",
                          {"instrument": "BTCUSDT"})
        assert first["already_subscribed"] is False
        second = manager.subscribe("BTCUSDT", None)
        assert second["already_subscribed"] is True
        assert second["holders"] == 2

        released = manager.unsubscribe("BTCUSDT", None)
        assert released["removed"] is True
        assert released["holders_remaining"] == 1
        assert manager.health.running  # still streaming for the other holder

        event_ms = now_ms() - 500
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(1, "100.10", "100.20", event_ms))
        assert wait_for(lambda: len(_observations(client)) == 1)

        last = manager.unsubscribe("BTCUSDT", None)
        assert last["removed"] is True
        assert wait_for(lambda: not manager.health.running)

    def test_unsubscribe_without_subscription_is_honest(self, stream_app):
        client, _stub, _routes = stream_app
        result = invoke_ok(client, "stream-admin", "market.stream.unsubscribe",
                           {"instrument": "ETHUSDT"})
        assert result["removed"] is False
        assert "no such subscription" in result["reason"]


class TestStatusAndHonesty:
    def test_status_reports_honest_stream_state(self, stream_app):
        client, _stub, _routes = stream_app
        status = manager_status(client)
        assert status["provider_supports_streaming"] is True
        assert "genuine WebSocket streaming" in status["note"]
        assert status["transport"] in ("websocket", "disconnected")
        assert status["subscriptions"] == []

    def test_non_binance_provider_refuses_streams(self, tmp_path):
        # Frankfurter is an honest REST/reference-rate provider: the
        # streaming surface must refuse it, not pretend.
        stub = StubStreamServer()
        try:
            settings = make_stream_settings(
                tmp_path, stub, None, market_data_provider="frankfurter",
                bootstrap_admin_token="fx-admin",
            )
            app = create_app(settings)
            with TestClient(app) as client:
                tools = {
                    t["name"]: t["status"]
                    for t in client.get(
                        "/api/v1/tools",
                        headers={"Authorization": "Bearer fx-admin"},
                    ).json()
                }
                assert tools["market.stream.subscribe"] == "unavailable"
                assert tools["market.stream.unsubscribe"] == "unavailable"

                response = invoke(client, "fx-admin", "market.stream.subscribe",
                                  {"instrument": "EURUSD"})
                assert response.status_code == 503
                error = response.json()["error"]
                assert error["code"] == "tool_unconfigured"
                assert error["details"]["status"] == "unavailable"

                status = invoke_ok(client, "fx-admin", "market.stream.status", {})
                assert status["provider_supports_streaming"] is False
                assert "does not support streaming" in status["note"]
        finally:
            stub.stop()

    def test_stream_tools_require_market_read(self, stream_app):
        client, _stub, _routes = stream_app
        app = client.app
        with app.state.session_factory() as db:
            with bind_session(db):
                user = app.state.security.create_user(
                    db, username="noscope", role="user"
                )
                _key, token = app.state.security.create_api_key(
                    db, user_id=user.id, label="noscope",
                    scopes=["tools:invoke"],
                )
            db.commit()
        response = client.post(
            "/api/v1/tools/market.stream.subscribe/invoke",
            headers={"Authorization": f"Bearer {token}"},
            json={"input": {"instrument": "BTCUSDT"}},
        )
        assert response.status_code == 403
        missing = response.json()["error"]["details"]["missing"]
        assert "market:read" in missing


class TestSSEEndpoint:
    def test_sse_streams_events_and_cleans_up(self, stream_app):
        client, stub, _routes = stream_app
        from moneypulator.api.routes import market_stream as route_module

        route_module._user_stream_counts.clear()
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        lines: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": "Bearer stream-admin"},
        ) as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            assert response.headers["x-transport"] == "websocket-upstream"
            for line in response.iter_lines():
                lines.append(line)
                if len(lines) == 1:
                    # first event received; now push a real market update
                    stub.send_stream(
                        "btcusdt@bookTicker",
                        book_ticker(1, "100.10", "100.20", now_ms() - 500),
                    )
                    continue
                if '"type": "quote"' in line:
                    break
        assert "subscribed" in lines[0]
        assert '"type": "quote"' in lines[-1]
        # The listener is removed when the client disconnects.
        assert wait_for(lambda: not client.app.state.market_stream._listeners)
        status = manager_status(client)
        # The tool subscription still holds a reference: still streaming.
        assert status["running"] is True

    def test_sse_requires_authentication(self, stream_app):
        client, _stub, _routes = stream_app
        response = client.get("/api/v1/market/stream", params={"instrument": "BTCUSDT"})
        assert response.status_code == 401

    def test_sse_requires_market_read_permission(self, stream_app):
        client, _stub, _routes = stream_app
        app = client.app
        with app.state.session_factory() as db:
            with bind_session(db):
                user = app.state.security.create_user(
                    db, username="sse-noscope", role="user"
                )
                _key, token = app.state.security.create_api_key(
                    db, user_id=user.id, label="sse-noscope",
                    scopes=["memory:read"],
                )
            db.commit()
        response = client.get(
            "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 403
        assert "market:read" in response.json()["error"]["details"]["missing"]

    def test_sse_caps_concurrent_streams_per_user(self, stream_app):
        client, _stub, _routes = stream_app
        from moneypulator.api.routes import market_stream as route_module

        route_module._user_stream_counts.clear()
        with client.app.state.session_factory() as db:
            principal = client.app.state.security.authenticate(db, "stream-admin")
            user_id = principal.user_id
        route_module._user_stream_counts[user_id] = (
            route_module.MAX_CONCURRENT_STREAMS_PER_USER
        )
        try:
            response = client.get(
                "/api/v1/market/stream",
                params={"instrument": "BTCUSDT"},
                headers={"Authorization": "Bearer stream-admin"},
            )
            assert response.status_code == 429
            assert response.json()["error"]["code"] == "rate_limited"
        finally:
            route_module._user_stream_counts.clear()


class TestSSESchemaV2:
    def test_events_carry_schema_v2_metadata(self, stream_app):
        client, stub, _routes = stream_app
        from moneypulator.api.routes import market_stream as route_module

        route_module._user_stream_counts.clear()
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        lines: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": "Bearer stream-admin"},
        ) as response:
            for line in response.iter_lines():
                lines.append(line)
                if len(lines) == 1:
                    stub.send_stream(
                        "btcusdt@bookTicker",
                        book_ticker(1, "100.10", "100.20", now_ms() - 500),
                    )
                    continue
                if '"type": "quote"' in line:
                    break
        import json as _json

        initial = _json.loads(lines[0].removeprefix("data: "))
        assert initial["schema_version"] == 2
        assert initial["provider"] == "binance"
        quote_event = _json.loads(lines[-1].removeprefix("data: "))
        assert quote_event["schema_version"] == 2
        assert quote_event["provider"] == "binance"
        assert quote_event["quality"] == "live"
        assert quote_event["update_id"] == 1
        assert quote_event["gap"] is False
        assert "stale" in quote_event and "age_seconds" in quote_event
        # Backward compatibility: the original keys are all still present.
        for key in ("type", "instrument", "bid", "ask", "timestamp", "transport"):
            assert key in quote_event

    def test_candle_events_carry_quality_and_gap_metadata(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT", "timeframe": "1m"})
        wait_for(lambda: len(stub.handshakes) == 1)
        minute = 60_000
        base = (now_ms() // minute) * minute - 10 * minute
        lines: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT", "timeframe": "1m"},
            headers={"Authorization": "Bearer stream-admin"},
        ) as response:
            for line in response.iter_lines():
                lines.append(line)
                if len(lines) == 1:
                    stub.send_stream(
                        "btcusdt@kline_1m",
                        kline(base + 4 * minute, "100.50", False),
                    )
                    continue
                if '"type": "candle"' in line:
                    break
        import json as _json

        candle_event = _json.loads(lines[-1].removeprefix("data: "))
        assert candle_event["schema_version"] == 2
        assert candle_event["provider"] == "binance"
        # A developing candle is live data; only completed candles are
        # historical - and the complete flag stays explicit.
        assert candle_event["quality"] == "live"
        assert candle_event["complete"] is False
        assert "gap" in candle_event


class TestSubscriberRobustness:
    def test_two_sse_clients_and_one_leaves(self, stream_app):
        # Two subscribers on the same stream: both receive the SAME event;
        # the first leaving never kills the second's feed.
        client, stub, _routes = stream_app
        from moneypulator.api.routes import market_stream as route_module

        route_module._user_stream_counts.clear()
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)

        lines_a: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": "Bearer stream-admin"},
        ) as response_a:
            assert response_a.status_code == 200
            # ONE iterator, resumed later (httpx streams iterate once).
            stream_a = response_a.iter_lines()
            lines_a.append(next(stream_a))  # subscribed event
            with client.stream(
                "GET", "/api/v1/market/stream",
                params={"instrument": "BTCUSDT"},
                headers={"Authorization": "Bearer stream-admin"},
            ) as response_b:
                assert response_b.status_code == 200
                stream_b = response_b.iter_lines()
                lines_b: list[str] = [next(stream_b)]
                stub.send_stream(
                    "btcusdt@bookTicker",
                    book_ticker(1, "100.10", "100.20", now_ms() - 500),
                )
                for line in stream_b:
                    lines_b.append(line)
                    if '"type": "quote"' in line:
                        break
                # client B disconnects HERE (context exit): A still live.
            # After B left, a new event still reaches A.
            stub.send_stream(
                "btcusdt@bookTicker",
                book_ticker(2, "100.11", "100.21", now_ms() - 400),
            )
            for line in stream_a:
                lines_a.append(line)
                if '"update_id": 2' in line:
                    break
        assert '"type": "subscribed"' in lines_a[0]
        assert any('"update_id": 2' in line for line in lines_a)

    def test_event_ordering_is_preserved_per_listener(self, stream_app):
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        lines: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": "Bearer stream-admin"},
        ) as response:
            event_ms = now_ms() - 600
            seen_subscribed = False
            for line in response.iter_lines():
                lines.append(line)
                if not seen_subscribed:
                    seen_subscribed = True  # the subscribed event
                    for uid in (1, 2, 3, 4, 5):
                        stub.send_stream(
                            "btcusdt@bookTicker",
                            book_ticker(uid, f"100.1{uid}", f"100.2{uid}", event_ms + uid),
                        )
                    continue
                if '"update_id": 5' in line:
                    break
        update_ids = []
        for line in lines:
            if line.startswith("data: ") and '"type": "quote"' in line:
                import json as _json

                update_ids.append(_json.loads(line.removeprefix("data: "))["update_id"])
        assert update_ids == [1, 2, 3, 4, 5]

    def test_slow_listener_drops_are_counted_and_surfaced(self, stream_app):
        # A listener that never drains (a slow consumer): its bounded queue
        # drops the OLDEST events and the drop count is surfaced in status -
        # backpressure is never hidden.
        client, _stub, _routes = stream_app
        manager = client.app.state.market_stream
        listener_id, listener_queue = manager.add_listener()
        try:
            # Bound is 2000 (settings default): push 2100 direct notifications.
            for i in range(2100):
                manager._notify({"type": "quote", "n": i})
            status = manager.status()
            assert status["listener_drops"] >= 90
            assert status["listeners"] >= 1
        finally:
            manager.remove_listener(listener_id)
        assert manager.status()["listeners"] == 0  # cleaned up

    def test_revoked_credential_ends_the_stream(self, stream_app):
        # Authentication revocation DURING a stream: the endpoint
        # re-validates the credential at heartbeat cadence and closes.
        client, stub, _routes = stream_app
        from moneypulator.api.routes import market_stream as route_module

        route_module._user_stream_counts.clear()
        route_module.HEARTBEAT_SECONDS_ORIG = route_module.HEARTBEAT_SECONDS
        route_module.HEARTBEAT_SECONDS = 0.3
        app = client.app
        with app.state.session_factory() as db:
            from moneypulator.events.ambient import bind_session

            with bind_session(db):
                user = app.state.security.create_user(
                    db, username="streamuser", role="user"
                )
                key_row, token = app.state.security.create_api_key(
                    db, user_id=user.id, label="stream-key"
                )
            db.commit()
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)

        received: list[str] = []
        with client.stream(
            "GET", "/api/v1/market/stream",
            params={"instrument": "BTCUSDT"},
            headers={"Authorization": f"Bearer {token}"},
        ) as response:
            assert response.status_code == 200
            stream_lines = response.iter_lines()
            received.append(next(stream_lines))
            # Revoke the credential while the stream is open.
            with app.state.session_factory() as db:
                from moneypulator.events.ambient import bind_session

                with bind_session(db):
                    app.state.security.revoke_api_key(
                        db, key_id=key_row.key_id, actor_user_id=user.id
                    )
                db.commit()
            # The stream must end on its own within a few re-auth cycles.
            for line in stream_lines:
                received.append(line)
        assert len(received) >= 1  # the subscribed event arrived
        route_module.HEARTBEAT_SECONDS = route_module.HEARTBEAT_SECONDS_ORIG
        # The listener is cleaned up after the revocation close.
        assert wait_for(lambda: not client.app.state.market_stream._listeners)


class TestReconnectStormControl:
    def test_unreachable_server_reconnect_attempts_are_bounded(self, tmp_path):
        # Storm control: with the server unreachable, reconnect attempts
        # follow the capped exponential backoff (0.5s, 1s, 2s...), so a few
        # seconds produce only a handful of attempts - no tight retry loop.
        stub = StubStreamServer()
        stub.stop()  # close the port: nothing listens
        try:
            manager = BinanceStreamManager(
                rest_provider=None,
                stream_base=stub.url,
                stale_seconds=90.0,
                queue_bound=100,
                session_factory=None,
                bus=None,
            )
            manager.subscribe("BTCUSDT", None)
            time.sleep(2.5)
            status = manager.status()
            assert status["connect_attempts"] <= 5, status["connect_attempts"]
            assert status["connected"] is False
            assert status["last_error"] is not None
            assert status["running"] is True  # keeps trying, politely
            manager.stop()
        finally:
            stub.stop()

    def test_provider_outage_is_reported_never_faked(self, stream_app):
        # The upstream socket dies: honest disconnected state, no fabricated
        # data (message count unchanged), and a scheduled reconnect.
        client, stub, _routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT"})
        wait_for(lambda: len(stub.handshakes) == 1)
        event_ms = now_ms() - 500
        stub.send_stream("btcusdt@bookTicker",
                         book_ticker(1, "100.10", "100.20", event_ms))
        assert wait_for(lambda: manager_status(client)["messages"] == 1)
        stub.stop()  # outage: the server itself dies
        dropped = wait_for(
            lambda: manager_status(client)["connected"] is False, timeout=8.0
        )
        assert dropped
        status = manager_status(client)
        assert status["transport"] == "disconnected"
        assert status["messages"] == 1  # exactly what really arrived
        assert status["running"] is True  # reconnect scheduled with backoff


class TestRateLimitedBackfill:
    def test_rate_limited_backfill_is_surfaced(self, stream_app):
        # A kline gap whose REST backfill hits a provider rate limit (429):
        # surfaced in last_error, the manager keeps running, nothing is
        # fabricated for the missing candles.
        client, stub, routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT", "timeframe": "1m"})
        wait_for(lambda: len(stub.handshakes) == 1)
        minute = 60_000
        base = (now_ms() // minute) * minute - 10 * minute
        stub.send_stream("btcusdt@kline_1m", kline(base, "100.00", True))
        assert wait_for(lambda: len(_observations(client)) == 1)
        routes["/api/v3/klines"] = (
            429, {"code": 429, "msg": "too many requests"}, None,
        )
        stub.send_stream("btcusdt@kline_1m",
                         kline(base + 3 * minute, "101.00", True))
        surfaced = wait_for(
            lambda: "backfill failed" in (manager_status(client)["last_error"] or "")
        )
        assert surfaced
        status = manager_status(client)
        assert status["running"] is True
        assert status["sequence_gaps"] == 1
        # The streamed candles persisted; the gap was NOT fabricated.
        assert len(_observations(client)) == 2


class TestSubscriptionModel:
    """Conclusive R7 answer (MORGÆN, Mission 07): quote (bookTicker)
    events do NOT fan out on timeframe-subscribed streams — the socket
    subscribes to exactly one stream. Locked at the protocol level."""

    def test_quote_events_do_not_fan_out_on_timeframe_streams(self, stream_app):
        client, stub, _rest = stream_app

        # 1. The endpoint subscribes with timeframe=1m.
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT", "timeframe": "1m"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        # Protocol evidence: the socket URL requests ONLY kline_1m.
        assert "btcusdt@kline_1m" in stub.handshakes[0]
        assert "bookTicker" not in stub.handshakes[0]

        # 2. A bookTicker frame arriving on the socket is NOT routed to
        # listeners (no subscription state exists for it); a kline frame
        # IS routed.
        manager = client.app.state.market_stream
        listener_id, listener_queue = manager.add_listener()
        try:
            event_ms = now_ms() - 500
            stub.send_stream("btcusdt@bookTicker",
                             book_ticker(1, "100.10", "100.20", event_ms))
            time.sleep(0.3)
            with contextlib.suppress(queue.Empty):
                unexpected = listener_queue.get_nowait()
                raise AssertionError(
                    f"quote event fanned out on a timeframe stream: {unexpected}"
                )
            minute = 60_000
            base = (now_ms() // minute) * minute - 10 * minute
            stub.send_stream("btcusdt@kline_1m", kline(base, "100.00", True))
            received = wait_for(lambda: _drain_one(listener_queue))
            assert received is not None
            assert received["type"] == "candle"
        finally:
            manager.remove_listener(listener_id)

    def test_quote_stream_subscribes_bookTicker_only(self, stream_app):
        client, stub, _rest = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                   {"instrument": "BTCUSDT"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        # No timeframe => bookTicker only; no kline stream is requested.
        assert "btcusdt@bookTicker" in stub.handshakes[0]
        assert "kline" not in stub.handshakes[0]


def _drain_one(listener_queue) -> dict | None:
    try:
        return listener_queue.get_nowait()
    except queue.Empty:
        return None


class TestBackfillNeverRefansOut:
    """Contract §7: REST-recovered candles persist as HISTORICAL data and
    are NEVER re-fanned out as live SSE events."""

    def test_backfilled_candles_are_persisted_not_broadcast(self, stream_app):
        client, stub, routes = stream_app
        invoke_ok(client, "stream-admin", "market.stream.subscribe",
                  {"instrument": "BTCUSDT", "timeframe": "1m"})
        assert wait_for(lambda: len(stub.handshakes) == 1)
        minute = 60_000
        base = (now_ms() // minute) * minute - 10 * minute
        # Candle at T, then T+3m: two intervals missing in between.
        stub.send_stream("btcusdt@kline_1m", kline(base, "100.00", True))
        assert wait_for(lambda: len(_observations(client)) == 1)
        routes["/api/v3/klines"] = (
            200,
            [
                [base, "100.00", "101.00", "99.00", "100.00", "10.0",
                 0, "1", "1", "1", "1", "0"],
                [base + minute, "100.00", "101.50", "99.50", "100.50", "11.0",
                 0, "1", "1", "1", "1", "0"],
            ],
        )
        # An SSE listener is open BEFORE the gap+backfill happens.
        manager = client.app.state.market_stream
        listener_id, listener_queue = manager.add_listener()
        seen_events: list[dict] = []
        try:
            stub.send_stream("btcusdt@kline_1m",
                             kline(base + 3 * minute, "101.00", True))
            # The backfilled rows must land in persistence with HISTORICAL
            # provenance...
            assert wait_for(lambda: any(
                (r.payload or {}).get("transport") == "rest_backfill_after_gap"
                for r in _observations(client)
            ))
            time.sleep(0.3)
            # ...but NO backfill event may reach the listener: the only
            # fanned-out event is the genuinely-streamed kline.
            while True:
                try:
                    seen_events.append(listener_queue.get_nowait())
                except Exception:
                    break
            transports = [e.get("transport") for e in seen_events]
            assert "rest_backfill_after_gap" not in transports
            assert all(e["type"] == "candle" for e in seen_events)
            for event in seen_events:
                assert event["transport"] == "websocket"
        finally:
            manager.remove_listener(listener_id)
