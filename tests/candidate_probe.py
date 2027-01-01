"""Mission 09 §4: candidate-agnostic quant integration probe.

Runs as a SUBPROCESS inside ONE candidate root (a git worktree at an
exact SHA, or any directory with a Moneypulator app) and drives the four
directed flows through the candidate's REAL HTTP surface, printing a JSON
report:

- `tools`      : inventory of the quant tool families (registration,
                 scopes, statuses) — absent tools listed honestly;
- `chart_flow` : chart upload → file API → research.chart (when the
                 candidate has the file layer; otherwise the distinct
                 503 unavailable state is captured, never faked);
- `dataset_flow`: closed-candle CSV → dataset.csv → research.strategy;
- `sizing_flow` : authoritative InstrumentSpec → risk.sizing;
- `evidence`    : strategy.evaluate evidence shape (Zhimski vocabulary);
- `states`      : distinct failure states incl. 429 (rate limit forced).

Usage: python candidate_probe.py <case> [work_dir]
The caller (tests/test_candidate_pack_m09.py) supplies the candidate's
src via PYTHONPATH. The probe itself depends only on the candidate app.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path


def _settings(work_dir: str):
    from moneypulator.config import Settings

    return Settings(
        environment="test",
        database_url=f"sqlite:///{work_dir}/candidate.db",
        secret_key="candidate-probe-secret-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1000,        # flows need room; 429 forced
        rate_limit_window_seconds=60,    # with a dedicated credential
        log_level="warning",
        tool_timeout_seconds=60.0,
    )


def _make_user(app, username: str) -> dict:
    from moneypulator.events.ambient import bind_session

    sf = app.state.session_factory
    sec = app.state.security
    with sf() as db:
        with bind_session(db):
            user = sec.create_user(db, username=username)
            key, token = sec.create_api_key(db, user_id=user.id, label=username)
        db.commit()
        return {"user_id": user.id, "username": username, "token": token}


def _auth(user: dict) -> dict:
    return {"Authorization": f"Bearer {user['token']}"}


EURUSD_SPEC = {
    "symbol": "EURUSD", "asset_class": "forex", "base": "EUR", "quote": "USD",
    "contract_size": "100000", "tick_size": "0.00001", "pip_size": "0.0001",
    "lot_step": "0.01", "min_volume": "0.01", "max_volume": "100",
    "price_precision": 5, "volume_precision": 2, "account_currency": "USD",
    "quote_to_account_rate": None,
}


def _candles(n: int = 120) -> list[dict]:
    base = datetime(2024, 1, 1)
    out, level = [], 10.0
    for i in range(n):
        close = level + 0.04
        opened = round((level + close) / 2, 6)
        out.append({
            "opened_at": (base + timedelta(hours=i)).isoformat(),
            "open": opened, "high": round(max(opened, close) + 0.05, 6),
            "low": round(min(opened, close) - 0.05, 6),
            "close": round(close, 6), "volume": 100.0,
        })
        level = close
    return out


def _csv() -> bytes:
    rows = []
    base = datetime(2024, 1, 1)
    level = 1.08
    for i in range(120):
        close = level + 0.0004
        rows.append(
            f"{(base + timedelta(hours=i)).strftime('%Y-%m-%d %H:%M:%S')},"
            f"{level:.4f},{max(level, close) + 0.0002:.4f},"
            f"{min(level, close) - 0.0002:.4f},{close:.4f},100"
        )
        level = close
    return ("opened_at,open,high,low,close\n" + "\n".join(rows) + "\n").encode()


def _chart_png() -> bytes:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    closes = [1.0840 + 0.0008 * i for i in range(30)]
    fig, ax = plt.subplots(figsize=(9, 5), dpi=100)
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close - 0.0004
        color = "green" if close >= prev else "red"
        ax.plot([i, i], [min(prev, close) - 0.0002, max(prev, close) + 0.0002],
                color=color, linewidth=2)
        ax.plot([i - 0.35, i + 0.35], [prev, prev], color=color, linewidth=4)
        ax.plot([i - 0.35, i + 0.35], [close, close], color=color, linewidth=4)
    ax.set_title("EURUSD H1", fontsize=22)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _quant_families(tools: list[dict]) -> dict:
    names = {t["name"] for t in tools}
    families = {
        "strategy": ["strategy.list", "strategy.evaluate"],
        "research": ["research.strategy", "research.strategies"],
        "dataset": ["dataset.csv", "dataset.xlsx"],
        "documents": ["documents.verify", "documents.research"],
        "chart": ["chart.parse", "chart.analyze"],
        "backtest": ["backtest.run"],
        "sizing": ["risk.sizing"],
        "portfolio": ["portfolio.analyze"],
    }
    by_family = {}
    for family, members in families.items():
        by_family[family] = {
            name: {
                "registered": name in names,
                **({
                    "status": next(
                        t["status"] for t in tools if t["name"] == name
                    ),
                    "required_permissions": next(
                        t.get("required_permissions") for t in tools
                        if t["name"] == name
                    ),
                } if name in names else {}),
            } for name in members
        }
    return by_family


def main() -> int:
    case = sys.argv[1]
    work_dir = sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp()
    Path(work_dir).mkdir(parents=True, exist_ok=True)

    from fastapi.testclient import TestClient

    from moneypulator.app import create_app

    app = create_app(_settings(work_dir))
    report: dict = {"case": case, "probe": "zhimski-candidate-pack-m09",
                    "checks": {}}

    if case == "candidate_facts":
        # Machine report of the candidate's ACTUAL identity: the SHA the
        # worktree was created from, the root it runs in, its migration
        # heads and the source path in use. The caller asserts these
        # against the lead-supplied candidate and refuses stale/split
        # roots BEFORE any flow runs.
        import subprocess as _sp

        facts: dict = {
            "probe_version": "m10",
            "candidate_root": str(Path.cwd().resolve()),
            "source_path": os.environ.get("PYTHONPATH", ""),
        }
        sha = _sp.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
        )
        facts["candidate_sha"] = sha.stdout.strip() if sha.returncode == 0 \
            else None
        dirty = _sp.run(
            ["git", "status", "--porcelain"], capture_output=True, text=True,
        )
        facts["dirty_files"] = (
            dirty.stdout.strip().splitlines()
            if dirty.returncode == 0 else None
        )
        # migration heads: the alembic version table of the probe DB the
        # app just created (single, authoritative source of truth for the
        # SCHEMA the flows will run against).
        from sqlalchemy import text as _sql

        with app.state.session_factory() as db:
            rows = db.execute(_sql("SELECT version_num FROM alembic_version"))
            facts["migration_heads"] = [r[0] for r in rows]
        # split-root check: PYTHONPATH must be EXACTLY one root ending in
        # the candidate's src; multiple roots or a foreign path -> refuse
        # (reported, the caller asserts).
        paths = [p for p in facts["source_path"].split(":") if p]
        facts["split_root"] = len(paths) != 1 or not paths[0].startswith(
            str(Path.cwd().resolve())
        )
        report["checks"]["candidate_facts"] = facts
    elif case == "tools":
        with TestClient(app) as client:
            alice = _make_user(app, "cand_alice")
            response = client.get("/api/v1/tools", headers=_auth(alice))
            report["checks"]["families"] = _quant_families(response.json())
    elif case == "flows":
        with TestClient(app) as client:
            alice = _make_user(app, "cand_alice")
            tools = client.get(
                "/api/v1/tools", headers=_auth(alice)
            ).json()
            names = {t["name"] for t in tools}
            families = _quant_families(tools)
            report["checks"]["families"] = families

            # --- dataset flow: closed-candle CSV -> strategy research ---
            dataset_ok = "dataset.csv" in names
            if dataset_ok:
                csv_result = client.post(
                    "/api/v1/tools/dataset.csv/invoke", headers=_auth(alice),
                    json={"input": {
                        "content_base64": base64.b64encode(_csv()).decode(),
                        "file_name": "candles.csv",
                        "declared_instrument": "EURUSD",
                        "declared_timeframe": "1h",
                    }},
                )
                report["checks"]["dataset_import"] = {
                    "status": csv_result.status_code,
                    "candle_count": csv_result.json().get("output", {}).get(
                        "candle_count"
                    ),
                }
                research = client.post(
                    "/api/v1/tools/research.strategy/invoke",
                    headers=_auth(alice),
                    json={"input": {
                        "candles": _candles(),
                        "instrument": EURUSD_SPEC,
                    }},
                )
                output = research.json().get("output", {})
                report["checks"]["strategy_research"] = {
                    "status": research.status_code,
                    "workflow": output.get("workflow"),
                    "verdict_action": (output.get("verdict") or {}).get(
                        "action"
                    ),
                    "steps": [s.get("step") for s in output.get("steps", [])],
                }

            # --- sizing flow: authoritative InstrumentSpec ---
            if "risk.sizing" in names:
                sizing = client.post(
                    "/api/v1/tools/risk.sizing/invoke", headers=_auth(alice),
                    json={"input": {
                        "instrument": EURUSD_SPEC,
                        "equity": "1000000",
                        "risk_pct": "0.01",
                        "stop_distance": "0.0050",
                        "reference_price": "1.0850",
                    }},
                )
                output = sizing.json().get("output", {})
                report["checks"]["sizing"] = {
                    "status": sizing.status_code,
                    "volume": output.get("volume"),
                }

            # --- evidence shape: strategy.evaluate vocabulary ---
            if "strategy.evaluate" in names:
                ev = client.post(
                    "/api/v1/tools/strategy.evaluate/invoke",
                    headers=_auth(alice),
                    json={"input": {
                        "kind": "trend_following",
                        "candles": _candles(),
                        "symbol": "EURUSD", "timeframe": "1h",
                    }},
                )
                output = ev.json().get("output", {})
                decision = output.get("decision", {}) or {}
                evidence = decision.get("evidence", {}) or {}
                report["checks"]["evaluate_evidence"] = {
                    "status": ev.status_code,
                    "action": decision.get("action"),
                    "evidence_keys": sorted(evidence.keys()) if isinstance(
                        evidence, dict) else None,
                }

            # --- chart flow: upload -> file API -> research.chart ---
            file_layer = "file.image.analyze" in names
            research_chart_registered = "research.chart" in names
            chart_check: dict = {
                "file_layer_present": file_layer,
                "research_chart_registered": research_chart_registered,
            }
            if research_chart_registered:
                chart_status = next(
                    t["status"] for t in tools
                    if t["name"] == "research.chart"
                )
                chart_check["research_chart_status"] = chart_status
                if file_layer and chart_status == "operational":
                    upload = client.post(
                        "/api/v1/files", headers=_auth(alice),
                        files={"file": ("chart.png", _chart_png())},
                    )
                    chart_check["upload_status"] = upload.status_code
                    file_id = upload.json().get("file_id")
                    if file_id:
                        result = client.post(
                            "/api/v1/tools/research.chart/invoke",
                            headers=_auth(alice),
                            json={"input": {"file_id": file_id}},
                        )
                        output = result.json().get("output", {})
                        chart_check["research_chart_status_code"] = \
                            result.status_code
                        chart_check["chart_evidence_keys"] = sorted(
                            (output.get("evidence") or {}).keys()
                        )
                else:
                    # Distinct state: registered but configured-but-
                    # unavailable (no file layer in THIS candidate) -> 503.
                    result = client.post(
                        "/api/v1/tools/research.chart/invoke",
                        headers=_auth(alice),
                        json={"input": {"file_id": "fil_missing0000"}},
                    )
                    chart_check["unavailable_state"] = {
                        "http": result.status_code,
                        "code": result.json().get("error", {}).get("code"),
                    }
            report["checks"]["chart_flow"] = chart_check

            # --- distinct states ---
            unauth = client.post(
                "/api/v1/tools/strategy.evaluate/invoke",
                json={"input": {"kind": "trend_following",
                                "candles": _candles()}},
            )
            missing = client.post(
                "/api/v1/tools/no.such.tool/invoke", headers=_auth(alice),
                json={"input": {}},
            )
            malformed = client.post(
                "/api/v1/tools/risk.sizing/invoke", headers=_auth(alice),
                json={"input": {
                    "instrument": EURUSD_SPEC,
                    "equity": "-1",   # 422
                    "risk_pct": "0.01", "stop_distance": "0.005",
                }},
            ) if "risk.sizing" in names else None
            states = {
                "unauthenticated": {"http": unauth.status_code},
                "missing_tool": {"http": missing.status_code},
                "malformed": ({"http": malformed.status_code}
                              if malformed is not None else None),
            }
            report["checks"]["states"] = states
    else:
        report["error"] = f"unknown case {case!r}"

    if case == "flows":
        # 429 state: a dedicated app instance with a 1-request bucket
        # (per-credential limiter), run OUTSIDE the flows app context so
        # pool state never interleaves. Deterministic: first request 200,
        # second 429 rate_limited.
        tight = _cfg_settings_tight(work_dir)
        tight_app = create_app(tight)
        with TestClient(tight_app) as tight_client:
            rl_user = _make_user(tight_app, "cand_rate_limited")
            first_rl = tight_client.get("/api/v1/tools", headers=_auth(rl_user))
            second_rl = tight_client.get("/api/v1/tools", headers=_auth(rl_user))
            report["checks"]["states"]["rate_limited"] = {
                "first_http": first_rl.status_code,
                "http": second_rl.status_code,
                "code": second_rl.json().get("error", {}).get("code"),
            }

    print(json.dumps(report))
    return 0


def _cfg_settings_tight(work_dir: str):
    from moneypulator.config import Settings

    return Settings(
        environment="test",
        database_url=f"sqlite:///{work_dir}_tight.db",
        secret_key="candidate-probe-secret-0123456789abcdef",
        run_migrations=True,
        rate_limit_requests=1,
        rate_limit_window_seconds=60,
        log_level="warning",
        tool_timeout_seconds=60.0,
    )


if __name__ == "__main__":
    raise SystemExit(main())
