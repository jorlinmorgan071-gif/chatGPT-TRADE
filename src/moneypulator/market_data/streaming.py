"""Binance WebSocket stream manager: genuine streaming market data.

The ONLY streaming transport in the platform. Binance's documented public
streams (wss://stream.binance.com:9443 — keyless, read-only market data)
are consumed over a combined-stream socket; normalized observations are
persisted (idempotently, like the REST tools, with websocket/backfill
provenance) and fanned out to listeners (in-process subscribers and the
SSE endpoint for web/Android clients).

Reliability contract (all tested against a local stub server):
- automatic reconnect with capped exponential backoff + RESUBSCRIPTION;
- server pings answered (RFC 6455 heartbeat); a socket silent past the
  stale timeout is force-reconnected;
- BOUND queues between the reader and both the persister and every
  listener: overflow drops the OLDEST events and counts them
  (backpressure is surfaced, never hidden);
- sequence-gap detection: bookTicker `u` update ids and kline interval
  continuity are tracked; kline gaps trigger an honest REST backfill of
  the missing intervals (provenance `rest_backfill_after_gap`);
- developing candles are fanned out (labelled complete=false) but never
  persisted as closed bars;
- streaming is only claimed for Binance; every other surface keeps the
  "polling (not a stream)" label.

No order can be placed through this module: it is market data only.
"""

from __future__ import annotations

import contextlib
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ..common import utcnow
from ..events.contracts import EventName
from .contracts import Candle, CandleSeries, DataQuality, Quote, Timeframe
from .persistence import persist_candles, persist_quote
from .ws import WebSocketClient, WebSocketError

DEFAULT_STREAM_BASE = "wss://stream.binance.com:9443"

_BACKOFF_BASE = 0.5
_BACKOFF_CAP = 30.0


def _event_time_ms_to_naive_utc(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=UTC).replace(tzinfo=None)


def _interval_to_timeframe(interval: str) -> Timeframe:
    mapping = {
        "1m": Timeframe.M1, "5m": Timeframe.M5, "15m": Timeframe.M15,
        "30m": Timeframe.M30, "1h": Timeframe.H1, "4h": Timeframe.H4,
        "1d": Timeframe.D1, "1w": Timeframe.W1,
    }
    if interval not in mapping:
        raise WebSocketError(f"unsupported stream interval {interval!r}")
    return mapping[interval]


@dataclass
class _SubscriptionState:
    instrument: str
    timeframe: Timeframe | None
    last_update_id: int | None = None
    last_kline_open_ms: int | None = None
    messages: int = 0
    #: Active holders of this stream (reference counting): every subscribe()
    #: call holds one reference; the stream is only torn down when the last
    #: holder releases it. Without this, one SSE client disconnecting would
    #: kill the data flow of every other client on the same stream.
    holders: int = 1

    def view(self) -> dict[str, Any]:
        return {
            "instrument": self.instrument,
            "timeframe": self.timeframe.value if self.timeframe else None,
            "stream": _stream_name(self.instrument, self.timeframe),
            "messages": self.messages,
            "holders": self.holders,
            "transport": "websocket",
        }


@dataclass
class StreamHealth:
    """Honest manager status - never claims more than reality."""

    running: bool = False
    connected: bool = False
    connect_attempts: int = 0
    reconnects: int = 0
    last_connected_at: str | None = None
    last_message_at: str | None = None
    last_error: str | None = None
    messages: int = 0
    quotes_persisted: int = 0
    candles_persisted: int = 0
    sequence_gaps: int = 0
    backfills: int = 0
    dropped_events: int = 0
    listeners: int = 0
    listener_drops: int = 0
    subscriptions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "connected": self.connected,
            "transport": "websocket" if self.connected else "disconnected",
            "connect_attempts": self.connect_attempts,
            "reconnects": self.reconnects,
            "last_connected_at": self.last_connected_at,
            "last_message_at": self.last_message_at,
            "last_error": self.last_error,
            "messages": self.messages,
            "quotes_persisted": self.quotes_persisted,
            "candles_persisted": self.candles_persisted,
            "sequence_gaps": self.sequence_gaps,
            "backfills": self.backfills,
            "dropped_events": self.dropped_events,  # backpressure, surfaced
            "listeners": self.listeners,
            "listener_drops": self.listener_drops,  # slow consumers, surfaced
            "subscriptions": self.subscriptions,
        }


