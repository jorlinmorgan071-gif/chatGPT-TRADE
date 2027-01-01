#!/usr/bin/env python3
"""Focused market-layer regression runner for the INTEGRATION CANDIDATE.

Mission 09, workstream 5: a single command the integration captain runs
AFTER lead approval, against a checkout of the integrated candidate
tree - proving the market layer (providers, SSE, paper venue, B7/auth
concurrency safety, idempotency arbiter) behaves on the candidate
WITHOUT any merge being performed by this script.

    python scripts/market_regression.py --root /path/to/candidate \
        [--db-url postgresql://user@host/db] \
        [--python /path/to/candidate/.venv/bin/python] \
        [--json /path/to/report.json]

What it proves, in order (each step printed, JSON at the end):

  1. PRE-FLIGHT - the candidate root contains the platform
     (src/moneypulator, alembic/, tests/) and its python resolves
     `moneypulator` to the CANDIDATE'S OWN source (file path under
     --root). Refuses to run otherwise (an editable install of a
     DIFFERENT checkout would silently test the wrong tree).
  2. MIGRATIONS on --db-url - full alembic chain to head, `command.check`
     (models match head - raises on drift), prints the required head and
     the market-layer tables that must exist.
  3. APP SMOKE on --db-url - create_app + /health/live + /health/ready +
     authenticated whoami + tool catalogue (market.*/demo.*/stream tools
     present). DB credentials are MASKED everywhere.
  4. FOCUSED PYTEST SUITES (the candidate's own tests, run from the
     candidate root; cache/bytecode redirected to a temp dir - the
     candidate tree is never written to):
       B7/revocation matrix, paper safety (adversarial concurrency),
       paper PostgreSQL parity, market contracts, provider parity,
       streaming (SSE v2), stream replay integrity, PG market suite.

Exit code 0 only if EVERY step is green. Nothing here merges, pushes or
modifies any branch; it only reads the candidate tree and runs tests.

Required migration head (this runner's contract): b2d3e4f5a6c7
(chain ... -> be943b9f6cd8 -> a1f2c4d7e8b9 -> b2d3e4f5a6c7).
Required market tables: market_observations, demo_accounts, orders,
paper_fills, positions, risk_limits, demo_missions, alert_rules.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

REQUIRED_HEAD = "b2d3e4f5a6c7"

SUITES: dict[str, str] = {
    "b7-revocation": "tests/test_b7_revocation.py",
    "paper-safety": "tests/test_paper_safety.py",
    "paper-pg-parity": "tests/test_paper_pg.py",
    "market-contracts": "tests/test_market_data_contracts.py",
    "provider-parity": "tests/test_provider_parity.py",
    "streaming-sse": "tests/test_market_streaming.py",
    "stream-replay": "tests/test_stream_replay_integrity.py",
    "market-pg": "tests/test_postgres_market.py",
}

# The market-layer tables the integration DB must carry after head.
MARKET_TABLES = [
    "market_observations",
    "demo_accounts",
    "orders",
    "paper_fills",
    "positions",
    "risk_limits",
    "demo_missions",
    "alert_rules",
]

SMOKE_PAYLOAD = r"""
import json, sys
root = sys.argv[1]
db_url = sys.argv[2]
out = {"migrated": False, "head": None, "drift_check": "n/a",
       "tables": [], "health_live": None, "health_ready": None,
       "whoami": None, "tools": [], "tools_missing": [], "error": None}
