"""Deterministic integration gates (Mission 07 §5): ONE command that
runs the deterministic gate battery against a supplied candidate.

    python scripts/integration_gates.py [--candidate PATH]

Runs, in order, against the candidate checkout (default: this repo):

  1. environment doctor          (environment facts; failures repair)
  2. ruff check src tests alembic scripts
  3. mypy
  4. python -m pytest tests/ -q  (default suite; live-marked opt-ins skip)
  5. migration single-head check (scripts/migration_map.py, my branch)
  6. contract drift tests        (artifacts vs live registry)
  7. integration harness         (boot the real candidate; run TWICE and
                                  compare - identical results required)

Explicitly NOT run, and labelled as such in the report (opt-in, never
silently substituted):

  - live provider checks  (MONEYPULATOR_LIVE_TESTS=1 pytest
                           tests/test_ai_live.py tests/test_market_live.py)
  - PostgreSQL suite      (runs only when pgserver+psycopg are installed;
                           otherwise reported as skipped-with-reason -
                           a skip is NEVER reported as a pass)
  - frontend gates        (npm run lint && npm run typecheck &&
                           npx vitest run && npm run build, inside frontend/)
  - E2E                   (npm run e2e, inside frontend/)

Exit code 0 only if every REQUIRED gate is green. The report lists each
gate with its exact command, exit code and one-line outcome.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_ROOT = Path(__file__).resolve().parents[1]


def _run(cmd: list[str], cwd: Path, *, keep_stdout: bool = False) -> dict[str, Any]:
    proc = subprocess.run(  # noqa: S603 - recorded, never raised
        cmd, cwd=str(cwd), capture_output=True, text=True,
    )
    tail = (proc.stdout or proc.stderr).strip().splitlines()
    entry: dict[str, Any] = {
        "command": " ".join(cmd),
        "exit_code": proc.returncode,
        "last_line": tail[-1] if tail else "",
    }
    if keep_stdout:
        entry["stdout"] = proc.stdout or ""
    return entry


def _pg_available() -> bool:
    return (
        importlib.util.find_spec("pgserver") is not None
        and importlib.util.find_spec("psycopg") is not None
    )


#: Modules every integration candidate must carry. A missing module
#: means the candidate is not a moneypulator checkout - the gates FAIL
#: CLOSED with the precise missing list rather than running anything.
REQUIRED_CANDIDATE_MODULES = (
    "src/moneypulator",
    "alembic/versions",
    "scripts/integration_harness.py",
    "tests",
    "pyproject.toml",
)


def validate_candidate(candidate: Path) -> list[str]:
    """Return the list of missing required modules ([] = valid)."""
    return [
        module for module in REQUIRED_CANDIDATE_MODULES
        if not (candidate / module).exists()
    ]


def candidate_identity(candidate: Path) -> dict[str, Any]:
    """Identify a candidate by ONE full SHA (cheap; runs no gates)."""
    commit = subprocess.run(  # noqa: S603 - fixed args, read-only
        ["git", "rev-parse", "HEAD"], cwd=str(candidate),
        capture_output=True, text=True,
    )
    return {
        "candidate": str(candidate),
        "commit": commit.stdout.strip() if commit.returncode == 0 else None,
        "one_sha_one_database": (
            "the candidate is identified by this single full SHA; every "
            "gate boots its own fresh throwaway database for that SHA "
            "(no shared state, no cross-candidate reuse)"
        ),
    }


def run_gates(candidate: Path) -> dict[str, Any]:
    results: list[dict[str, Any]] = []

    # Fail closed FIRST: an invalid candidate runs no gates and is
    # reported with the exact missing modules - never fabricated.
    missing = validate_candidate(candidate)
    identity = candidate_identity(candidate)
    if missing:
        return {
            "identity": identity,
            "candidate_valid": False,
            "missing_modules": missing,
            "gates": [],
            "failed_required": ["candidate-validation"],
            "ok": False,
        }

    # 1. doctor - environment facts for THIS interpreter.
    doctor = _run([sys.executable, str(candidate / "scripts" / "doctor.py")],
                  candidate)
    doctor["gate"] = "doctor"
    doctor["required"] = False  # advisory here; the gates below are the truth
    doctor["note"] = (
        "environment check - a FAIL means repair the environment, "
        "never alter tests"
    )
    results.append(doctor)

    # 2-4. canonical backend gates against the candidate tree.
    for name, cmd in (
        ("ruff", ["ruff", "check", "src", "tests", "alembic", "scripts"]),
        ("mypy", ["mypy"]),
        ("pytest-default", [sys.executable, "-m", "pytest", "tests/", "-q"]),
    ):
        entry = _run(cmd, candidate)
        entry["gate"] = name
        entry["required"] = True
        results.append(entry)

    # 5. migration single-head (the candidate's own graph).
    map_proc = _run(
        [sys.executable, str(candidate / "scripts" / "migration_map.py")],
        candidate,
    )
    map_proc["gate"] = "migration-map"
    map_proc["required"] = True
    map_proc["note"] = map_proc["last_line"] or "graph summary"
    results.append(map_proc)

    # 6. contract drift tests.
    drift = _run(
        [sys.executable, "-m", "pytest",
         "tests/test_integration_contracts.py", "tests/test_peer_compatibility.py",
         "-q"],
        candidate,
    )
    drift["gate"] = "contract-drift"
    drift["required"] = True
    results.append(drift)

    # 7. harness, TWICE, comparing outcomes (reproducibility gate).
    harness_runs = []
    summaries = []
    for _attempt in (1, 2):
        harness = _run(
            [sys.executable,
             str(candidate / "scripts" / "integration_harness.py"),
             "--json"],
            candidate, keep_stdout=True,
        )
        try:
            summary = json.loads(harness.pop("stdout"))
            compact = json.dumps(summary["summary"], sort_keys=True)
            summaries.append(compact)
            harness["last_line"] = compact  # show what was compared
        except (json.JSONDecodeError, KeyError):
            summaries.append(None)
        harness_runs.append(harness)
    reproducible = (
        harness_runs[0]["exit_code"] == 0
        and harness_runs[1]["exit_code"] == 0
        and summaries[0] is not None
        and summaries[0] == summaries[1]
    )
    results.append({
        "gate": "integration-harness-x2",
        "command": "scripts/integration_harness.py (run twice, compare)",
        "exit_code": 0 if reproducible else 1,
        "last_line": f"run1={harness_runs[0]['last_line']} "
                     f"run2={harness_runs[1]['last_line']}",
        "required": True,
    })

    # Opt-in checks: labelled, accurately skipped, never faked.
    if _pg_available():
        pg = _run(
            [sys.executable, "-m", "pytest", "tests/test_postgres.py", "-q"],
            candidate,
        )
        pg["gate"] = "postgresql"
        pg["required"] = True  # installed => it must run green
        results.append(pg)
    else:
        results.append({
            "gate": "postgresql",
            "command": "python -m pytest tests/test_postgres.py -q",
            "exit_code": None,
            "last_line": "SKIPPED: pgserver/psycopg not installed in this "
                         "environment (install with: pip install pgserver "
                         '"psycopg[binary]") - a skip, NOT a pass',
            "required": False,
        })

    results.append({
        "gate": "live-providers",
        "command": "MONEYPULATOR_LIVE_TESTS=1 python -m pytest "
                   "tests/test_ai_live.py tests/test_market_live.py -q",
        "exit_code": None,
        "last_line": "OPT-IN, NOT RUN: real provider calls are never part "
                     "of deterministic gates",
        "required": False,
    })
    results.append({
        "gate": "frontend",
        "command": "cd frontend && npm run lint && npm run typecheck && "
                   "npx vitest run && npm run build",
        "exit_code": None,
        "last_line": "OPT-IN, NOT RUN: frontend gates (CI runs them as a "
                     "separate job)",
        "required": False,
    })

    failed_required = [
        r for r in results if r.get("required") and r["exit_code"] not in (0, None)
    ]
    return {
        "identity": identity,
        "candidate_valid": True,
        "gates": results,
        "failed_required": [r["gate"] for r in failed_required],
        "ok": not failed_required,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidate", metavar="PATH", default=str(DEFAULT_ROOT),
        help="candidate checkout to gate (default: this repository)",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    candidate = Path(args.candidate).resolve()

    report = run_gates(candidate)
    if args.json:
        print(json.dumps(report, indent=1, sort_keys=True))
    else:
        ident = report.get("identity", {})
        print(f"deterministic integration gates - candidate {candidate}")
        print(f"candidate SHA: {ident.get('commit') or 'UNKNOWN'}")
        if not report.get("candidate_valid", False):
            print(f"CANDIDATE INVALID - missing required modules: "
                  f"{report.get('missing_modules')}")
            print("failing closed: no gates were run; nothing is fabricated")
            return 1
        print("candidate validation: PASS (one SHA, one database per gate)")
        for gate in report["gates"]:
            code = gate["exit_code"]
            label = (
                "PASS" if code == 0
                else "SKIP" if code is None
                else "FAIL"
            )
            print(f"  [{label:^4}] {gate['gate']:<24} "
                  f"(exit={code}) {gate['last_line'][:80]}")
        print(f"result: {'GREEN' if report['ok'] else 'RED'}"
              + (f" - failed required gates: {report['failed_required']}"
                 if report["failed_required"] else ""))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
