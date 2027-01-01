#!/usr/bin/env python3
"""Focused market-layer regression runner for the INTEGRATION CANDIDATE.

Mission 09 created this runner; Mission 10 fixes F2: the acceptance rule
is MIGRATION ANCESTRY, never exact-head equality. A legitimate merge
revision on the unified candidate creates a new head — an equality
assertion on any single head is an integration trap. The rule now:

  the candidate has EXACTLY ONE effective Alembic head, and the required
  ancestor revision `b2d3e4f5a6c7` (the Mission 09 market-safety
  baseline: order-idempotency arbiter + risk_limits precision widening)
  exists in the candidate's revision graph and is an ANCESTOR of that
  single head.

Also verified against the ACTUAL DATABASE (not the files alone): the
alembic_version is the effective head (DB upgraded; unknown migration
IDs refused), the required market tables exist, the partial unique
index `uq_orders_user_idempotency` exists (UNIQUE + WHERE
idempotency_key IS NOT NULL), the risk_limits percent columns carry
precision >= 8 with scale 4, and `alembic check` proves models<->head
drift is clean.

    python scripts/market_regression.py --root /path/to/candidate \
        [--db-url postgresql://user@host/db] \
        [--python /path/to/candidate/.venv/bin/python] \
        [--json /path/to/report.json] \
        [--skip-suites]

`--skip-suites` validates ONLY the acceptance stages (pre-flight,
ancestry, migrations, DB schema proof, app smoke) — for wiring checks;
it never reports suites as passed. The default run executes the eight
focused pytest suites from the candidate's own tree (cache/bytecode
redirected to a temp dir — the candidate tree is never written to).

Nothing here merges, pushes or modifies any branch; it only reads the
candidate tree and runs tests. Required migration chain (ancestry):
fdd0a4f2b791 -> 1c9198287f6e -> be943b9f6cd8 -> a1f2c4d7e8b9 ->
b2d3e4f5a6c7. Required market tables: market_observations,
demo_accounts, orders, paper_fills, positions, risk_limits,
demo_missions, alert_rules.

JSON report fields (see docs/integration-readiness.md): candidate
{root, full SHA, python, source resolution}, db {engine, masked
identity, alembic_version}, alembic {effective heads, required
ancestor, ancestry proof, required chain}, schema {tables, partial
unique index proof, risk_limits precision}, suites {per-suite status,
exit code, count}, steps {per-stage ok/detail}, green.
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

REQUIRED_ANCESTOR = "b2d3e4f5a6c7"
REQUIRED_CHAIN = [
    "fdd0a4f2b791",
    "1c9198287f6e",
    "be943b9f6cd8",
    "a1f2c4d7e8b9",
    "b2d3e4f5a6c7",
]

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

REQUIRED_INDEX = {
    "name": "uq_orders_user_idempotency",
    "table": "orders",
    "unique": True,
    "partial_where": "idempotency_key IS NOT NULL",
    "columns": ["user_id", "idempotency_key"],
}

RISK_LIMITS_PCT = ["max_risk_per_trade_pct", "max_daily_loss_pct",
                   "max_equity_drawdown_pct"]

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


# --------------------------------------------------------------------------- #
# Validation functions (importable — regression-tested directly by
# tests/test_market_regression_runner.py; alembic/sqlalchemy imports are
# lazy so the runner itself stays stdlib-only for the orchestration path).
# --------------------------------------------------------------------------- #

def load_script_directory(root: str):
    """Alembic ScriptDirectory for the candidate at `root`.

    Raises (caller reports honestly) on a broken revision graph — a
    revision file referencing an unknown down_revision is an unknown
    migration ID and must be refused, never papered over."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config()
    cfg.set_main_option("script_location", str(pathlib.Path(root) / "alembic"))
    return ScriptDirectory.from_config(cfg)


def revision_graph(script) -> dict[str, tuple[str, ...]]:
    """revision id -> tuple of its down_revision ids (merge revisions
    have tuples; the initial revision has an empty tuple)."""
    graph: dict[str, tuple[str, ...]] = {}
    for rev in script.walk_revisions():
        down = rev.down_revision
        if down is None:
            downs: tuple[str, ...] = ()
        elif isinstance(down, tuple):
            downs = tuple(down)
        else:
            downs = (str(down),)
        graph[str(rev.revision)] = downs
    return graph


