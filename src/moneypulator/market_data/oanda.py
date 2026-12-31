"""OANDA practice REST-v20 provider: intraday FX quotes + candles (Mission 05).

A REAL adapter for OANDA's officially documented REST-v20 API
(developer.oanda.com, verified 2026-12-31), scoped to READ-ONLY market
data: instrument metadata, account-scoped pricing and instrument candles.
No order/trade/position endpoint is reachable through this module - no code
path constructs them (this mission implements no order submission).

Practice-only by construction:
- the default base URL is the documented PRACTICE environment
  (``https://api-fxpractice.oanda.com``); the LIVE environment
  (``api-fxtrade.oanda.com``) is refused structurally at construction, so
  live credentials can never be routed to a live endpoint through this
  adapter;
- TLS is required for any non-local host (plain http is allowed only for
  local test doubles);
- the bearer token is sent in the Authorization header only and is never
  included in any error message, log line or observation (redaction).

Facts from the official docs (all verified 2026-12-31):
- instrument names are ``BASE_QUOTE`` with an underscore (primitives:
  "A string containing the base currency and quote currency delimited by
  a '_'");
- pricing: ``GET /v3/accounts/{accountID}/pricing?instruments=...``
  returns two-sided books (bids/asks arrays with price + liquidity),
  a ``time`` per price and a ``tradeable`` status; documented rate limit
  for the endpoint is 120 requests/second; responses carry a ``RequestID``
  header which this adapter surfaces;
- candles: ``GET /v3/instruments/{instrument}/candles`` with
  ``price=M`` (midpoint component) and granularity (S5..M; the platform's
  1m/5m/15m/30m/1h/4h/1d/1w map directly to M1/M5/M15/M30/H1/H4/D/W);
  each candle carries ``time`` (start), ``volume``, ``complete`` (true
  only once its ending time is in the past) and ``mid`` o/h/l/c — the
  provider's own completeness flag is honoured, never guessed;
- timestamps are RFC3339 (sub-second precision up to 9 fractional digits)
  and are converted to naive-UTC platform datetimes at this boundary.

Internal instrument naming stays ``BASEQUOTE`` (EURUSD); conversion is
explicit and validated both ways (see :func:`to_oanda_instrument`).
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, NoReturn

from ..errors import ConfigInvalidError, InvalidInputError
from .contracts import Candle, CandleSeries, DataQuality, Quote, Timeframe
from .provider import (
    MarketDataProvider,
    ProviderFailureError,
    ProviderRateLimitedError,
)

#: Documented practice environment (REST-v20 introduction).
PRACTICE_BASE_URL = "https://api-fxpractice.oanda.com"

#: Documented LIVE environment — structurally refused by this adapter.
LIVE_BASE_URL = "https://api-fxtrade.oanda.com"

#: Settings field carrying the practice accountID (pricing endpoint).
SETTINGS_ACCOUNT_FIELD = "oanda_account_id"

#: Adapter-side bound for the candles ``count`` parameter.
_CANDLE_COUNT_MAX = 5000

_TIMEFRAME_TO_GRANULARITY = {
    Timeframe.M1: "M1", Timeframe.M5: "M5", Timeframe.M15: "M15",
    Timeframe.M30: "M30", Timeframe.H1: "H1", Timeframe.H4: "H4",
    Timeframe.D1: "D", Timeframe.W1: "W",
}

#: FX/metal codes are exactly three letters (ISO-4217 style; XAU/XAG/XPT/
#: XPD metals included). The split is therefore unambiguous - never guessed.
_INTERNAL_SYMBOL_RE = re.compile(r"^([A-Z]{3})([A-Z]{3})$")
_OANDA_SYMBOL_RE = re.compile(r"^([A-Z]{3})_([A-Z]{3})$")

#: RFC3339 with 1-9 fractional digits (OANDA sends nanoseconds).
_RFC3339_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})[Tt](\d{2}:\d{2}:\d{2})"
    r"(?:\.(\d{1,9}))?([Zz]|[+-]\d{2}:\d{2})$"
)


def to_oanda_instrument(instrument: str) -> str:
    """Internal BASEQUOTE (EURUSD) -> OANDA BASE_QUOTE (EUR_USD).

    The quote currency is the LAST three characters (ISO-style codes are
    three letters: EUR, USD, JPY, XAU...); anything else is rejected - the
    split is never guessed.
    """
    symbol = instrument.strip().upper()
    match = _INTERNAL_SYMBOL_RE.match(symbol)
    if match is None:
        raise InvalidInputError(
            f"invalid instrument {instrument!r} for provider oanda "
            "(expected BASEQUOTE like EURUSD, USDJPY, XAUUSD)"
        )
    return f"{match.group(1)}_{match.group(2)}"


def from_oanda_instrument(name: str) -> str:
    """OANDA BASE_QUOTE (EUR_USD) -> internal BASEQUOTE (EURUSD)."""
    cleaned = name.strip().upper()
    match = _OANDA_SYMBOL_RE.match(cleaned)
    if match is None:
        raise ProviderFailureError(
            f"provider returned a malformed instrument name {name!r}"
        )
    return f"{match.group(1)}{match.group(2)}"


def parse_oanda_datetime(value: str) -> datetime:
    """RFC3339 (up to 9 fractional digits) -> naive UTC datetime.

    Fractional digits beyond microseconds are truncated (never guessed).
    """
    match = _RFC3339_RE.match(value.strip())
    if match is None:
        raise ProviderFailureError(
            f"malformed provider timestamp {value!r}"
        )
    date_part, time_part, fraction, offset = match.groups()
    micros = int((fraction or "").ljust(6, "0")[:6])
    parsed = datetime.fromisoformat(f"{date_part}T{time_part}.{micros:06d}")
    if offset in ("Z", "z"):
        return parsed.replace(tzinfo=None)
    sign = 1 if offset[0] == "+" else -1
    hours, minutes = int(offset[1:3]), int(offset[4:6])
    return (
        parsed - sign * timedelta(hours=hours, minutes=minutes)
    ).replace(tzinfo=None)


class OandaProvider(MarketDataProvider):
    """Official OANDA REST-v20 practice market data (read-only)."""

    name = "oanda"
    requires_api_key = True
    supports_quotes = True
    supports_candles = True
    # REST polling only in this mission. OANDA DOCUMENTS a streaming
    # pricing endpoint, but it is NOT implemented here - honesty first.
    supports_streaming = False
    supported_timeframes = frozenset(_TIMEFRAME_TO_GRANULARITY)
    #: Practice pricing is real-time; same freshness window as crypto books.
    max_quote_age_seconds = 30.0
    instrument_hint = "FX pairs like EURUSD, USDJPY, GBPUSD, XAUUSD (practice)"
    provider_docs = "https://developer.oanda.com/rest-live-v20/"

    # Capability matrix (official docs, verified 2026-12-31).
    asset_classes = frozenset({"forex", "metals"})
    auth = "api_key (practice personal access token, Authorization: Bearer)"
    rate_limits = (
        "pricing endpoint documented at 120 requests/second "
        "(rate-limit section, REST-v20 pricing docs)"
    )
    sessions = "24/5 FX market (weekend gaps); practice feed mirrors it"
    historical_depth = (
        "candles from S5 to M granularities; adapter requests count<=5000 "
        "per call (paginated by caller)"
    )
    symbol_convention = (
        "BASE_QUOTE (EUR_USD; internal BASEQUOTE EURUSD - explicit mapping)"
    )
    official_docs = "https://developer.oanda.com/rest-live-v20/"
    intended_use = (
        "read-only practice market data: two-sided pricing, midpoint "
        "candles and instrument metadata for paper practice and analysis; "
        "order execution is NOT implemented in this mission and the LIVE "
        "environment is refused structurally"
    )

    # Cross-provider semantics: a real two-sided practice book.
    quote_type = "two_sided_book"
    executable_pricing = True
    intraday = True

    #: The provider's most recent RequestID response header, if any.
    last_request_id: str | None = None

    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str | None = None,
        account_id: str = "",
        request_timeout_seconds: float = 10.0,
        min_request_interval: float = 0.05,
    ) -> None:
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            request_timeout_seconds=request_timeout_seconds,
            min_request_interval=min_request_interval,
        )
        self._account_id = account_id.strip()
        self._api_base = self._validated_base(base_url)
        self.last_request_id: str | None = None

    # ------------------------------------------------------------------ #
    # Practice-only transport
    # ------------------------------------------------------------------ #

    def _validated_base(self, base_url: str | None) -> str:
        """Resolve + enforce the practice-only base URL and TLS."""
        base = (base_url or PRACTICE_BASE_URL).rstrip("/")
        parsed = urllib.parse.urlparse(base)
        host = (parsed.hostname or "").lower()
        if host == "api-fxtrade.oanda.com" or "fxtrade" in host:
            # The LIVE environment is never routable from this adapter.
            raise ConfigInvalidError(
                "oanda provider refuses the LIVE environment "
                f"({LIVE_BASE_URL}): only the practice environment "
                f"({PRACTICE_BASE_URL}) is supported; configure a practice "
                "token and the practice base URL"
            )
        if not parsed.scheme:
            raise ConfigInvalidError(f"invalid oanda base URL {base!r} (no scheme)")
        is_local = host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
        if parsed.scheme != "https" and not is_local:
            raise ConfigInvalidError(
                "oanda provider requires https (TLS) for non-local hosts; "
                f"got {parsed.scheme!r} for {host!r} "
                "(plain http is accepted only for local test doubles)"
            )
        return base

    def _get_json(self, path: str, params: dict[str, str]) -> Any:
        """Authenticated GET -> parsed JSON. The token is only ever sent in
        the Authorization header and never echoed in errors."""
        url = f"{self._api_base}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                # The ONLY place the token appears (never in URLs, errors,
                # logs or observations).
                "Authorization": f"Bearer {self._api_key}",
                "User-Agent": "moneypulator-market-data/1.0 (+practice read-only)",
            },
        )
        body = b""
        headers: Any = None
        try:
            with urllib.request.urlopen(  # noqa: S310 - validated base
                request, timeout=self._request_timeout
            ) as response:
                body = response.read()
                headers = response.headers
        except urllib.error.HTTPError as exc:
            body = exc.read()
            headers = exc.headers
            self._raise_typed_error(exc.code, body, headers, path)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderFailureError(
                f"connection to provider failed: {exc}", retryable=True
            ) from None
        if headers is not None:
            self.last_request_id = headers.get("RequestID")
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderFailureError(
                f"malformed provider response (invalid JSON: {exc})"
            ) from None

    def _raise_typed_error(
        self, status: int, body: bytes, headers: Any, path: str
    ) -> NoReturn:
        """Typed, REDACTED errors (the token never appears in messages)."""
        request_id = headers.get("RequestID") if headers is not None else None
        details: dict[str, object] = {"http_status": status}
        if request_id:
            details["request_id"] = request_id
            self.last_request_id = request_id
        try:
            error = json.loads(body.decode("utf-8")) if body else {}
            message = str(error.get("errorMessage", "")) if isinstance(error, dict) else ""
            if isinstance(error, dict) and error.get("code") is not None:
                details["provider_code"] = error.get("code")
        except (ValueError, UnicodeDecodeError):
            message = ""
        if status == 429:
            raw = headers.get("Retry-After") if headers is not None else None
            try:
                retry_after = float(raw) if raw is not None else 5.0
            except ValueError:
                retry_after = 5.0
            raise ProviderRateLimitedError(retry_after)
        if status == 401:
            # NEVER include the token in the message (redaction).
            raise ProviderFailureError(
                "oanda rejected the credentials (HTTP 401): the practice "
                "token is missing, malformed or revoked",
                details=details,
            )
        if 400 <= status < 500:
            raise InvalidInputError(
                f"provider rejected the request: HTTP {status} {message} "
                f"({path})",
                details=details or None,
            )
        raise ProviderFailureError(
            f"provider server error: HTTP {status} {message}",
            retryable=status >= 500,
            details=details,
        )

    # ------------------------------------------------------------------ #
    # Adapter surface
    # ------------------------------------------------------------------ #

    def fetch_quote(self, instrument: str) -> Quote:
        oanda_name = to_oanda_instrument(instrument)
        if not self._account_id:
            raise ProviderFailureError(
                "oanda pricing requires the practice accountID: set "
                "MONEYPULATOR_OANDA_ACCOUNT_ID (the /v3/accounts/{accountID}/"
                "pricing endpoint is account-scoped)"
            )
        self._throttle()
        payload = self._get_json(
            f"/v3/accounts/{self._account_id}/pricing",
            {"instruments": oanda_name},
        )
        prices = payload.get("prices") if isinstance(payload, dict) else None
        if not isinstance(prices, list) or not prices:
            raise ProviderFailureError(
                f"provider returned no pricing for {oanda_name}"
            )
        price = prices[0]
        if not isinstance(price, dict):
            raise ProviderFailureError("malformed pricing payload from provider")
        try:
            bid = float(price["bids"][0]["price"])
            ask = float(price["asks"][0]["price"])
            timestamp = parse_oanda_datetime(str(price["time"]))
            status = str(price.get("status", "tradeable"))
            instrument_name = str(price["instrument"])
        except (KeyError, TypeError, ValueError, ProviderFailureError) as exc:
            if isinstance(exc, ProviderFailureError):
                raise
            raise ProviderFailureError(
                f"malformed pricing fields from provider: {exc}"
            ) from exc
        if status != "tradeable":
            raise ProviderFailureError(
                f"provider reports {instrument_name} as non-tradeable "
                f"(status={status!r})"
            )
        return Quote(
            instrument=from_oanda_instrument(instrument_name),
            bid=bid,
            ask=ask,
            timestamp=timestamp,
            provider=self.name,
            quality=DataQuality.LIVE,
            reference_rate=False,  # a real two-sided book
        )

    def fetch_candles(
        self, instrument: str, timeframe: Timeframe, limit: int
    ) -> CandleSeries:
        oanda_name = to_oanda_instrument(instrument)
        if timeframe not in _TIMEFRAME_TO_GRANULARITY:
            raise InvalidInputError(
                f"timeframe {timeframe.value!r} is not supported by oanda"
            )
        if limit < 1 or limit > _CANDLE_COUNT_MAX:
            raise InvalidInputError(f"candle limit must be 1..{_CANDLE_COUNT_MAX}")
        self._throttle()
        payload = self._get_json(
            f"/v3/instruments/{oanda_name}/candles",
            {
                "price": "M",  # midpoint component
                "granularity": _TIMEFRAME_TO_GRANULARITY[timeframe],
                "count": str(limit),
            },
        )
        rows = payload.get("candles") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ProviderFailureError("malformed candles payload from provider")
        candles: list[Candle] = []
        try:
            for row in rows:
                mid = row["mid"]
                candles.append(
                    Candle(
                        opened_at=parse_oanda_datetime(str(row["time"])),
                        open=float(mid["o"]),
                        high=float(mid["h"]),
                        low=float(mid["l"]),
                        close=float(mid["c"]),
                        volume=float(row.get("volume", 0)),
                        # The provider's own completeness flag is honoured.
                        complete=bool(row.get("complete", False)),
                    )
                )
        except (KeyError, TypeError, ValueError, ProviderFailureError) as exc:
            if isinstance(exc, ProviderFailureError):
                raise
            raise ProviderFailureError(
                f"malformed candle fields from provider: {exc}"
            ) from exc
        return CandleSeries(
            instrument=from_oanda_instrument(oanda_name),
            timeframe=timeframe,
            provider=self.name,
            quality=DataQuality.HISTORICAL,
            candles=candles,
        )

    def fetch_instrument_metadata(self, instrument: str) -> dict[str, Any]:
        """GET /v3/instruments/{instrument} normalized: pip location/
        precision/display name - the explicit basis for InstrumentSpec."""
        oanda_name = to_oanda_instrument(instrument)
        self._throttle()
        payload = self._get_json(f"/v3/instruments/{oanda_name}", {})
        detail = payload.get("instrument", payload) if isinstance(payload, dict) else None
        if not isinstance(detail, dict):
            raise ProviderFailureError("malformed instrument payload from provider")
        try:
            pip_location = int(detail["pipLocation"])
            display_precision = int(detail["displayPrecision"])
            provider_name = str(detail["name"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderFailureError(
                f"malformed instrument metadata from provider: {exc}"
            ) from exc
        metadata: dict[str, Any] = {
            "name": from_oanda_instrument(provider_name),
            "provider_name": provider_name,
            "display_name": str(detail.get("displayName", provider_name)),
            "pip_location": pip_location,
            # 10^pipLocation / 10^-displayPrecision as EXACT decimals
            # (official primitives: "the decimal position of the pip ... at
            # 10^pipLocation"; displayPrecision = decimal places).
            "pip_size": str(Decimal(1).scaleb(pip_location)),
            "display_precision": display_precision,
            "tick_size": str(Decimal(1).scaleb(-display_precision)),
        }
        for key in ("marginRate", "minimumTradeSize", "maximumTradeSize"):
            if key in detail:
                metadata[key] = detail[key]
        return metadata

    def instrument_spec(self, instrument: str) -> dict[str, Any]:
        """Explicit internal InstrumentSpec mapping from provider metadata.

        pip/tick sizes and price precision come from the provider itself
        (pipLocation/displayPrecision) - nothing is guessed. Fields the
        provider metadata does NOT carry (lot_step, max_volume, account
        currency, quote-to-account conversion) are listed in
        ``unmapped_required_fields`` for the CALLER to supply explicitly;
        they are never defaulted silently.
        """
        metadata = self.fetch_instrument_metadata(instrument)
        base, quote = _split_internal(metadata["name"])
        is_metal = base in ("XAU", "XAG", "XPT", "XPD")
        minimum = metadata.get("minimumTradeSize")
        maximum = metadata.get("maximumTradeSize")
        spec: dict[str, Any] = {
            "symbol": metadata["name"],
            "asset_class": "metals" if is_metal else "forex",
            "base": base,
            "quote": quote,
            "contract_size": "1",
            "tick_size": str(metadata["tick_size"]),
            "pip_size": str(metadata["pip_size"]),
            "price_precision": metadata["display_precision"],
            "volume_precision": 0,
        }
        unmapped = ["lot_step", "account_currency"]
        if minimum is not None:
            spec["min_volume"] = str(minimum)
        else:
            unmapped.append("min_volume")
        if maximum is not None:
            spec["max_volume"] = str(maximum)
        else:
            unmapped.append("max_volume")
        spec["unmapped_required_fields"] = unmapped
        return spec


def _split_internal(symbol: str) -> tuple[str, str]:
    match = _INTERNAL_SYMBOL_RE.match(symbol)
    if match is None:
        raise InvalidInputError(f"invalid internal symbol {symbol!r}")
    return match.group(1), match.group(2)
