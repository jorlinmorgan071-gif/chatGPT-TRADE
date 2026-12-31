"""Tool registry: discovery, validation, permissions, execution, honesty."""

from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select

from moneypulator.db.models import ToolExecution
from moneypulator.security.permissions import Permission
from moneypulator.tools.types import Tool, ToolContext, ToolStatus

from .conftest import auth


class TestCalculator:
    def _eval(self, client, alice, expression, variables=None):
        return client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=auth(alice),
            json={"input": {"expression": expression, "variables": variables or {}}},
        )

    def test_arithmetic_precedence(self, client, alice):
        cases = {
            "1+2*3": 7.0,
            "(1+2)*3": 9.0,
            "2**10 / 4": 256.0,
            "-2**2": -4.0,          # Python semantics: -(2**2)
            "2 * -3": -6.0,
            "2**-3": 0.125,
            "7 % 3": 1.0,
            "10 / 4": 2.5,
        }
        for expression, expected in cases.items():
            response = self._eval(client, alice, expression)
            assert response.status_code == 200, expression
            assert response.json()["output"]["value"] == expected, expression

    def test_functions_and_constants(self, client, alice):
        cases = {
            "sqrt(144)": 12.0,
            "min(1, max(2, 3))": 1.0,
            "pow(2,10)": 1024.0,
            "round(3.14159, 2)": 3.14,
            "round(2.5)": 2,
            "ln(e)": 1.0,
            "abs(-5)": 5.0,
            "pi": 3.141592653589793,
        }
        for expression, expected in cases.items():
            response = self._eval(client, alice, expression)
            assert response.status_code == 200, expression
            value = response.json()["output"]["value"]
            assert abs(value - expected) < 1e-9, expression

    def test_variables(self, client, alice):
        response = self._eval(client, alice, "entry * (1 + stop_pct)",
                              variables={"entry": 100.0, "stop_pct": 0.02})
        assert response.status_code == 200
        assert abs(response.json()["output"]["value"] - 102.0) < 1e-9

    def test_division_by_zero_is_clean_422(self, client, alice):
        response = self._eval(client, alice, "1 / 0")
        assert response.status_code == 422
        assert "division by zero" in response.json()["error"]["message"]

    def test_malformed_expression_is_422(self, client, alice):
        for bad in ["1 +", "sqrt(", "unknownvar + 1", "1 2 3", " ", "min()", "sqrt"]:
            response = self._eval(client, alice, bad)
            assert response.status_code == 422, repr(bad)

    def test_code_injection_cannot_execute(self, client, alice):
        for payload in [
            "__import__('os').system('id')",
            "exec('raise SystemExit')",
            "eval('1+1')",
        ]:
            response = self._eval(client, alice, payload)
            assert response.status_code == 422, payload
            assert response.json()["error"]["code"] == "validation_failed"

    def test_execution_recorded(self, session_factory, client, alice):
        self._eval(client, alice, "2+2")
        with session_factory() as db:
            rows = list(
                db.scalars(
                    select(ToolExecution).where(ToolExecution.tool_name == "math.evaluate")
                )
            )
        assert len(rows) == 1
        assert rows[0].status == "succeeded"
        assert rows[0].duration_ms is not None
        assert rows[0].principal_user_id == alice["user_id"]


class TestToolListing:
    def test_listing_shows_honest_statuses(self, client, alice):
        tools = {t["name"]: t for t in
                 client.get("/api/v1/tools", headers=auth(alice)).json()}
        assert tools["math.evaluate"]["status"] == "operational"
        assert tools["time.now"]["status"] == "operational"
        assert tools["market.quote"]["status"] == "unconfigured"
        assert tools["market.candles"]["status"] == "unconfigured"
        # input schema is exposed for integration
        assert "expression" in tools["math.evaluate"]["input_schema"]["properties"]

    def test_unknown_tool_404(self, client, alice):
        response = client.post(
            "/api/v1/tools/does.not.exist/invoke",
            headers=auth(alice), json={"input": {}},
        )
        assert response.status_code == 404