try:
    from moneypulator.app import create_app, run_migrations
    run_migrations(db_url)
    out["migrated"] = True

    from alembic import command
    from alembic.config import Config
    cfg = Config(str(root) + "/alembic.ini")
    cfg.set_main_option("script_location", str(root) + "/alembic")
    cfg.attributes["db_url"] = db_url
    command.check(cfg)  # raises on models<->head drift
    out["drift_check"] = "clean"

    from alembic.script import ScriptDirectory
    out["head"] = ScriptDirectory(str(root) + "/alembic").get_current_head()

    from moneypulator.config import Settings
    from moneypulator.db.session import build_engine, build_session_factory
    settings = Settings(environment="test", database_url=db_url,
                        secret_key="regression-secret-0123456789abcdef",
                        run_migrations=False, log_level="error")
    app = create_app(settings)

    engine = build_engine(db_url)
    sf = build_session_factory(engine)
    with sf() as db:
        from sqlalchemy import text as _text
        if db_url.startswith("sqlite"):
            rows = db.execute(_text(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )).fetchall()
        else:
            rows = db.execute(_text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public'"
            )).fetchall()
        out["tables"] = sorted(r[0] for r in rows)

    with app.state.session_factory() as db2:
        sec = app.state.security
        user = sec.create_user(db2, username="regression-captain",
                               role="admin")
        _key, token = sec.create_api_key(
            db2, user_id=user.id, label="regression")
        db2.commit()
    headers = {"Authorization": "Bearer " + token}
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        out["health_live"] = client.get("/health/live").status_code
        out["health_ready"] = client.get("/health/ready").status_code
        out["whoami"] = client.get("/api/v1/auth/whoami",
                                  headers=headers).status_code
        r = client.get("/api/v1/tools", headers=headers)
        data = r.json()
        items = data if isinstance(data, list) else data.get("items", [])
        out["tools"] = sorted(t["name"] for t in items)
    required = ["market.quote", "market.candles", "market.health",
                 "market.observations", "market.stream.subscribe",
                 "market.stream.unsubscribe", "market.stream.status",
                 "demo.order.submit", "demo.mission.create"]
    out["tools_missing"] = [t for t in required if t not in out["tools"]]
    app.state.market_stream.stop()
except Exception as exc:  # noqa: BLE001 - honest report, never a crash
    out["error"] = f"{type(exc).__name__}: {exc}"[:500]
