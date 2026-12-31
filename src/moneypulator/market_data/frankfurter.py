"""Frankfurter forex provider: ECB-blended reference rates (Mission 04).

A genuine, verified integration with the official Frankfurter API
(https://frankfurter.dev — "The public API lives at api.frankfurter.dev",
no API key, no quotas, free for commercial use). Keyless REST polling of
PUBLISHED MIDDLE RATES; per the provider's own documentation these are
reference rates and are "not for live trading".

Honesty model (declared in every observation):
- rates are single published MIDDLE prices: there is no two-sided book, so
  bid == ask == mid == rate and the observation carries ``reference_rate:
  true`` + ``spread: 0``; quality is ``delayed`` (reference data);
- ``observed_at`` is the PUBLICATION DATE at 00:00 UTC — the most
  conservative reading of a date-only timestamp (never optimistic);
- only DAILY (1d) candles exist (one reference rate per business day);
  any other timeframe is rejected as unsupported, not approximated;
- daily candles are degenerate (open == high == low == close == rate,
  volume 0 — no volume is published); they state exactly what a daily
  reference-rate series IS, nothing more;
- the 60s market-order freshness gate in the risk guardian honestly
  refuses intraday execution on daily reference data; FX paper practice
  on this provider runs at 1d cadence (timeframe-scaled windows).

Timezone: all datetimes are naive UTC (platform convention); publication
dates are calendar days.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any

from ..errors import InvalidInputError
from .contracts import Candle, CandleSeries, DataQuality, Quote, Timeframe
from .provider import (
    MarketDataProvider,
    ProviderFailureError,
)

_PAIR_RE = re.compile(r"^([A-Z]{3})([A-Z]{3})$")

#: Only daily reference data exists on this provider.
_SUPPORTED_TIMEFRAMES = frozenset({Timeframe.D1})

_DEFAULT_BASE_URL = "https://api.frankfurter.dev"


def _parse_pair(instrument: str) -> tuple[str, str]:
    match = _PAIR_RE.match(instrument.strip().upper())
    if match is None:
        raise InvalidInputError(
            f"invalid FX pair {instrument!r} (expected e.g. EURUSD, GBPJPY, XAUUSD)"
        )
    return match.group(1), match.group(2)


def _publication_datetime(day: str) -> datetime:
    """Publication date at 00:00 UTC (conservative: never optimistic)."""
    try:
        parsed = date.fromisoformat(day)
    except ValueError as exc:
        raise ProviderFailureError(
            f"malformed publication date from provider: {day!r}"
        ) from exc
    return datetime(parsed.year, parsed.month, parsed.day)


class FrankfurterProvider(MarketDataProvider):
    """Official ECB-blended reference rates: forex majors/minors/crosses,
    precious metals (XAU/XAG/XPT/XPD) and 219 currencies, daily history."""

    name = "frankfurter"
    requires_api_key = False
    supports_quotes = True
    supports_candles = True
    # REST polling of daily reference data - never called a stream.
    supports_streaming = False
    supported_timeframes = _SUPPORTED_TIMEFRAMES
    #: Reference rates are published daily; anything older than 4 calendar
    #: days is a provider-side outage, not "a bit stale".
    max_quote_age_seconds = 4 * 86400
    instrument_hint = "FX pairs like EURUSD, USDJPY, GBPJPY, XAUUSD"
    provider_docs = "https://frankfurter.dev/"

    # Capability matrix (official docs, verified 2026-12-31).
    asset_classes = frozenset({"forex", "metals"})
    auth = "none (public API, no key required)"
    rate_limits = (
        "no quotas; requests are rate-limited to prevent abuse "
        "(no monthly or daily caps) - frankfurter.dev FAQ"
    )
    sessions = "business days; reference rates published once or a few times a day"
    historical_depth = "daily rates back to 1948 for USD (most currencies 1990s+)"
    symbol_convention = "BASEQUOTE (EURUSD; XAUUSD for troy-ounce metals)"
    official_docs = "https://frankfurter.dev/"
    intended_use = (
        "reference/middle rates: analysis, backtesting, daily-cadence "
        "observation; per the provider's FAQ NOT for live trading; "
        "structurally barred from paper execution (non-executable pricing)"
    )

    # Cross-provider semantics (Mission 05): a published daily middle rate
    # is a reference number, not executable pricing.
    quote_type = "single_rate_reference"
    executable_pricing = False
    intraday = False

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._api_base = (self._base_url or _DEFAULT_BASE_URL).rstrip("/")

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #

    def _get_json(self, params: dict[str, str]) -> Any:
        """GET /v2/rates?... -> parsed JSON (list of rate rows)."""
        url = f"{self._api_base}/v2/rates?" + urllib.parse.urlencode(params)
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "moneypulator-market-data/1.0 (+reference rates only)",
            },
        )
        body = b""
        try:
            with urllib.request.urlopen(  # noqa: S310 - fixed https base
                request, timeout=self._request_timeout
            ) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            try:
                error = json.loads(payload if payload else body)
                message = str(error.get("message", "")) if isinstance(error, dict) else ""
            except ValueError:
                message = ""
            if exc.code in (400, 404, 422):
                # Caller's fault (unknown currency etc.) - typed 422.
                raise InvalidInputError(
                    f"provider rejected the request: {message or exc.code}"
                ) from None
            raise ProviderFailureError(
                f"provider server error: HTTP {exc.code} {message}",
                retryable=exc.code >= 500,
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderFailureError(
                f"connection to provider failed: {exc}", retryable=True
            ) from None
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ProviderFailureError(
                f"malformed provider response (invalid JSON: {exc})"
            ) from None

    # ------------------------------------------------------------------ #
    # Adapter surface
    # ------------------------------------------------------------------ #

    def fetch_quote(self, instrument: str) -> Quote:
        base, quote_ccy = _parse_pair(instrument)
        self._throttle()
        rows = self._get_json({"base": base, "quotes": quote_ccy})
        if not isinstance(rows, list) or not rows:
            raise ProviderFailureError(
                f"provider returned no rate for {base}{quote_ccy}"
            )
        row = rows[0]
        if not isinstance(row, dict) or "rate" not in row or "date" not in row:
            raise ProviderFailureError("malformed rate payload from provider")
        try:
            rate = float(row["rate"])
        except (TypeError, ValueError) as exc:
            raise ProviderFailureError(
                f"malformed rate value from provider: {row['rate']!r}"
            ) from exc
        if rate <= 0:
            raise ProviderFailureError(
                f"non-positive reference rate from provider: {rate!r}"
            )
        return Quote(
            instrument=f"{base}{quote_ccy}",
            bid=rate,          # single middle rate: bid == ask == mid,
            ask=rate,          # declared via reference_rate (no book exists)
            timestamp=_publication_datetime(str(row["date"])),
            provider=self.name,
            quality=DataQuality.DELAYED,
            reference_rate=True,
        )

    def fetch_candles(
        self, instrument: str, timeframe: Timeframe, limit: int
    ) -> CandleSeries:
        base, quote_ccy = _parse_pair(instrument)
        if timeframe not in _SUPPORTED_TIMEFRAMES:
            raise InvalidInputError(
                "frankfurter provides DAILY reference rates only: timeframe "
                f"{timeframe.value!r} is unsupported (honest refusal, not an "
                "approximation)"
            )
        if limit < 1 or limit > 3650:
            raise InvalidInputError("candle limit must be 1..3650 (days)")
        # Request enough calendar days to cover `limit` business days.
        today = date.today()
        start = today - timedelta(days=int(limit * 1.6) + 4)
        self._throttle()
        rows = self._get_json({
            "base": base, "quotes": quote_ccy,
            "from": start.isoformat(), "to": today.isoformat(),
        })
        if not isinstance(rows, list):
            raise ProviderFailureError("malformed timeseries payload from provider")
        candles: list[Candle] = []
        seen_days: set[str] = set()
        try:
            for row in sorted(rows, key=lambda r: str(r.get("date", ""))):
                if not isinstance(row, dict):
                    continue
                day = str(row["date"])
                if day in seen_days:
                    # duplicate publication rows (idempotent normalisation)
                    continue
                seen_days.add(day)
                rate = float(row["rate"])
                if rate <= 0:
                    raise ProviderFailureError(
                        f"non-positive reference rate for {day}"
                    )
                # One reference rate per day: a degenerate-but-truthful
                # daily candle (o==h==l==c==rate; no volume published).
                candles.append(
                    Candle(
                        opened_at=_publication_datetime(day),
                        open=rate, high=rate, low=rate, close=rate,
                        volume=0.0,
                        complete=True,
                    )
                )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderFailureError(
                f"malformed timeseries row from provider: {exc}"
            ) from exc
        return CandleSeries(
            instrument=f"{base}{quote_ccy}",
            timeframe=Timeframe.D1,
            provider=self.name,
            # Reference-rate series: historical, single-value-per-day.
            quality=DataQuality.DELAYED,
            candles=candles[-limit:],
        )