class TestToolPermissions:
    def test_unauthenticated_cannot_invoke(self, client):
        response = client.post(
            "/api/v1/tools/math.evaluate/invoke",
            json={"input": {"expression": "1+1"}},
        )
        assert response.status_code == 401

    def test_missing_permission_is_403_and_audited(self, session_factory, client, admin, alice):
        from moneypulator.db.models import AuditEvent

        # A memory-only key lacks tools:invoke.
        created = client.post(
            "/api/v1/auth/api-keys", headers=auth(admin),
            json={"user_id": alice["user_id"], "label": "mem-only",
                  "scopes": ["memory:read", "memory:write"]},
        ).json()
        headers = {"Authorization": f"Bearer {created['token']}"}

        response = client.post(
            "/api/v1/tools/math.evaluate/invoke",
            headers=headers, json={"input": {"expression": "1+1"}},
        )
        assert response.status_code == 403
        assert response.json()["error"]["details"]["missing"] == ["tools:invoke"]

        # The denial is audited at the API authorization boundary.
        with session_factory() as db:
            denials = list(
                db.scalars(
                    select(AuditEvent).where(
                        AuditEvent.action == "api.authorize",
                        AuditEvent.result == "denied",
                    )
                )
            )
        assert any("tools:invoke" in str(d.details) for d in denials)


class TestMarketDataHonesty:
    def test_unconfigured_market_tool_refuses(self, client, alice):
        response = client.post(
            "/api/v1/tools/market.quote/invoke",
            headers=auth(alice), json={"input": {"instrument": "EURUSD"}},
        )
        assert response.status_code == 503
        error = response.json()["error"]
        assert error["code"] == "tool_unconfigured"
        assert error["details"]["status"] == "unconfigured"

    def test_configured_provider_without_driver_is_unavailable(self, tmp_path):
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app
        from moneypulator.config import Settings

        settings = Settings(
            environment="test",
            database_url=f"sqlite:///{tmp_path}/market.db",
            secret_key="k",
            market_data_provider="acme-marks",
            market_data_api_key="some-key",
        )
        app = create_app(settings)
        user = _user(app)
        with TestClient(app) as c:
            tools = {t["name"]: t for t in c.get("/api/v1/tools", headers=auth(user)).json()}
            assert tools["market.quote"]["status"] == "unavailable"

            response = c.post(
                "/api/v1/tools/market.quote/invoke",
                headers=auth(user), json={"input": {"instrument": "X"}},
            )
            assert response.status_code == 503
            assert response.json()["error"]["details"]["status"] == "unavailable"


def _user(app):
    from .conftest import make_user

    return make_user(app, "market_user")


class TestTimeTool:
    def test_now_returns_utc_and_timezone(self, client, alice):
        response = client.post(
            "/api/v1/tools/time.now/invoke",
            headers=auth(alice), json={"input": {"timezone": "Europe/Berlin"}},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["utc_iso"].endswith("Z")
        assert output["timezone"] == "Europe/Berlin"

    def test_unknown_timezone_422(self, client, alice):
        response = client.post(
            "/api/v1/tools/time.now/invoke",
            headers=auth(alice), json={"input": {"timezone": "Mars/Olympus"}},
        )
        assert response.status_code == 422


class TestToolTimeout:
    def test_slow_tool_times_out_and_is_recorded(self, session_factory, client, alice):
        class SlowInput(BaseModel):
            pass

        class SlowTool(Tool):
            name = "test.slow"
            description = "Sleeps past its timeout."
            input_model = SlowInput
            required_permissions = frozenset({Permission.TOOLS_INVOKE})
            timeout_seconds = 0.1

            def status(self) -> ToolStatus:
                return ToolStatus.OPERATIONAL

            def invoke(self, payload: SlowInput, ctx: ToolContext) -> dict[str, Any]:
                time.sleep(0.6)
                return {"never": "happens"}

        client.app.state.tools.register(SlowTool())
        response = client.post(
            "/api/v1/tools/test.slow/invoke", headers=auth(alice), json={"input": {}}
        )
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "tool_execution_failed"

        with session_factory() as db:
            row = db.scalar(
                select(ToolExecution).where(ToolExecution.tool_name == "test.slow")
            )
        assert row is not None
        assert row.status == "timed_out"
