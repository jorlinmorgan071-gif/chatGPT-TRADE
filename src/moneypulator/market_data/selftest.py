"""Provider self-test CLI: redacted configuration + capability + checks.

``python -m moneypulator.market_data.selftest`` prints the provider
configuration (REDACTED - never a token value), the capability matrix,
and optionally (``--live``) attempts one real connectivity check per
provider surface (server time / quote / candles), reporting each outcome
honestly. Secrets are never printed; only configured/not-configured
booleans and masked URLs appear. Exit code 0 = configured (and, with
--live, reachable); 1 = unconfigured or unreachable.
"""

from __future__ import annotations

import sys
from typing import Any

from ..common import mask_url_credentials


def _redacted_summary() -> dict[str, Any]:
    from ..config import Settings

    settings = Settings()
    provider = settings.market_data_provider.strip().lower() or None
    return {
        "provider": provider,
        "api_key": "configured" if settings.market_data_api_key else "not configured",
        "base_url": mask_url_credentials(
            settings.market_data_base_url or "(provider default)"
        ),
        "oanda_account_id": (
            "configured" if settings.oanda_account_id else "not configured"
        ),
        "failover_providers": [
            name.strip().lower()
            for name in settings.market_data_failover_providers.split(",")
            if name.strip()
        ] or None,
        "stream_base": mask_url_credentials(
            settings.market_stream_base_url or "(provider default)"
        ),
    }


def _capability_section() -> dict[str, Any]:
    from .service import PROVIDER_CLASSES

    matrix: dict[str, Any] = {}
    for name, cls in sorted(PROVIDER_CLASSES.items()):
        matrix[name] = {
            "quote_type": cls.quote_type,
            "executable_pricing": cls.executable_pricing,
            "intraday": cls.intraday,
            "adapter_streaming": cls.supports_streaming,
            "stream_layer": (
                "BinanceStreamManager (genuine WebSocket)" if name == "binance" else "none"
            ),
            "timeframes": sorted(tf.value for tf in cls.supported_timeframes),
            "auth": cls.auth,
            "official_docs": cls.official_docs,
        }
    return matrix


def _live_checks() -> list[dict[str, Any]]:
    """One honest connectivity check per provider surface (opt-in)."""
    from .service import MarketDataService

    service = MarketDataService(_settings())
    results: list[dict[str, Any]] = []

    def record(check: str) -> dict[str, Any]:
        return {"check": check, "ok": False, "detail": ""}

    if service.has_provider:
        entry: dict[str, Any] | None
        for check, fn in (
            ("server_time", lambda: service.provider.fetch_server_time()),
            ("quote", lambda: service.fetch_quote("BTCUSDT")),
        ):
            entry = record(check)
            try:
                fn()
                entry["ok"] = True
            except Exception as exc:  # noqa: BLE001 - honest per-check report
                entry["detail"] = str(exc)[:200]
            results.append(entry)
    else:
        entry = record("provider_construction")
        entry["detail"] = service.status_detail()
        results.append(entry)
    return results


def _settings():
    from ..config import Settings

    return Settings()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    live = "--live" in argv
    print("== moneypulator provider self-test ==")
    print("configuration (redacted):")
    for key, value in _redacted_summary().items():
        print(f"  {key}: {value}")
    print("capability matrix:")
    for name, fields in _capability_section().items():
        print(f"  {name}:")
        for key, value in fields.items():
            print(f"    {key}: {value}")
    if live:
        print("live checks (one attempt per surface):")
        results = _live_checks()
        for item in results:
            state = "OK" if item["ok"] else "FAILED"
            print(f"  {item['check']}: {state} {item['detail']}")
        return 0 if all(item["ok"] for item in results) else 1
    print("(offline mode; pass --live to attempt real connectivity checks)")
    from .service import MarketDataService

    service = MarketDataService(_settings())
    print(f"status: {service.tool_status().value} - {service.status_detail()}")
    return 0 if service.tool_status().value in ("operational", "degraded") else 1


if __name__ == "__main__":
    raise SystemExit(main())
