"""Mission 08: workstation contract tests, evidence-quality honesty
(unavailable-not-zero), distinct 429 state, opened_at idempotency."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta

from .conftest import auth, eurusd_spec


def seg(a: float, b: float, steps: int) -> list[float]:
    return [a + (b - a) * (i + 1) / steps for i in range(steps)]


def trending_closes() -> list[float]:
    return (
        seg(10.0, 11.0, 10) + seg(11.0, 10.4, 6)
        + seg(10.4, 11.5, 11) + seg(11.5, 11.0, 5)
        + seg(11.0, 12.0, 10) + seg(12.0, 11.6, 4)
        + seg(11.6, 12.4, 20) + seg(12.4, 12.5, 5)
        + seg(12.5, 11.0, 12) + seg(11.0, 11.8, 15)
        + seg(11.8, 11.2, 8) + seg(11.2, 12.8, 20)
        + seg(12.8, 12.2, 6) + seg(12.2, 13.6, 20)
    )


def whipsaw_closes() -> list[float]:
    return (seg(10.0, 11.6, 6) + seg(11.6, 9.6, 6)) * 8


def candle_dicts(closes: list[float]) -> list[dict]:
    base = datetime(2024, 1, 1)
    out, prev = [], closes[0]
    for i, close in enumerate(closes):
        opened = round((prev + close) / 2, 6)
        out.append({
            "opened_at": (base + timedelta(hours=i)).isoformat(),
            "open": opened, "high": round(max(opened, close) + 0.05, 6),
            "low": round(min(opened, close) - 0.05, 6), "close": close,
            "volume": 100.0,
        })
        prev = close
    return out


class TestWorkstationContractRegistration:
    """§1: the research tools remain registered with exact scopes."""

    def test_research_tools_registered_and_scoped(self, client, alice):
        response = client.get("/api/v1/tools", headers=auth(alice))
        tools = {t["name"]: t for t in response.json()}
        expected = {
            "strategy.list": ["tools:invoke"],
            "strategy.evaluate": ["tools:invoke"],
            "research.strategy": ["tools:invoke"],
            "research.strategies": ["tools:invoke"],
            "backtest.run": ["demo:trade", "tools:invoke"],
        }
        for name, scopes in expected.items():
            entry = tools[name]
            assert entry["status"] == "operational", entry
            assert sorted(entry["required_permissions"]) == sorted(scopes)

    def test_research_chart_reports_nested_scope(self, client, alice):
        response = client.get("/api/v1/tools", headers=auth(alice))
        tools = {t["name"]: t for t in response.json()}
        entry = tools["research.chart"]
        # own scope is tools:invoke; the files:read requirement is
        # enforced by the NESTED file tool against the caller's principal
        assert entry["required_permissions"] == ["tools:invoke"]
        assert entry["status"] == "unavailable"   # no file layer here

    def test_strategy_evaluate_makes_no_probability_claims(self, client, alice):
        response = client.post(
            "/api/v1/tools/strategy.evaluate/invoke", headers=auth(alice),
            json={"input": {
                "kind": "trend_following",
                "candles": candle_dicts(trending_closes()),
                "symbol": "EURUSD",
                "timeframe": "1h",
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        text = str(output).lower()
        # the no-calibrated-probability note is present; no win/probability
        # percentages are fabricated anywhere
        assert "no calibrated probability" in text or \
            "no_calibrated_probability" in text
        assert "profitability" not in text

    def test_workflow_verdict_never_carries_order_fields(self, client, alice):
        response = client.post(
            "/api/v1/tools/research.strategy/invoke", headers=auth(alice),
            json={"input": {
                "candles": candle_dicts(trending_closes()),
                "instrument": eurusd_spec(),
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["verdict"]["action"] in ("setups", "WAIT")
        assert "quantity" not in output and "order" not in output


class TestEvidenceQualityHonesty:
    """§2: missing metrics are explicitly unavailable, not zero."""

    def _report(self, closes: list[float], kind: str) -> dict:
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )
        from moneypulator.trading.instruments import InstrumentSpec
        from moneypulator.trading.ta.ohlcv import Candle

        instrument = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategiesInput(
            candles=[Candle.model_validate(c) for c in candle_dicts(closes)],
            instrument=instrument, kinds=[kind],
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        return ResearchStrategiesTool().invoke(
            payload, _Ctx()  # type: ignore[arg-type]
        )["reports"][0]

    def test_zero_trade_metrics_are_null_not_zero(self):
        report = self._report(whipsaw_closes(), "momentum_breakout")
        metrics = report["full_sample"]["metrics"]
        assert metrics["trade_count"] == 0
        for key in ("win_rate", "expectancy", "profit_factor",
                    "max_drawdown_absolute", "max_drawdown_pct"):
            assert metrics[key] is None, (
                f"{key} must be null (unavailable) for a zero-trade "
                f"strategy, got {metrics[key]!r}"
            )

    def test_zero_trade_cost_sensitivity_explicitly_unavailable(self):
        """Audit fix: a 0.0 delta would read as 'cost-insensitive'
        evidence; with no trades the sensitivity is UNDEFINED."""
        report = self._report(whipsaw_closes(), "momentum_breakout")
        sensitivity = report["cost_stress"]["sensitivity"]
        assert sensitivity["unavailable"] is True
        assert "undefined" in sensitivity["note"]
        assert "delta" not in sensitivity

    def test_trading_strategy_sensitivity_has_real_delta(self):
        report = self._report(trending_closes(), "trend_following")
        sensitivity = report["cost_stress"]["sensitivity"]
        assert sensitivity is not None
        if not sensitivity.get("unavailable"):
            assert "delta" in sensitivity
            assert sensitivity["delta"] <= 0   # higher spread never helps

    def test_insufficient_sample_refused_ranking(self):
        report = self._report(whipsaw_closes(), "momentum_breakout")
        assert report["verdict"].startswith("insufficient_sample")
        assert report["sample"]["sufficient_for_ranking"] is False

    def test_regime_and_timeframe_evidence_present(self):
        """The report carries regime (series + per fold) and the observed
        bar spacing (timeframe evidence - never an inferred timeframe)."""
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchStrategiesInput,
            ResearchStrategiesTool,
        )
        from moneypulator.trading.instruments import InstrumentSpec
        from moneypulator.trading.ta.ohlcv import Candle

        instrument = InstrumentSpec.model_validate(eurusd_spec())
        payload = ResearchStrategiesInput(
            candles=[Candle.model_validate(c)
                     for c in candle_dicts(trending_closes())],
            instrument=instrument, kinds=["trend_following"],
        )
        class _Ctx:
            trace_id = "t"
            user_id = "u"
        out = ResearchStrategiesTool().invoke(payload, _Ctx())  # type: ignore[arg-type]
        assert out["series_regime"] in ("up", "down", "ranging", "insufficient")
        assert out["series_summary"]["median_spacing_seconds"] > 0
        for fold in out["reports"][0]["oos_folds_report"]:
            assert fold["regime"] is not None


class TestRateLimitedState:
    """§3: 429 is a distinct state from 401/403/404/422/503."""

    def test_tool_invoke_rate_limited_429(self, tmp_path):
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app
        from moneypulator.config import Settings
        from moneypulator.events.ambient import bind_session

        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/rl.db",
            secret_key="test-secret-key-0123456789abcdef",
            run_migrations=True,
            rate_limit_requests=1,          # one request ...
            rate_limit_window_seconds=60,    # ... per 60s window
            log_level="warning",
        )
        app = create_app(settings)
        with TestClient(app) as client:
            sf = app.state.session_factory
            sec = app.state.security
            with sf() as db:
                with bind_session(db):
                    user = sec.create_user(db, username="rl_user")
                    key, token = sec.create_api_key(
                        db, user_id=user.id, label="rl")
                db.commit()
            headers = {"Authorization": f"Bearer {token}"}
            first = client.get("/api/v1/tools", headers=headers)
            second = client.get("/api/v1/tools", headers=headers)
            assert first.status_code == 200
            assert second.status_code == 429
            error = second.json()["error"]
            assert error["code"] == "rate_limited"
            assert second.headers.get("Retry-After")


class TestOpenedAtIdempotency:
    """§3 review: opened_at import semantics - idempotent re-import."""

    def _content(self) -> bytes:
        rows = [
            "2024-01-02 08:00:00,1.08,1.09,1.07,1.08",
            "2024-01-02 09:00:00,1.08,1.09,1.07,1.08",
        ]
        return ("opened_at,open,high,low,close\n"
                + "\n".join(rows) + "\n").encode()

    def test_reimport_is_idempotent(self):
        from moneypulator.trading.dataset_import import import_ohlcv_dataset

        content = self._content()
        first = import_ohlcv_dataset(
            content, file_format="csv", file_name="x.csv",
            declared_instrument="EURUSD", declared_timeframe="1h",
        )
        second = import_ohlcv_dataset(
            content, file_format="csv", file_name="x.csv",
            declared_instrument="EURUSD", declared_timeframe="1h",
        )
        assert first == second   # same bytes -> identical typed result

    def test_naive_timestamps_require_declared_timezone_semantics(self):
        """Naive values are interpreted in the declared timezone; with no
        declaration the default is UTC (never a guess: the provenance
        records declared_timezone)."""
        from moneypulator.trading.dataset_import import import_ohlcv_dataset

        result = import_ohlcv_dataset(
            self._content(), file_format="csv", file_name="x.csv",
        )
        assert result.provenance.declared_timezone == "UTC"
        assert result.timezone.naive_rows == 2

    def test_opened_at_over_http_idempotent(self, client, alice):
        body = {
            "content_base64": base64.b64encode(self._content()).decode(),
            "file_name": "x.csv",
            "declared_instrument": "EURUSD",
            "declared_timeframe": "1h",
        }
        first = client.post(
            "/api/v1/tools/dataset.csv/invoke", headers=auth(alice),
            json={"input": body},
        )
        second = client.post(
            "/api/v1/tools/dataset.csv/invoke", headers=auth(alice),
            json={"input": body},
        )
        assert first.status_code == second.status_code == 200
        a = first.json()["output"]
        b = second.json()["output"]
        for key in ("provenance", "columns", "timezone", "gaps",
                    "precision", "volume", "classification", "series",
                    "candles", "candle_count"):
            assert a[key] == b[key], f"{key} differs across re-import"