def ancestor_walk(graph: dict[str, tuple[str, ...]], head: str) -> set[str]:
    """All revisions reachable from `head` via down_revision links
    (walks THROUGH merge revisions' tuple parents)."""
    seen: set[str] = set()
    stack = [head]
    while stack:
        rev = stack.pop()
        if rev in seen:
            continue
        seen.add(rev)
        stack.extend(graph.get(rev, ()))
    return seen


def validate_alembic_ancestry(root: str) -> dict:
    """The F2 fix: ancestry, never exact-head equality.

    Accepts: exactly one effective head; REQUIRED_ANCESTOR in the
    revision graph AND an ancestor of that head; every REQUIRED_CHAIN
    revision likewise present and ancestral.
    Refuses: multiple effective heads, missing ancestry, unknown
    migration ids (broken graph). NO permissive string comparison —
    the graph is walked."""
    out: dict = {
        "ok": False,
        "effective_heads": [],
        "required_ancestor": REQUIRED_ANCESTOR,
        "required_in_graph": False,
        "required_is_ancestor": False,
        "required_chain_present": {},
        "ancestry_proof": {},
        "problems": [],
    }
    try:
        script = load_script_directory(root)
    except Exception as exc:  # noqa: BLE001 - honest refusal detail
        out["problems"].append(
            f"revision graph unreadable (unknown migration id / broken "
            f"chain): {type(exc).__name__}: {exc}"[:300])
        return out
    try:
        heads = [str(h) for h in script.get_heads()]
    except Exception as exc:  # noqa: BLE001
        out["problems"].append(f"heads unreadable: {exc}"[:200])
        return out
    out["effective_heads"] = heads
    graph = revision_graph(script)
    if len(heads) != 1:
        out["problems"].append(
            f"multiple effective heads ({len(heads)}): {sorted(heads)} - "
            "a merge revision must join them before regression")
        return out
    head = heads[0]
    ancestors = ancestor_walk(graph, head)
    out["required_in_graph"] = REQUIRED_ANCESTOR in graph
    out["required_is_ancestor"] = REQUIRED_ANCESTOR in ancestors
    out["ancestry_proof"] = {
        "head": head,
        "ancestor_count": len(ancestors),
        "required_distance": _distance(graph, head, REQUIRED_ANCESTOR),
    }
    for rev in REQUIRED_CHAIN:
        out["required_chain_present"][rev] = (
            rev in graph and rev in ancestors)
    if REQUIRED_ANCESTOR not in graph:
        out["problems"].append(
            f"required ancestor {REQUIRED_ANCESTOR} not in the candidate's "
            "revision graph (unrelated branch)")
    elif REQUIRED_ANCESTOR not in ancestors:
        out["problems"].append(
            f"required ancestor {REQUIRED_ANCESTOR} is in the graph but "
            f"NOT an ancestor of the effective head {head} (pre-M09 or "
            "divergent branch)")
    for rev, present in out["required_chain_present"].items():
        if not present:
            out["problems"].append(
                f"required chain revision {rev} missing from ancestry")
    out["ok"] = not out["problems"]
    return out


def _distance(graph: dict[str, tuple[str, ...]], head: str,
              target: str) -> int | None:
    """Shortest number of down_revision hops from head to target."""
    if head == target:
        return 0
    frontier = {head}
    hops = 0
    while frontier:
        hops += 1
        nxt: set[str] = set()
        for rev in frontier:
            for parent in graph.get(rev, ()):
                if parent == target:
                    return hops
                nxt.add(parent)
        frontier = nxt
        if not frontier:
            break
    return None


