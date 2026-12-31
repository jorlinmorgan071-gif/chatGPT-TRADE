"""Minimal, dependency-free RFC 6455 WebSocket framing + client.

Only what the market-stream use needs: text frames, ping/pong, close,
client-side masking (mandatory client->server), length extensions
126/127. No fragmentation support (Binance market streams never
fragment; a fragmentation opcode raises - honest failure, not guessing).

Verified against the real Binance stream endpoint (wss://stream.binance.com:9443).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import socket
import ssl
import struct
import threading
from collections.abc import Callable

OP_CONT = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA

_READ_CHUNK = 65536


class WebSocketError(Exception):
    """Protocol violation or transport failure (mapped upstream)."""


def encode_frame(opcode: int, payload: bytes, *, mask: bool) -> bytes:
    """One masked/unmasked frame (single FIN frame, no fragmentation)."""
    header = bytes([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header += bytes([0x80 | length]) if mask else bytes([length])
    elif length < 65536:
        header += (bytes([0x80 | 126]) if mask else bytes([126])) + struct.pack(">H", length)
    else:
        header += (bytes([0x80 | 127]) if mask else bytes([127])) + struct.pack(">Q", length)
    if mask:
        key = os.urandom(4)
        masked = bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))
        return header + key + masked
    return header + payload


def read_exact(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise WebSocketError("connection closed mid-frame")
        data += chunk
    return data


def read_frame(sock: socket.socket) -> tuple[int, bool, bytes]:
    """Read one frame -> (opcode, fin, payload). Handles client masking."""
    first_two = read_exact(sock, 2)
    fin = bool(first_two[0] & 0x80)
    opcode = first_two[0] & 0x0F
    masked = bool(first_two[1] & 0x80)
    length = first_two[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", read_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", read_exact(sock, 8))[0]
    if length > 1 << 22:  # 4 MiB guard - market frames are tiny
        raise WebSocketError(f"oversized frame: {length} bytes")
    payload = read_exact(sock, length) if length else b""
    if masked:
        key = read_exact(sock, 4)
        payload = bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))
    if opcode == OP_CONT:
        raise WebSocketError("fragmented frames are not supported")
    return opcode, fin, payload


class WebSocketClient:
    """One WebSocket connection with a reader thread.

    Callbacks (all optional, called from the reader thread):
    - ``on_text(str)`` for text frames
    - ``on_ping(bytes)`` / ``on_pong(bytes)``
    - ``on_closed(WebSocketError | None)`` when the connection ends
      (error = protocol/transport failure, None = clean close)
    - ``on_activity()`` for EVERY frame received - the liveness signal

    Pings from the server are answered with pongs automatically.
    """

    def __init__(
        self,
        *,
        host: str,
        port: int,
        path: str,
        on_text: Callable[[str], None] | None = None,
        on_ping: Callable[[bytes], None] | None = None,
        on_pong: Callable[[bytes], None] | None = None,
        on_closed: Callable[[WebSocketError | None], None] | None = None,
        on_activity: Callable[[], None] | None = None,
        use_ssl: bool = True,
        handshake_timeout: float = 10.0,
    ) -> None:
        self._host = host
        self._port = port
        self._path = path
        self._on_text = on_text
        self._on_ping = on_ping
        self._on_pong = on_pong
        self._on_closed = on_closed
        #: Liveness hook: called for EVERY frame received (ping/pong/close
        #: included). A connection kept alive by server pings alone is NOT
        #: stale - only true silence is.
        self._on_activity = on_activity
        self._use_ssl = use_ssl
        self._handshake_timeout = handshake_timeout
        self._sock: socket.socket | None = None
        self._reader: threading.Thread | None = None
        self._closed = threading.Event()

    # ------------------------------------------------------------------ #

    def connect(self) -> None:
        """Open the socket, perform the RFC 6455 handshake, start reading."""
        key = base64.b64encode(os.urandom(16)).decode()
        raw = socket.create_connection((self._host, self._port), timeout=self._handshake_timeout)
        sock: socket.socket = raw
        if self._use_ssl:
            sock = ssl.create_default_context().wrap_socket(
                raw, server_hostname=self._host
            )
        sock.settimeout(None)
        request = (
            f"GET {self._path} HTTP/1.1\r\n"
            f"Host: {self._host}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "\r\n"
        )
        sock.sendall(request.encode())
        response = b""
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                raise WebSocketError("connection closed during handshake")
            response += chunk
        status_line = response.split(b"\r\n")[0]
        if b" 101 " not in status_line:
            raise WebSocketError(f"handshake rejected: {status_line.decode(errors='replace')}")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        headers = {
            line.split(b":", 1)[0].strip().lower().decode(): line.split(b":", 1)[1].strip().decode()
            for line in response.split(b"\r\n\r\n")[0].split(b"\r\n")[1:]
            if b":" in line
        }
        if headers.get("sec-websocket-accept") != expected_accept:
            raise WebSocketError("handshake accept key mismatch")
        self._sock = sock
        self._closed.clear()
        self._reader = threading.Thread(
            target=self._read_loop, name=f"ws-reader-{self._host}", daemon=True
        )
        self._reader.start()

    def send_text(self, text: str) -> None:
        """Send a text frame (client frames are masked)."""
        self._send_frame(OP_TEXT, text.encode())

    def send_pong(self, payload: bytes) -> None:
        self._send_frame(OP_PONG, payload)

    def close(self) -> None:
        """Send a close frame (best effort) and mark closed."""
        if self._sock is None:
            return
        with contextlib.suppress(OSError):
            self._send_frame(OP_CLOSE, b"")
        self._shutdown()

    @property
    def is_closed(self) -> bool:
        return self._closed.is_set()

    # ------------------------------------------------------------------ #

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        sock = self._sock
        if sock is None:
            raise WebSocketError("not connected")
        sock.sendall(encode_frame(opcode, payload, mask=True))

    def _read_loop(self) -> None:
        error: WebSocketError | None = None
        try:
            sock = self._sock
            assert sock is not None
            while not self._closed.is_set():
                opcode, _fin, payload = read_frame(sock)
                if self._on_activity:
                    self._on_activity()
                if opcode == OP_TEXT:
                    if self._on_text:
                        self._on_text(payload.decode("utf-8"))
                elif opcode == OP_PING:
                    # Best-effort pong: if the send side is already gone the
                    # NEXT read fails honestly anyway - a lost pong during
                    # teardown is not an error worth reporting.
                    with contextlib.suppress(OSError, WebSocketError):
                        self._send_frame(OP_PONG, payload)
                    if self._on_ping:
                        self._on_ping(payload)
                elif opcode == OP_PONG:
                    if self._on_pong:
                        self._on_pong(payload)
                elif opcode == OP_CLOSE:
                    # Echo the close best-effort (RFC 6455 close handshake).
                    with contextlib.suppress(OSError, WebSocketError):
                        self._send_frame(OP_CLOSE, b"")
                    break
        except (OSError, WebSocketError) as exc:
            error = WebSocketError(str(exc)) if not isinstance(exc, WebSocketError) else exc
        finally:
            self._closed.set()
            if self._on_closed:
                self._on_closed(error)
            self._teardown_socket()

    def _teardown_socket(self) -> None:
        sock = self._sock
        self._sock = None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()

    def _shutdown(self) -> None:
        self._closed.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()
