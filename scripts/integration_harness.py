"""Unified integration harness (Mission 06).

A reproducible harness that boots the REAL integration candidate and
reports exactly what it verified, including the component SHAs it ran
against. Deterministic: no live external provider is called (AI
states are recorded as whatever they honestly are); every check uses
real implementations - real migrations, real auth, real tools, real
file bytes. The only "skipped" outcomes are surfaces ABSENT from the
candidate (recorded honestly, never faked).

Usage:
    python scripts/integration_harness.py            # human + JSON report
    python scripts/integration_harness.py --json     # JSON only

The pytest wrapper tests/test_integration_harness.py runs the same
harness (marker ``harness``) - the acceptance run-twice gate is:
    python -m pytest tests/test_integration_harness.py -q   # twice
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


def _git(args: list[str]) -> str:
    try:
        result = subprocess.run(  # noqa: S603, S607 - fixed binary
            ["git", *args], capture_output=True, text=True, check=True
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        return "unavailable"


def component_identity(root: Path) -> dict[str, Any]:
    """Exact identity of the component under test."""
    import alembic
    import fastapi
    import pydantic
    import sqlalchemy

    return {
        "component": "moneypulator-backend",
        "branch": _git(["rev-parse", "--abbrev-ref", "HEAD"]),
        "commit": _git(["rev-parse", "HEAD"]),
        "dirty": bool(_git(["status", "--short"])),
        "dependency_versions": {
            "fastapi": fastapi.__version__,
            "pydantic": pydantic.VERSION,
            "sqlalchemy": sqlalchemy.__version__,
            "alembic": alembic.__version__,
        },
        "note": (
            "peer branches are NOT part of this component; their "
            "contracts are inspected read-only at the SHAs recorded in "
            "docs/contract-catalogue.md and docs/integration-manifest.md"
        ),
    }


class Harness:
    """Collects check outcomes; failures aggregate into the exit code."""

    def __init__(self) -> None:
        self.results: list[dict[str, Any]] = []

    def record(self, name: str, status: str, detail: str = "") -> None:
        self.results.append(
            {"check": name, "status": status, "detail": detail[:300]}
        )

    def expect(self, name: str, condition: bool, detail: str = "") -> bool:
        self.record(name, "pass" if condition else "fail", detail)
        return condition

    @property
    def failed(self) -> list[dict[str, Any]]:
        return [r for r in self.results if r["status"] == "fail"]


def run_harness(root: Path | None = None) -> dict[str, Any]:
    """Boot the real candidate and run every scenario check."""
    root = root or Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    harness = Harness()
    with tempfile.TemporaryDirectory() as tmp:
        from fastapi.testclient import TestClient

        from moneypulator.app import create_app
        from moneypulator.config import Settings

        database_url = f"sqlite:///{tmp}/harness.db"
        settings = Settings(
            _env_file=None,
            environment="test",
            database_url=database_url,
            secret_key="harness-run-not-a-real-secret",
            run_migrations=True,       # real migrations from clean DB
            files_root=f"{tmp}/files",
            ai_work_dir=f"{tmp}/ai",
            log_level="error",
        )

        # --- startup + migrations ---------------------------------- #
        app = create_app(settings)
        harness.expect("startup", app is not None, "create_app booted")

        from alembic.config import Config
        from alembic.script import ScriptDirectory
        from sqlalchemy import text

        cfg = Config(str(root / "alembic.ini"))
        cfg.set_main_option("script_location", str(root / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        harness.expect(
            "migrations_single_head",
            len(heads) == 1,
            f"graph heads: {heads}",
        )
        engine = app.state.session_factory().get_bind()
        with engine.connect() as conn:
            version = [r[0] for r in conn.execute(
                text("SELECT version_num FROM alembic_version")
            )]
        harness.expect(
            "migrations_upgraded_to_intended_head",
            version == heads,
            f"alembic_version={version} graph_heads={heads}",
        )

        client = TestClient(app)

        # --- health ------------------------------------------------- #
        live = client.get("/health/live")
        harness.expect(
            "health_live", live.status_code == 200, str(live.status_code)
        )
        ready = client.get("/health/ready")
        component_list = (
            ready.json().get("components", []) if ready.status_code == 200
            else []
        )
        components = {c["name"]: c for c in component_list}
        db_state = components.get("database", {}).get("status")
        harness.expect(
            "health_ready_database_operational",
            ready.status_code == 200 and db_state == "operational",
            f"ready={ready.status_code} database={db_state}",
        )
        # AI provider state: recorded, honestly, whatever it is - the
        # harness never demands a specific provider state, only a known
        # vocabulary value.
        ai_state = components.get("ai_providers", {}).get("status", "absent")
        harness.expect(
            "health_ready_ai_state_honest",
            ai_state in {
                "operational", "degraded", "unconfigured", "unavailable",
                "absent",
            },
            f"ai_providers={ai_state}",
        )

        # --- auth --------------------------------------------------- #
        harness.expect(
            "auth_rejected_without_token",
            client.get("/api/v1/memories").status_code == 401,
        )
        from moneypulator.events.ambient import bind_session

        sec = app.state.security
        with app.state.session_factory() as db:
            with bind_session(db):
                user = sec.create_user(db, username="harness-user")
                _key, token = sec.create_api_key(
                    db, user_id=user.id, label="harness"
                )
            db.commit()
        headers = {"Authorization": f"Bearer {token}"}
        whoami = client.get("/api/v1/auth/whoami", headers=headers)
        harness.expect(
            "auth_whoami",
            whoami.status_code == 200
            and whoami.json()["user_id"] == user.id,
        )

        # --- tool invocation (real execution + durable trace) ------- #
        invoke = client.post(
            "/api/v1/tools/math.evaluate/invoke", headers=headers,
            json={"input": {"expression": "6*7"}},
        )
        harness.expect(
            "tool_invocation_real",
            invoke.status_code == 200
            and invoke.json()["output"]["value"] == 42.0,
            invoke.text[:120],
        )
        with app.state.session_factory() as db:
            from sqlalchemy import select

            from moneypulator.db.models import ToolExecution
            rows = list(db.scalars(select(ToolExecution).where(
                ToolExecution.tool_name == "math.evaluate",
                ToolExecution.principal_user_id == user.id,
            )))
            harness.expect(
                "tool_trace_durable",
                bool(rows) and rows[-1].output["value"] == 42.0,
            )

        # --- file intake round-trip (real bytes) -------------------- #
        upload = client.post(
            "/api/v1/files", headers=headers,
            files={"file": ("terms.txt", b"harness terms: lot size 100000")},
        )
        harness.expect("file_intake_upload", upload.status_code == 201)
        if upload.status_code == 201:
            file_id = upload.json()["file_id"]
            extracted = client.post(
                "/api/v1/tools/file.document.extract/invoke",
                headers=headers, json={"input": {"file_id": file_id}},
            )
            harness.expect(
                "file_extraction_round_trip",
                extracted.status_code == 200
                and any(
                    "lot size" in line.get("text", "")
                    for line in extracted.json()["output"]["lines"]
                ),
                extracted.text[:120],
            )

        # --- stream surface (data-driven; honest about absence) ----- #
        spec_paths = set(app.openapi()["paths"])
        if "/api/v1/market/stream" in spec_paths:
            # Present on the integration candidate (Eurelia merged):
            # exercise subscribe/status through the tool registry.
            subscribe = client.post(
                "/api/v1/tools/market.stream.subscribe/invoke",
                headers=headers,
                json={"input": {"instrument": "BTCUSDT", "timeframe": "1m"}},
            )
            harness.record(
                "stream_surface",
                "pass" if subscribe.status_code in (200, 202, 503)
                else "fail",
                f"subscribe={subscribe.status_code} (503 = provider "
                "honestly unconfigured)",
            )
            status = client.post(
                "/api/v1/tools/market.stream.status/invoke",
                headers=headers, json={"input": {}},
            )
            harness.expect(
                "stream_status_contract",
                status.status_code in (200, 503),
                f"status={status.status_code}",
            )
        else:
            harness.record(
                "stream_surface",
                "absent",
                "GET /api/v1/market/stream is not part of this component "
                "(peer contract: Eurelia, see docs/contract-catalogue.md); "
                "the harness records its absence rather than faking it",
            )

        # --- failure paths ------------------------------------------ #
        missing_tool = client.post(
            "/api/v1/tools/does.not.exist/invoke", headers=headers,
            json={"input": {}},
        )
        harness.expect(
            "failure_unknown_tool_404",
            missing_tool.status_code == 404,
        )
        big = b"x" * (settings.files_max_bytes + 1)
        oversize = client.post(
            "/api/v1/files", headers=headers,
            files={"file": ("big.txt", big)},
        )
        harness.expect(
            "failure_oversized_upload_rejected",
            oversize.status_code == 422,
            f"status={oversize.status_code}",
        )
        # cross-user isolation spot check
        with app.state.session_factory() as db:
            with bind_session(db):
                other = sec.create_user(db, username="harness-other")
                _k2, token2 = sec.create_api_key(
                    db, user_id=other.id, label="harness-other"
                )
            db.commit()
        foreign = client.get(
            f"/api/v1/files/{upload.json().get('file_id', 'fil_x')}",
        ) if upload.status_code == 201 else None
        headers2 = {"Authorization": f"Bearer {token2}"}
        cross = (
            client.post(
                "/api/v1/tools/file.document.extract/invoke",
                headers=headers2,
                json={"input": {
                    "file_id": upload.json()["file_id"]
                }},
            )
            if upload.status_code == 201
            else None
        )
        harness.expect(
            "failure_cross_user_isolated",
            cross is not None and cross.status_code == 404,
            f"foreign extract={cross.status_code if cross is not None else 'n/a'}",
        )
        del foreign
        # broker-gated order submission is honestly unavailable
        order = client.post(
            "/api/v1/tools/demo.order.submit/invoke", headers=headers,
            json={"input": {
                "demo_account_id": "dmo_harness", "instrument": "EURUSD",
                "side": "buy", "type": "market", "quantity": "0.1",
            }},
        )
        harness.expect(
            "failure_order_submission_honest_state",
            order.status_code in (404, 503),
            f"status={order.status_code} "
            f"code={order.json().get('error', {}).get('code')}",
        )

    # --- capability report (Mission 07): exact, from the live app --- #
    descriptors = app.state.tools.list_descriptors()
    permission_map = {
        d.name: sorted(d.required_permissions) for d in descriptors
    }
    roster_view = []
    try:
        roster_view = app.state.ai_router.list_models()
    except Exception:  # noqa: BLE001 - absent AI stack stays absent
        roster_view = []
    provider_states = [
        {
            "model_id": m["model_id"],
            "governance_state": m["governance_state"],
            "verified_free": m["verified_free"],
            "stale": m["stale"],
            "free_tier": m["free_tier"],
        }
        for m in roster_view
    ]
    frontend_dir = root / "frontend"
    frontend = (
        {
            "present": True,
            "package_json": (frontend_dir / "package.json").exists(),
            "gates": "npm run lint && npm run typecheck && "
                     "npx vitest run && npm run build  (run inside "
                     "frontend/ - opt-in for this harness)",
        }
        if frontend_dir.is_dir()
        else {
            "present": False,
            "note": "no frontend/ directory on this candidate - "
                    "reported absent, never faked",
        }
    )
    e2e = {"present": False, "note": "no e2e surface on this candidate"}
    if frontend_dir.is_dir():
        e2e_dir = frontend_dir / "e2e"
        package_json = frontend_dir / "package.json"
        has_script = False
        if package_json.exists():
            try:
                has_script = bool(
                    json.loads(package_json.read_text())
                    .get("scripts", {})
                    .get("e2e")
                )
            except json.JSONDecodeError:
                has_script = False
        if e2e_dir.is_dir() and any(e2e_dir.iterdir()) and has_script:
            e2e = {
                "present": True,
                "runner": "npm run e2e (inside frontend/)",
                "note": (
                    "E2E against a real backend is opt-in and NOT run "
                    "by this harness; run it on the candidate"
                ),
            }

    identity = component_identity(root)
    return {
        "identity": identity,
        "capabilities": {
            "migration_head_count": len(heads),
            "migration_heads": heads,
            "registered_tools": len(descriptors),
            "permission_map": permission_map,
            "provider_states": provider_states,
            "frontend": frontend,
            "e2e": e2e,
            "live_provider_checks": (
                "OPT-IN, NOT RUN by this harness "
                "(MONEYPULATOR_LIVE_TESTS=1 pytest tests/test_ai_live.py "
                "tests/test_market_live.py) - the harness never "
                "substitutes a fixture for a live provider"
            ),
        },
        "checks": harness.results,
        "summary": {
            "total": len(harness.results),
            "passed": sum(1 for r in harness.results if r["status"] == "pass"),
            "absent": sum(1 for r in harness.results if r["status"] == "absent"),
            "failed": len(harness.failed),
        },
        "ok": not harness.failed,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--candidate", metavar="PATH", default=None,
        help="explicit candidate checkout to run against (default: the "
             "repository this script lives in)",
    )
    args = parser.parse_args(argv)
    root = Path(args.candidate).resolve() if args.candidate else None
    report = run_harness(root)
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        ident = report["identity"]
        print(f"component: {ident['component']} @ {ident['commit']}"
              f" (branch {ident['branch']}, dirty={ident['dirty']})")
        caps = report.get("capabilities", {})
        print(f"migration heads: {caps.get('migration_head_count')} "
              f"{caps.get('migration_heads', [])}")
        print(f"registered tools: {caps.get('registered_tools')}")
        print(f"provider roster: {caps.get('provider_states')}")
        print(f"frontend: {caps.get('frontend')}")
        print(f"e2e: {caps.get('e2e')}")
        for tool, perms in sorted(
            caps.get("permission_map", {}).items()
        ):
            print(f"  tool {tool}: {','.join(perms) or '(none)'}")
        for check in report["checks"]:
            print(f"  [{check['status']:^7}] {check['check']}")
        summary = report["summary"]
        print(
            f"summary: {summary['passed']} passed, "
            f"{summary['absent']} absent (honest), {summary['failed']} failed"
        )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