def validate_database(db_url: str, root: str) -> dict:
    """Schema proofs against the ACTUAL database (never the files alone):
    alembic_version == the single effective head (DB upgraded; unknown
    migration ids refused), required market tables, the partial unique
    index (UNIQUE + WHERE idempotency_key IS NOT NULL), and the
    risk_limits percent precision >= 8, scale 4."""
    from sqlalchemy import text
    from sqlalchemy.engine import Engine, create_engine

    out: dict = {
        "ok": False,
        "engine": db_url.split(":", 1)[0],
        "alembic_version": None,
        "tables": [],
        "missing_tables": [],
        "index_proof": {},
        "risk_limits_pct_precision": {},
        "problems": [],
    }
    ancestry = validate_alembic_ancestry(root)
    out["effective_heads"] = ancestry["effective_heads"]
    if not ancestry["ok"]:
        out["problems"].append("ancestry invalid - refusing before DB proof")
        return out
    engine: Engine = create_engine(db_url)
    with engine.connect() as conn:
        try:
            rows = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).fetchall()
        except Exception as exc:  # noqa: BLE001
            out["problems"].append(
                f"alembic_version unreadable (database not upgraded?): "
                f"{type(exc).__name__}"[:200])
            return out
        versions = [r[0] for r in rows]
        out["alembic_version"] = versions
        graph_ok = True
        for v in versions:
            if v not in _graph_cache(root):
                out["problems"].append(
                    f"alembic_version row '{v}' is an UNKNOWN migration id "
                    "(not in the candidate's revision graph)")
                graph_ok = False
        if graph_ok and versions != ancestry["effective_heads"]:
            out["problems"].append(
                f"database not upgraded to the effective head: alembic_"
                f"version {versions} != {ancestry['effective_heads']}")

        if out["engine"] == "sqlite":
            tables = [r[0] for r in conn.execute(text(
                "SELECT name FROM sqlite_master WHERE type='table'"))]
        else:
            tables = [r[0] for r in conn.execute(text(
                "SELECT tablename FROM pg_tables "
                "WHERE schemaname='public'"))]
        out["tables"] = sorted(tables)
        out["missing_tables"] = [t for t in MARKET_TABLES
                                 if t not in tables]

        idx = out["index_proof"]
        if out["engine"] == "sqlite":
            sql_row = conn.execute(text(
                "SELECT sql FROM sqlite_master "
                "WHERE name = :n"), {"n": REQUIRED_INDEX["name"]}).fetchall()
            ddl = sql_row[0][0] if sql_row else None
            cols = [r[2] for r in conn.execute(text(
                "PRAGMA index_info(uq_orders_user_idempotency)"))]
        else:
            ddl_row = conn.execute(text(
                "SELECT indexdef FROM pg_indexes "
                "WHERE indexname = :n"), {"n": REQUIRED_INDEX["name"]}
            ).fetchall()
            ddl = ddl_row[0][0] if ddl_row else None
            cols = [r[0] for r in conn.execute(text(
                "SELECT a.attname FROM pg_index i "
                "JOIN pg_attribute a ON a.attrelid = i.indrelid "
                "AND a.attnum = ANY(i.indkey) "
                "WHERE i.indexrelid = (SELECT oid FROM pg_class "
                "WHERE relname = :n)"), {"n": REQUIRED_INDEX["name"]})]
        idx["ddl_present"] = ddl is not None
        if ddl is None:
            out["problems"].append(
                f"required index {REQUIRED_INDEX['name']} MISSING from the "
                "database (idempotency arbiter absent)")
        else:
            ddl_up = str(ddl).upper()
            idx["unique"] = "UNIQUE" in ddl_up
            idx["partial_where"] = (
                "idempotency_key IS NOT NULL" in str(ddl)
            )
            idx["columns"] = sorted(cols)
            if not idx["unique"]:
                out["problems"].append("idempotency index is NOT unique")
            if not idx["partial_where"]:
                out["problems"].append(
                    "idempotency index is not partial "
                    "(WHERE idempotency_key IS NOT NULL)")
            if idx["columns"] != sorted(REQUIRED_INDEX["columns"]):
                out["problems"].append(
                    f"idempotency index columns {idx['columns']} != "
                    f"{sorted(REQUIRED_INDEX['columns'])}")

        precision = out["risk_limits_pct_precision"]
        if out["engine"] == "sqlite":
            infos = {r[1]: r[2] for r in conn.execute(text(
                "PRAGMA table_info(risk_limits)"))}
            for col in RISK_LIMITS_PCT:
                declared = (infos.get(col) or "")
                precision[col] = declared
                if "8" not in declared.replace(" ", ""):
                    out["problems"].append(
                        f"risk_limits.{col} declared '{declared}' - the "
                        "precision widening is NOT present (expected "
                        "NUMERIC(8, 4))")
        else:
            for col in RISK_LIMITS_PCT:
                row = conn.execute(text(
                    "SELECT numeric_precision, numeric_scale FROM "
                    "information_schema.columns WHERE table_name = "
                    "'risk_limits' AND column_name = :c"), {"c": col}).fetchall()
                if not row:
                    out["problems"].append(
                        f"risk_limits.{col} missing on PostgreSQL")
                    continue
                prec, scale = int(row[0][0]), int(row[0][1])
                precision[col] = f"NUMERIC({prec},{scale})"
                if prec < 8 or scale != 4:
                    out["problems"].append(
                        f"risk_limits.{col} is NUMERIC({prec},{scale}) - "
                        "the precision widening is NOT present "
                        "(100.0 would overflow)")
    engine.dispose()
    out["ok"] = not out["problems"]
    return out


