"""Binance spot public market-data provider.

Genuine integration with Binance's documented public REST API. Only keyless
PUBLIC market-data endpoints are used (``/api/v3/time``,
``/api/v3/ticker/bookTicker``, ``/api/v3/klines``): no account endpoints, no
trading endpoints, no credentials. Terms and limits:
https://developers.binance.com/docs/binance-spot-api-docs

Transport honesty: this adapter polls REST endpoints on demand. Polling is
NOT streaming — the platform never presents it as one.

Clock assumptions: Binance timestamps are epoch milliseconds in UTC. They
are converted to naive-UTC platform datetimes at this boundary. The quote
timestamp is the provider's server time sampled immediately before the
book snapshot, so it is provider-truthful (never the local clock).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime

from ..errors import InvalidInputError
from .contracts import Candle, CandleSeries, DataQuality, Quote, Timeframe
from .provider import (
    MarketDataProvider,
    ProviderFailureError,
    ProviderRateLimitedError,
)

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{5,20}$")
_KLINE_MAX_LIMIT = 1000


def _ms_to_naive_utc(ms: int | float) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=UTC).replace(tzinfo=None)


class BinanceProvider(MarketDataProvider):
    """Keyless public spot market data (quotes, OHLCV klines, server time)."""

    name = "binance"
    requires_api_key = False
    supports_quotes = True
    supports_candles = True
    # THIS ADAPTER is REST polling (never advertised as a stream). The
    # platform's genuine stream layer for binance is the separate
    # BinanceStreamManager (WebSocket; see market_data/streaming.py) —
    # surfaced via capability.stream_layer, so the adapter stays honest
    # while the stream layer is claimed exactly where it exists.
    supports_streaming = False
    supported_timeframes = frozenset(Timeframe)
    max_quote_age_seconds = 30.0
    instrument_hint = "Binance spot symbols like BTCUSDT or EURUSDT"
    provider_docs = "https://developers.binance.com/docs/binance-spot-api-docs"

    DEFAULT_BASE_URL = "https://api.binance.com"

    #: Drift between the provider clock and the platform clock (seconds),
    #: measured on the most recent /api/v3/time call. Positive = provider ahead.
    last_clock_drift_seconds: float | None = None

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        base = self._base_url or self.DEFAULT_BASE_URL
        self._api_base = base.rstrip("/")
        self.last_clock_drift_seconds: float | None = None

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> object:
        """GET path → parsed JSON. Single attempt per call; one silent retry
        is allowed only for connection-level failures (the request never
        reached the provider, so it costs no rate-limit weight). HTTP error
        statuses are never retried."""
        url = self._api_base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for attempt in (1, 2):
            try:
                return self._get_json_once(url)
            except _ConnectionLevelError as exc:
                if attempt == 1:
                    continue
                raise ProviderFailureError(
                    f"connection to provider failed: {exc}", retryable=True
                ) from None
        raise ProviderFailureError("connection to provider failed")  # pragma: no cover

    def _get_json_once(self, url: str) -> object:
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "moneypulator-market-data/1.0 (+public data only)",
            },
        )
        try:
            with urllib.request.urlopen(  # noqa: S310 - fixed https base, no user input in URL
                request, timeout=self._request_timeout
            ) as response:
                status = response.status
                body = response.read()
                headers = response.headers
        except urllib.error.HTTPError as exc:
            status = exc.code
            body = exc.read()
            headers = exc.headers
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise _ConnectionLevelError(str(exc)) from None

        if status == 429 or status == 418:
            retry_after = 5.0
            raw = headers.get("Retry-After") if headers else None
            if raw is not None:
                try:
                    retry_after = float(raw)
                except ValueError:
                    retry_after = 5.0
            raise ProviderRateLimitedError(retry_after)
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderFailureError(
                f"malformed provider response (invalid JSON: {exc})"
            ) from None
        if status >= 500:
            raise ProviderFailureError(
                f"provider server error: HTTP {status}", retryable=True
            )
        if status >= 400:
            # Binance errors carry {"code": ..., "msg": ...}; map what is
            # genuinely caller-input (unknown symbol) to validation, the
            # rest to honest provider failure.
            code = payload.get("code") if isinstance(payload, dict) else None
            msg = payload.get("msg") if isinstance(payload, dict) else ""
            if code == -1121:
                raise InvalidInputError(f"unknown symbol for provider binance: {msg}")
            raise ProviderFailureError(
                f"provider rejected request: HTTP {status} code={code} msg={msg}"
            )
        return payload

    def _validate_symbol(self, instrument: str) -> str:
        symbol = instrument.strip().upper()
        if not _SYMBOL_RE.match(symbol):
            raise InvalidInputError(
                f"invalid Binance symbol {instrument!r} (expected e.g. BTCUSDT)"
            )
        return symbol

    def fetch_server_time(self) -> datetime:
        payload = self._get_json("/api/v3/time")
        if not isinstance(payload, dict) or "serverTime" not in payload:
            raise ProviderFailureError("malformed server-time payload from provider")
        return _ms_to_naive_utc(payload["serverTime"])

    def fetch_quote(self, instrument: str) -> Quote:
        symbol = self._validate_symbol(instrument)
        server_time = self.fetch_server_time()
        book = self._get_json("/api/v3/ticker/bookTicker", params={"symbol": symbol})
        if not isinstance(book, dict):
            raise ProviderFailureError("malformed bookTicker payload from provider")
        try:
            quote = Quote(
                instrument=symbol,
                bid=float(book["bidPrice"]),
                ask=float(book["askPrice"]),
                timestamp=server_time,
                provider=self.name,
                quality=DataQuality.LIVE,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderFailureError(
                f"malformed quote payload from provider: {exc}"
            ) from None
        self.last_clock_drift_seconds = round(
            (datetime.now(UTC).replace(tzinfo=None) - server_time).total_seconds(), 3
        )
        return quote

    def fetch_candles(
        self, instrument: str, timeframe: Timeframe, limit: int
    ) -> CandleSeries:
        symbol = self._validate_symbol(instrument)
        if limit < 1 or limit > _KLINE_MAX_LIMIT:
            raise InvalidInputError(f"candle limit must be 1..{_KLINE_MAX_LIMIT}")
        rows = self._get_json(
            "/api/v3/klines",
            params={"symbol": symbol, "interval": timeframe.value, "limit": str(limit)},
        )
        if not isinstance(rows, list):
            raise ProviderFailureError("malformed klines payload from provider")
        now = datetime.now(UTC).replace(tzinfo=None)
        candles: list[Candle] = []
        try:
            for row in rows:
                opened_at = _ms_to_naive_utc(row[0])
                candle = Candle(
                    opened_at=opened_at,
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                    # Deterministic completeness: a candle is final only once
                    # its interval has fully elapsed; the developing candle
                    # is marked incomplete and never treated as a close.
                    complete=(now - opened_at).total_seconds() >= timeframe.seconds,
                )
                candles.append(candle)
        except (IndexError, TypeError, ValueError) as exc:
            raise ProviderFailureError(
                f"malformed kline row from provider: {exc}"
            ) from None
        return CandleSeries(
            instrument=symbol,
            timeframe=timeframe,
            provider=self.name,
            quality=DataQuality.HISTORICAL,
            candles=candles,
        )


class _ConnectionLevelError(Exception):
    """Request never reached the provider (safe to retry once)."""