print("REGRESSION_JSON_START")
print(json.dumps(out))
print("REGRESSION_JSON_END")
"""


def _mask(url: str) -> str:
    """Mask credentials in a DB URL (never echo secrets)."""
    if "@" in url:
        scheme, _, rest = url.partition("://")
        creds, _, host = rest.rpartition("@")
        return f"{scheme}://***@{host}"
    return url


def _run(cmd: list[str], *, cwd: pathlib.Path, env: dict[str, str],
         timeout: int = 900) -> tuple[int, str]:
    proc = subprocess.run(
        cmd, cwd=str(cwd), env=env, capture_output=True, text=True,
        timeout=timeout,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Focused market-layer regression for the integration "
                    "candidate (read-only; never merges or writes into the "
                    "candidate tree).",
    )
    parser.add_argument("--root", required=True,
                        help="the candidate repository root")
    parser.add_argument("--db-url", default=None,
                        help="integration DB URL (default: fresh SQLite file "
                             "in a temp dir)")
    parser.add_argument("--python", default=None,
                        help="interpreter whose `moneypulator` resolves to "
                             "the candidate (default: root/.venv/bin/python, "
                             "else sys.executable)")
    parser.add_argument("--json", default=None,
                        help="write the full report to this JSON file")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root).resolve()
    report: dict = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(root),
        "steps": [],
        "green": False,
    }
    ok_all = True

    def step(name: str, ok: bool, detail: str) -> None:
        report["steps"].append(
            {"step": name, "ok": ok, "detail": detail[:4000]})
        flag = "OK  " if ok else "FAIL"
        print(f"[{flag}] {name}\n       {detail.splitlines()[0][:160] if detail else ''}")
        if not ok:
            nonlocal_ok[0] = False
    nonlocal_ok = [True]

    # ---- 1. pre-flight -------------------------------------------------- #
    missing = [p for p in ("src/moneypulator", "alembic", "tests")
               if not (root / p).exists()]
    if missing:
        step("pre-flight", False,
             "candidate root missing: " + ", ".join(missing))
        ok_all = False
    else:
        python = args.python or str(root / ".venv/bin/python")
        if not pathlib.Path(python).exists():
            python = sys.executable
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        code = ("import moneypulator, sys; "
                "print(moneypulator.__file__ or '<namespace>')")
        rc, out = _run([python, "-c", code], cwd=root, env=env)
        resolved = out.strip().splitlines()[-1] if rc == 0 else ""
        if rc != 0:
            step("pre-flight", False,
                 f"import moneypulator failed (rc={rc}): {out[-300:]}")
            ok_all = False
        elif not resolved.startswith(str(root)):
            step("pre-flight", False,
                 f"moneypulator resolves to {resolved} - NOT under --root "
                 f"{root}. Point --python at the candidate's own venv "
                 "(an editable install of another checkout would silently "
                 "test the wrong tree).")
            ok_all = False
        else:
            report["python"] = python
            step("pre-flight", True,
                 f"moneypulator resolves to {resolved}")

    # ---- 2+3. migrations + app smoke on the DB URL ---------------------- #
    db_url = args.db_url
    if ok_all:
        if not db_url:
            tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="mreg-"))
            db_url = f"sqlite:///{tmpdir}/candidate.db"
        report["db_url_masked"] = _mask(db_url)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        rc, out = _run([python, "-c", SMOKE_PAYLOAD, str(root), db_url],
                       cwd=root, env=env)
        payload = {}
        if "REGRESSION_JSON_START" in out:
            block = out.split("REGRESSION_JSON_START")[1]
            block = block.split("REGRESSION_JSON_END")[0].strip()
            try:
                payload = json.loads(block)
            except json.JSONDecodeError:
                payload = {"error": "payload not parseable"}
        if rc != 0 and not payload:
            step("migrations+smoke", False,
                 f"runner exited {rc}: {out[-400:]}")
            ok_all = False
        else:
            details = [
                f"db: {_mask(db_url)}",
                f"migrated to head: {payload.get('migrated')} "
                f"(required head {REQUIRED_HEAD}; candidate head "
                f"{payload.get('head')})",
                f"models<->head drift check: {payload.get('drift_check')}",
                "tables missing from the market layer: "
                + ", ".join(t for t in MARKET_TABLES
                            if t not in payload.get("tables", []))
                or "none",
                f"health/live: {payload.get('health_live')} "
                f"health/ready: {payload.get('health_ready')} "
                f"whoami: {payload.get('whoami')}",
                "tools missing: "
                + (", ".join(payload.get("tools_missing", [])) or "none"),
            ]
            problems = []
            if not payload.get("migrated"):
                problems.append("migration failed")
            if payload.get("head") != REQUIRED_HEAD:
                problems.append(
                    f"head {payload.get('head')} != required {REQUIRED_HEAD}")
            if payload.get("drift_check") != "clean":
                problems.append(f"drift: {payload.get('drift_check')}")
            miss_tbl = [t for t in MARKET_TABLES
                        if t not in payload.get("tables", [])]
            if miss_tbl:
                problems.append("missing tables: " + ", ".join(miss_tbl))
            if payload.get("health_live") != 200:
                problems.append(f"health/live {payload.get('health_live')}")
            if payload.get("health_ready") != 200:
                problems.append(f"health/ready {payload.get('health_ready')}")
            if payload.get("whoami") != 200:
                problems.append(f"whoami {payload.get('whoami')}")
            if payload.get("tools_missing"):
                problems.append("tools missing: "
                                + ", ".join(payload["tools_missing"]))
            if payload.get("error"):
                problems.append(f"error: {payload['error']}")
            step("migrations+smoke", not problems,
                 "; ".join(details) + ("\nPROBLEMS: " + "; ".join(problems)
                                      if problems else ""))
            if problems:
                ok_all = False
            report["smoke"] = payload

    # ---- 4. focused pytest suites ---------------------------------------- #
    if ok_all:
        cache = pathlib.Path(tempfile.mkdtemp(prefix="mreg-pytest-"))
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = str(cache / "pycache")
        suite_results = {}
        for name, relpath in SUITES.items():
            path = root / relpath
            if not path.exists():
                suite_results[name] = {"status": "MISSING", "path": relpath}
                ok_all = False
                step(f"suite:{name}", False,
                     f"{relpath} absent from the candidate - the market "
                     f"regression suites must be part of the integration")
                continue
            cmd = [python, "-m", "pytest", relpath,
                   "-p", "no:cacheprovider", "--basetemp",
                   str(cache / name)]
            rc, out = _run(cmd, cwd=root, env=env, timeout=1200)
            tail = [line for line in out.strip().splitlines()
                    if line.strip()][-1] if out.strip() else "(no output)"
            green = rc == 0
            suite_results[name] = {
                "status": "passed" if green else "failed",
                "exit": rc, "summary": tail,
            }
            step(f"suite:{name}", green, tail)
            if not green:
                ok_all = False
        report["suites"] = suite_results
        shutil.rmtree(cache, ignore_errors=True)

    # ---- summary --------------------------------------------------------- #
    report["green"] = ok_all
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                           time.gmtime())
    verdict = "GREEN - candidate passes the focused market regression" \
        if ok_all else "RED - see the failing steps above"
    print(f"\n=== market regression: {verdict} ===")
    if args.json:
        outpath = pathlib.Path(args.json)
        outpath.parent.mkdir(parents=True, exist_ok=True)
        outpath.write_text(json.dumps(report, indent=2))
        print(f"full report: {outpath}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