def _stream_name(instrument: str, timeframe: Timeframe | None) -> str:
    symbol = instrument.lower()
    if timeframe is None:
        return f"{symbol}@bookTicker"
    return f"{symbol}@kline_{timeframe.value}"


def _bounded_put(target: queue.Queue, item: Any, counter: list[int]) -> None:
    """Bounded enqueue: overflow drops the OLDEST item and counts it."""
    while True:
        try:
            target.put_nowait(item)
            return
        except queue.Full:
            try:
                target.get_nowait()
                counter[0] += 1
            except queue.Empty:
                continue


class BinanceStreamManager:
    """Owns one combined-stream socket, the persistence worker and the
    listener fan-out."""

    def __init__(
        self,
        *,
        rest_provider: Any,
        stream_base: str = DEFAULT_STREAM_BASE,
        stale_seconds: float = 90.0,
        queue_bound: int = 2000,
        session_factory: Any = None,
        bus: Any = None,
    ) -> None:
        self._rest = rest_provider  # BinanceProvider for gap backfill
        raw_base = stream_base or DEFAULT_STREAM_BASE
        self._use_ssl = raw_base.startswith("wss://") or "://" not in raw_base
        base = raw_base.removeprefix("wss://").removeprefix("ws://")
        hostport, _, path_prefix = base.partition("/")
        host, _, port_text = hostport.partition(":")
        self._host = host
        self._port = int(port_text) if port_text else 443
        self._path_prefix = f"/{path_prefix}" if path_prefix else ""
        self._stale_seconds = stale_seconds
        self._queue_bound = queue_bound
        self._session_factory = session_factory
        self._bus = bus
        self._lock = threading.RLock()
        self._subscriptions: dict[str, _SubscriptionState] = {}
        self._client: WebSocketClient | None = None
        self._queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(
            maxsize=queue_bound
        )
        self._listeners: dict[int, queue.Queue] = {}
        self._listener_drops: dict[int, list[int]] = {}
        self._listener_seq = 0
        self._persister: threading.Thread | None = None
        self._watchdog: threading.Thread | None = None
        self._stop = threading.Event()
        self._dropped = [0]
        self._last_message_monotonic: float | None = None
        #: True while a reconnect timer is pending - prevents the watchdog
        #: and a reader-thread on_closed() from DOUBLE-scheduling reconnects
        #: for the same lost socket (which would stack duplicate sockets).
        self._reconnect_pending = False
        self.health = StreamHealth()

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    def start(self) -> None:
        with self._lock:
            if self.health.running:
                return
            self.health.running = True
            self._stop.clear()
            self._reconnect_pending = False
            self._persister = threading.Thread(
                target=self._persist_loop, name="stream-persister", daemon=True
            )
            self._watchdog = threading.Thread(
                target=self._watchdog_loop, name="stream-watchdog", daemon=True
            )
            self._persister.start()
            self._watchdog.start()
            self._connect_locked()

    def stop(self) -> None:
        with self._lock:
            self.health.running = False
            self._stop.set()
            client, self._client = self._client, None
        if client is not None:
            client.close()
        for worker in (self._persister, self._watchdog):
            if worker is not None and worker.is_alive():
                worker.join(timeout=2.0)
        self._persister = None
        self._watchdog = None
        with self._lock:
            self.health.connected = False

    # ------------------------------------------------------------------ #
    # Subscriptions and listeners
    # ------------------------------------------------------------------ #

    def subscribe(self, instrument: str, timeframe: Timeframe | None) -> dict[str, Any]:
        """Subscribe to bookTicker (timeframe=None) or kline updates.

        Each call holds one reference to the stream (see _SubscriptionState).
        """
        stream_name = _stream_name(instrument, timeframe)
        with self._lock:
            state = self._subscriptions.get(stream_name)
            if state is not None:
                state.holders += 1
                view = state.view()
                view["already_subscribed"] = True
                return view
            state = _SubscriptionState(
                instrument=instrument.upper(), timeframe=timeframe
            )
            self._subscriptions[stream_name] = state
            was_connected = self.health.connected
        if was_connected:
            self._send_subscribe([stream_name])
        self.start()
        view = state.view()
        view["already_subscribed"] = False
        return view

    def unsubscribe(self, instrument: str, timeframe: Timeframe | None) -> dict[str, Any]:
        """Release one held reference to a stream; the stream (and the
        manager) is only torn down when the last holder leaves."""
        stream_name = _stream_name(instrument, timeframe)
        with self._lock:
            state = self._subscriptions.get(stream_name)
            if state is None:
                return {"removed": False, "reason": "no such subscription"}
            state.holders -= 1
            if state.holders > 0:
                view = state.view()
                view["removed"] = True
                view["holders_remaining"] = state.holders
                return view
            self._subscriptions.pop(stream_name, None)
            remaining = list(self._subscriptions)
        view = state.view()
        view["removed"] = True
        if remaining:
            self._send_unsubscribe([stream_name])
        else:
            self.stop()  # nothing left: an honest idle manager is stopped
        return view

    def add_listener(self) -> tuple[int, queue.Queue]:
        """Register a fan-out listener (SSE endpoint / in-process client)."""
        with self._lock:
            self._listener_seq += 1
            listener_id = self._listener_seq
            listener_queue: queue.Queue = queue.Queue(maxsize=self._queue_bound)
            self._listeners[listener_id] = listener_queue
            self._listener_drops[listener_id] = [0]
        return listener_id, listener_queue

    def remove_listener(self, listener_id: int) -> int:
        with self._lock:
            self._listeners.pop(listener_id, None)
            drops = self._listener_drops.pop(listener_id, [0])[0]
        return drops

    def listener_drops(self, listener_id: int) -> int:
        with self._lock:
            return self._listener_drops.get(listener_id, [0])[0]

    def status(self) -> dict[str, Any]:
        with self._lock:
            self.health.subscriptions = [
                state.view() for state in self._subscriptions.values()
            ]
            self.health.listeners = len(self._listeners)
            self.health.listener_drops = sum(
                drops[0] for drops in self._listener_drops.values()
            )
            return self.health.to_dict()

    # ------------------------------------------------------------------ #
    # Connection management
    # ------------------------------------------------------------------ #

    def _connect_locked(self) -> None:
        streams = "/".join(sorted(self._subscriptions)) or "btcusdt@bookTicker"
        path = f"{self._path_prefix}/stream?streams={streams}"
        self.health.connect_attempts += 1

        client = WebSocketClient(
            host=self._host,
            port=self._port,
            path=path,
            on_text=self._on_text,
            on_closed=self._on_closed,
            on_activity=self._on_activity,
            use_ssl=self._use_ssl,
        )
        try:
            client.connect()
        except (OSError, WebSocketError) as exc:
            self.health.connected = False
            self.health.last_error = str(exc)
            self._schedule_reconnect()
            return
        self._client = client
        self._last_message_monotonic = time.monotonic()
        self.health.connected = True
        self.health.last_connected_at = utcnow().isoformat(timespec="seconds")

    def _on_closed(self, error: WebSocketError | None) -> None:
        with self._lock:
            self.health.connected = False
            if error is not None:
                self.health.last_error = str(error)
        if not self._stop.is_set():
            self._schedule_reconnect()

    def _reconnect(self) -> None:
        with self._lock:
            if not self.health.running:
                return
            self._reconnect_pending = False
            self.health.reconnects += 1
            self._connect_locked()

    def _schedule_reconnect(self) -> None:
        with self._lock:
            if not self.health.running or self._reconnect_pending:
                return  # already stopping or already scheduled
            self._reconnect_pending = True
            attempt = max(1, self.health.reconnects + 1)
        delay = min(_BACKOFF_BASE * (2 ** (attempt - 1)), _BACKOFF_CAP)
        threading.Timer(delay, self._reconnect).start()

    def _on_activity(self) -> None:
        """Any frame (ping/pong/close/text) proves the socket is alive."""
        self._last_message_monotonic = time.monotonic()

    def _send_subscribe(self, names: list[str]) -> None:
        self._send_control(
            {"method": "SUBSCRIBE", "params": names, "id": _control_id()}
        )

    def _send_unsubscribe(self, names: list[str]) -> None:
        self._send_control(
            {"method": "UNSUBSCRIBE", "params": names, "id": _control_id()}
        )

    def _send_control(self, message: dict[str, Any]) -> None:
        client = self._client
        if client is None or client.is_closed:
            return  # lost to a disconnect: streams re-requested on reconnect
        with contextlib.suppress(OSError, WebSocketError):
            client.send_text(json.dumps(message))

    def _watchdog_loop(self) -> None:
        while not self._stop.wait(timeout=max(1.0, min(self._stale_seconds / 3, 10.0))):
            if not self.health.running:
                return
            last = self._last_message_monotonic
            if (
                self.health.connected
                and last is not None
                and (time.monotonic() - last) > self._stale_seconds
            ):
                # Silent socket: force reconnect (honest staleness, no fake
                # data). "Silent" means NO frames at all - pings count as
                # liveness (see _on_activity).
                with self._lock:
                    self.health.last_error = (
                        f"no frames for {self._stale_seconds:g}s; stale timeout"
                    )
                    client, self._client = self._client, None
                    self.health.connected = False
                if client is not None:
                    client.close()
                self._schedule_reconnect()

    # ------------------------------------------------------------------ #
    # Event ingestion
    # ------------------------------------------------------------------ #

    def _on_text(self, text: str) -> None:
        self._last_message_monotonic = time.monotonic()
        self.health.messages += 1
        self.health.last_message_at = utcnow().isoformat(timespec="seconds")
        try:
            message = json.loads(text)
        except ValueError:
            self.health.last_error = "malformed stream message (invalid JSON)"
            return
        if not isinstance(message, dict) or "stream" not in message:
            return  # control acks: nothing to ingest
        stream = str(message["stream"])
        data = message.get("data")
        if not isinstance(data, dict):
            return
        with self._lock:
            state = self._subscriptions.get(stream)
        if state is None:
            return  # post-unsubscribe race: drop, never fabricate
        if stream.endswith("@bookTicker"):
            self._ingest_quote(state, data)
        elif "@kline_" in stream:
            self._ingest_kline(state, data)

    def _notify(self, payload: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners.items())
        for listener_id, listener_queue in listeners:
            _bounded_put(listener_queue, payload, self._listener_drops[listener_id])

    def _ingest_quote(self, state: _SubscriptionState, data: dict[str, Any]) -> None:
        try:
            update_id = int(data["u"])
            bid = float(data["b"])
            ask = float(data["a"])
            event_ms = int(data.get("E") or 0) or update_id
            instrument = str(data.get("s", state.instrument))
        except (KeyError, TypeError, ValueError):
            self.health.last_error = "malformed bookTicker payload"
            return
        gap = False
        if state.last_update_id is not None:
            if update_id <= state.last_update_id:
                return  # late/duplicate update id: drop
            if update_id != state.last_update_id + 1:
                # Skipped update ids: counted (the book self-heals on the
                # next tick; a missed top-of-book tick is not a REST-back-
                # fillable hole - the book has moved).
                self.health.sequence_gaps += 1
                gap = True
        state.last_update_id = update_id
        state.messages += 1
        timestamp = _event_time_ms_to_naive_utc(event_ms)
        self._enqueue(
            ("quote", {"instrument": instrument, "bid": bid, "ask": ask,
                       "timestamp": timestamp}),
        )
        # SSE schema v2: provider, source quality, sequence/gap metadata and
        # a stale flag - consumers can judge data fitness per event.
        age_seconds = max(0.0, (utcnow() - timestamp).total_seconds())
        self._notify({
            "type": "quote", "instrument": instrument,
            "bid": bid, "ask": ask,
            "timestamp": timestamp.isoformat(), "transport": "websocket",
            "schema_version": 2,
            "provider": "binance",
            "quality": "live",
            "update_id": update_id,
            "gap": gap,
            "stale": age_seconds > self._stale_seconds,
            "age_seconds": round(age_seconds, 3),
        })

    def _ingest_kline(self, state: _SubscriptionState, data: dict[str, Any]) -> None:
        kline = data.get("k")
        if not isinstance(kline, dict):
            self.health.last_error = "malformed kline payload"
            return
        try:
            open_ms = int(kline["t"])
            interval = str(kline["i"])
            candle = Candle(
                opened_at=_event_time_ms_to_naive_utc(open_ms),
                open=float(kline["o"]),
                high=float(kline["h"]),
                low=float(kline["l"]),
                close=float(kline["c"]),
                volume=float(kline.get("v", 0.0)),
                complete=bool(kline["x"]),
            )
        except (KeyError, TypeError, ValueError):
            self.health.last_error = "malformed kline fields"
            return
        state.messages += 1
        gap = False
        if state.last_kline_open_ms is not None and open_ms > state.last_kline_open_ms:
            try:
                timeframe = _interval_to_timeframe(interval)
            except WebSocketError:
                self.health.last_error = f"unknown stream interval {interval!r}"
                return
            skipped = (open_ms - state.last_kline_open_ms) // (timeframe.seconds * 1000)
            if skipped > 1:
                self.health.sequence_gaps += 1
                gap = True
                self._backfill_gap(state, state.last_kline_open_ms, open_ms, timeframe)
        state.last_kline_open_ms = open_ms
        # Developing candles fan out (labelled) but persist only when closed.
        self._enqueue(("kline", {"state": state, "candle": candle,
                                  "interval": interval}))
        # SSE schema v2: provider + source quality (a developing candle is
        # live data; only completed candles are historical) + gap metadata.
        self._notify({
            "type": "candle", "instrument": state.instrument,
            "timeframe": interval,
            "opened_at": candle.opened_at.isoformat(),
            "open": candle.open, "high": candle.high, "low": candle.low,
            "close": candle.close, "volume": candle.volume,
            "complete": candle.complete,  # the developing candle is explicit
            "transport": "websocket",
            "schema_version": 2,
            "provider": "binance",
            "quality": "historical" if candle.complete else "live",
            "gap": gap,
        })

    def _backfill_gap(
        self, state: _SubscriptionState, from_ms: int, to_ms: int, timeframe: Timeframe
    ) -> None:
        """REST backfill of missed kline intervals, with provenance."""
        try:
            missed = (to_ms - from_ms) // (timeframe.seconds * 1000)
            limit = max(1, min(int(missed), 500))
            series = self._rest.fetch_candles(state.instrument, timeframe, limit)
        except Exception as exc:  # noqa: BLE001 - backfill failure is surfaced
            self.health.last_error = f"gap backfill failed: {exc}"
            return
        self.health.backfills += 1
        self._enqueue(("backfill", {"state": state, "series": series}))

    def _enqueue(self, event: tuple[str, dict[str, Any]]) -> None:
        _bounded_put(self._queue, event, self._dropped)
        self.health.dropped_events = self._dropped[0]

    # ------------------------------------------------------------------ #
    # Persistence worker
    # ------------------------------------------------------------------ #

    def _persist_loop(self) -> None:
        while not self._stop.is_set():
            try:
                kind, payload = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self._persist_event(kind, payload)
            except Exception as exc:  # noqa: BLE001 - never kill the worker
                self.health.last_error = f"persist failed: {exc}"

    def _persist_event(self, kind: str, payload: dict[str, Any]) -> None:
        if self._session_factory is None:
            return
        with self._session_factory() as session:
            from ..events.ambient import bind_session

            with bind_session(session):
                if kind == "quote":
                    from .contracts import validate_quote

                    quote = Quote(
                        instrument=payload["instrument"],
                        bid=payload["bid"],
                        ask=payload["ask"],
                        timestamp=payload["timestamp"],
                        provider="binance",
                        quality=DataQuality.LIVE,
                    )
                    validate_quote(quote)
                    if persist_quote(session, quote, transport="websocket"):
                        self.health.quotes_persisted += 1
                    self._emit({
                        "kind": "quote", "instrument": quote.instrument,
                        "observed_at": quote.timestamp.isoformat(),
                    })
                elif kind == "kline":
                    state: _SubscriptionState = payload["state"]
                    candle: Candle = payload["candle"]
                    if candle.complete:
                        series = CandleSeries(
                            instrument=state.instrument,
                            timeframe=_interval_to_timeframe(payload["interval"]),
                            provider="binance",
                            quality=DataQuality.HISTORICAL,
                            candles=[candle],
                        )
                        inserted, _skipped = persist_candles(
                            session, series, transport="websocket"
                        )
                        if inserted:
                            self.health.candles_persisted += 1
                        self._emit({
                            "kind": "candle", "instrument": state.instrument,
                            "opened_at": candle.opened_at.isoformat(),
                            "complete": True,
                        })
                elif kind == "backfill":
                    state = payload["state"]
                    backfill_series: CandleSeries = payload["series"]
                    inserted, _skipped = persist_candles(
                        session, backfill_series, transport="rest_backfill_after_gap"
                    )
                    if inserted:
                        self.health.candles_persisted += inserted
                    self._emit({
                        "kind": "backfill", "instrument": state.instrument,
                        "inserted": inserted,
                        "provenance": "rest_backfill_after_gap",
                    })
                session.commit()

    def _emit(self, payload: dict[str, Any]) -> None:
        if self._bus is None:
            return
        self._bus.publish_new(
            EventName.MARKET_DATA_UPDATED,
            producer="stream-manager",
            payload={"transport": "websocket", "streaming": True, **payload},
        )


def _control_id() -> int:
    return int(time.time() * 1000) % 1_000_000