_GRAPH_CACHE: dict[str, dict[str, tuple[str, ...]]] = {}


def _graph_cache(root: str) -> dict[str, tuple[str, ...]]:
    root_key = str(pathlib.Path(root).resolve() / "alembic")
    if root_key not in _GRAPH_CACHE:
        _GRAPH_CACHE[root_key] = revision_graph(
            load_script_directory(root))
    return _GRAPH_CACHE[root_key]


# --------------------------------------------------------------------------- #
# The candidate-side payload (runs with the CANDIDATE'S python): migrates
# the DB, validates ancestry + drift + schema via THIS module (loaded
# from the candidate's own tree), runs the app smoke, prints JSON.
# --------------------------------------------------------------------------- #

SMOKE_PAYLOAD = r"""
import json, sys, pathlib
runner_path, root, db_url = sys.argv[1], sys.argv[2], sys.argv[3]
root = str(pathlib.Path(root).resolve())
sys.path.insert(0, str(pathlib.Path(runner_path).parent))
import importlib.util
spec = importlib.util.spec_from_file_location("market_regression", runner_path)
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)

out = {"migrated": False, "drift_check": "n/a", "smoke": {}, "error": None}
try:
    # Ancestry FIRST (the F2 rule): refuse multiple heads / missing
    # ancestry / unknown ids BEFORE any database work - a multi-head
    # candidate must be refused for the merge-revision reason, never as
    # an alembic upgrade crash.
    out["ancestry"] = mr.validate_alembic_ancestry(root)
    if not out["ancestry"]["ok"]:
        print("REGRESSION_JSON_START")
        print(json.dumps(out))
        print("REGRESSION_JSON_END")
        raise SystemExit(0)
    from moneypulator.app import create_app, run_migrations
    run_migrations(db_url)
    out["migrated"] = True
    from alembic import command
    from alembic.config import Config
    cfg = Config(str(root) + "/alembic.ini")
    cfg.set_main_option("script_location", str(root) + "/alembic")
    cfg.attributes["db_url"] = db_url
    command.check(cfg)
    out["drift_check"] = "clean"
    out["db_schema"] = mr.validate_database(db_url, root)

    from moneypulator.config import Settings
    settings = Settings(environment="test", database_url=db_url,
                        secret_key="regression-secret-0123456789abcdef",
                        run_migrations=False, log_level="error")
    app = create_app(settings)
    smoke = out["smoke"]
    with app.state.session_factory() as db:
        sec = app.state.security
        user = sec.create_user(db, username="regression-captain", role="admin")
        _key, token = sec.create_api_key(db, user_id=user.id,
                                         label="regression")
        db.commit()
    headers = {"Authorization": "Bearer " + token}
    from fastapi.testclient import TestClient
    with TestClient(app) as client:
        smoke["health_live"] = client.get("/health/live").status_code
        smoke["health_ready"] = client.get("/health/ready").status_code
        smoke["whoami"] = client.get("/api/v1/auth/whoami",
                                     headers=headers).status_code
        r = client.get("/api/v1/tools", headers=headers)
        data = r.json()
        items = data if isinstance(data, list) else data.get("items", [])
        smoke["tools"] = sorted(t["name"] for t in items)
    required = ["market.quote", "market.candles", "market.health",
                "market.observations", "market.stream.subscribe",
                "market.stream.unsubscribe", "market.stream.status",
                "demo.order.submit", "demo.mission.create"]
    smoke["tools_missing"] = [t for t in required
                              if t not in smoke["tools"]]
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


def _git_sha(root: pathlib.Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0:
            return proc.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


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
    parser.add_argument("--skip-suites", action="store_true",
                        help="validate ONLY the acceptance stages "
                             "(pre-flight, ancestry, migrations, DB schema "
                             "proof, app smoke); suites are not run and not "
                             "reported as passed")
    args = parser.parse_args(argv)

    root = pathlib.Path(args.root).resolve()
    report: dict = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "candidate": {
            "root": str(root),
            "sha": _git_sha(root),
            "python": None,
            "source_resolution": None,
        },
        "db": {"engine": None, "identity_masked": None},
        "alembic": {},
        "schema": {},
        "steps": [],
        "suites": {},
        "green": False,
    }
    state = {"ok": True}

    def step(name: str, ok: bool, detail: str) -> None:
        report["steps"].append(
            {"step": name, "ok": ok, "detail": detail[:4000]})
        flag = "OK  " if ok else "FAIL"
        first = detail.splitlines()[0][:160] if detail else ""
        print(f"[{flag}] {name}\n       {first}")
        if not ok:
            state["ok"] = False

    # ---- 1. pre-flight -------------------------------------------------- #
    missing = [p for p in ("src/moneypulator", "alembic", "tests")
               if not (root / p).exists()]
    python = None
    if missing:
        step("pre-flight", False,
             "candidate root missing: " + ", ".join(missing))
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
        report["candidate"]["python"] = python
        report["candidate"]["source_resolution"] = resolved
        if rc != 0:
            step("pre-flight", False,
                 f"import moneypulator failed (rc={rc}): {out[-300:]}")
        elif not resolved.startswith(str(root)):
            step("pre-flight", False,
                 f"moneypulator resolves to {resolved} - NOT under --root "
                 f"{root}. Point --python at the candidate's own venv "
                 "(an editable install of another checkout would silently "
                 "test the wrong tree).")
        else:
            step("pre-flight", True, f"moneypulator resolves to {resolved}")

    # ---- 2-4. ancestry + migrations + DB schema + smoke (candidate side) - #
    db_url = args.db_url
    if state["ok"]:
        if not db_url:
            tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="mreg-"))
            db_url = f"sqlite:///{tmpdir}/candidate.db"
        report["db"]["engine"] = db_url.split(":", 1)[0]
        report["db"]["identity_masked"] = _mask(db_url)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        runner_self = str(pathlib.Path(__file__).resolve())
        rc, out = _run([python, "-c", SMOKE_PAYLOAD, runner_self,
                        str(root), db_url], cwd=root, env=env)
        payload = {}
        if "REGRESSION_JSON_START" in out:
            block = out.split("REGRESSION_JSON_START")[1]
            block = block.split("REGRESSION_JSON_END")[0].strip()
            try:
                payload = json.loads(block)
            except json.JSONDecodeError:
                payload = {"error": "payload not parseable"}
        ancestry = payload.get("ancestry") or {}
        db_schema = payload.get("db_schema") or {}
        report["alembic"] = {
            "effective_heads": ancestry.get("effective_heads"),
            "required_ancestor": REQUIRED_ANCESTOR,
            "ancestry_proof": ancestry.get("ancestry_proof"),
            "required_chain_present": ancestry.get("required_chain_present"),
            "alembic_version": db_schema.get("alembic_version"),
        }
        report["schema"] = {
            "missing_tables": db_schema.get("missing_tables"),
            "index_proof": db_schema.get("index_proof"),
            "risk_limits_pct_precision":
                db_schema.get("risk_limits_pct_precision"),
        }
        problems: list[str] = []
        ancestry_ok = bool(ancestry.get("ok"))
        if ancestry_ok and not payload.get("migrated"):
            # Ancestry valid but the DB never reached head: a real
            # migration failure. (Invalid ancestry exits BEFORE
            # migrations - not an extra problem, the refusal is the
            # ancestry one.)
            problems.append("migrations failed to reach head")
        if payload.get("error"):
            problems.append(f"payload error: {payload['error']}")
        for anc_problem in ancestry.get("problems", []):
            problems.append(f"ancestry: {anc_problem}")
        smoke = payload.get("smoke") or {}
        if ancestry_ok and payload.get("migrated"):
            # DB/schema/drift/smoke checks only apply once migrations ran.
            for db_problem in db_schema.get("problems", []):
                problems.append(f"db: {db_problem}")
            if payload.get("drift_check") != "clean":
                problems.append(f"migration drift: {payload.get('drift_check')}")
            if smoke.get("health_live") != 200:
                problems.append(f"health/live {smoke.get('health_live')}")
            if smoke.get("health_ready") != 200:
                problems.append(f"health/ready {smoke.get('health_ready')}")
            if smoke.get("whoami") != 200:
                problems.append(f"whoami {smoke.get('whoami')}")
            if smoke.get("tools_missing"):
                problems.append("tools missing: "
                                + ", ".join(smoke["tools_missing"]))
        detail = (
            f"db {report['db']['identity_masked']} engine "
            f"{report['db']['engine']}; heads "
            f"{ancestry.get('effective_heads')}; required "
            f"{REQUIRED_ANCESTOR} ancestor-of-head="
            f"{ancestry.get('required_is_ancestor')}; alembic_version="
            f"{db_schema.get('alembic_version')}; drift "
            f"{payload.get('drift_check')}; index "
            f"{(db_schema.get('index_proof') or {}).get('ddl_present')}; "
            f"tables missing {db_schema.get('missing_tables') or 'none'}; "
            f"health {smoke.get('health_live')}/{smoke.get('health_ready')} "
            f"whoami {smoke.get('whoami')}; tools missing "
            f"{smoke.get('tools_missing') or 'none'}"
        )
        if problems:
            detail += "\nPROBLEMS: " + "; ".join(problems)
        step("ancestry+migrations+db+smoke", not problems, detail)
        if problems:
            state["ok"] = False

    # ---- 5. focused pytest suites ---------------------------------------- #
    if state["ok"] and not args.skip_suites:
        cache = pathlib.Path(tempfile.mkdtemp(prefix="mreg-pytest-"))
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPYCACHEPREFIX"] = str(cache / "pycache")
        for name, relpath in SUITES.items():
            path = root / relpath
            if not path.exists():
                report["suites"][name] = {
                    "status": "MISSING", "path": relpath}
                step(f"suite:{name}", False,
                     f"{relpath} absent from the candidate - the market "
                     "regression suites must be part of the integration")
                continue
            cmd = [python, "-m", "pytest", relpath,
                   "-p", "no:cacheprovider", "--basetemp",
                   str(cache / name)]
            rc, out = _run(cmd, cwd=root, env=env, timeout=1200)
            tail = ([line for line in out.strip().splitlines()
                     if line.strip()] or ["(no output)"])[-1]
            green = rc == 0
            report["suites"][name] = {
                "status": "passed" if green else "failed",
                "exit": rc, "summary": tail,
            }
            step(f"suite:{name}", green, tail)
        shutil.rmtree(cache, ignore_errors=True)

    # ---- summary --------------------------------------------------------- #
    report["green"] = bool(state["ok"])
    report["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                           time.gmtime())
    verdict = ("GREEN - candidate passes the focused market regression"
               if state["ok"] else
               "RED - see the failing steps above"
               + (" (stages only; suites not run)" if args.skip_suites
                  and state["ok"] else ""))
    print(f"\n=== market regression: {verdict} ===")
    if args.json:
        outpath = pathlib.Path(args.json)
        outpath.parent.mkdir(parents=True, exist_ok=True)
        outpath.write_text(json.dumps(report, indent=2))
        print(f"full report: {outpath}")
    return 0 if state["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
