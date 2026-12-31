"""Environment doctor: actionable bootstrap/verify for the dev gates.

``python -m moneypulator.market_data.doctor`` checks the environment the
CLI gates actually need (the interpreter, the editable install, the gate
tools, the optional PostgreSQL/live providers) and prints an ACTIONABLE
message for anything missing — a missing tool is an environment failure
to repair, never a reason to alter tests.

Exit codes: 0 = environment complete for the default gates; 1 = repairs
required (each printed with the exact command to run).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from importlib.util import find_spec
from typing import Any


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(  # noqa: S603 - fixed commands
            cmd, capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def check_environment() -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def record(name: str, ok: bool, fix: str) -> None:
        checks.append({"check": name, "ok": ok, "fix": fix if not ok else ""})

    # 1. Editable install of the package itself.
    record(
        "moneypulator importable (editable install)",
        find_spec("moneypulator") is not None,
        'pip install -e ".[dev]"',
    )
    # 2. Gate tools on PATH (ruff/mypy/pytest via the project venv).
    for tool in ("ruff", "mypy", "pytest"):
        record(
            f"{tool} on PATH",
            shutil.which(tool) is not None,
            "activate the project venv first (source .venv/bin/activate) or "
            'run via .venv/bin/<tool>; install with pip install -e ".[dev]"',
        )
    # 3. pytest can collect the suite (imports resolve).
    code, output = _run([sys.executable, "-m", "pytest", "--co", "-q", "tests/"])
    collectable = code == 0
    record(
        "pytest collects the suite",
        collectable,
        f"diagnose with: python -m pytest --co -q tests/ -> {output[-200:]}"
        if not collectable
        else "",
    )
    # 4. Alembic present for migration checks.
    record(
        "alembic importable (migration gates)",
        find_spec("alembic") is not None,
        'pip install -e ".[dev]" (alembic is a runtime dep)',
    )
    # 5. Optional: PostgreSQL-backed market tests.
    record(
        "pgserver + psycopg (opt-in PostgreSQL market tests)",
        find_spec("pgserver") is not None and find_spec("psycopg") is not None,
        'pip install pgserver "psycopg[binary]" — the PG tests skip '
        "honestly without it (disclosed, never altered)",
    )
    # 6. Optional: live provider smoke tests.
    record(
        "live test opt-in marker (MONEYPULATOR_LIVE_TESTS)",
        True,  # informational: off by default, never a failure
        "",
    )
    return checks


def main() -> int:
    print("== moneypulator environment doctor ==")
    print(f"python: {sys.version.split()[0]} ({sys.executable})")
    checks = check_environment()
    repair_required = False
    for item in checks:
        state = "OK" if item["ok"] else "MISSING"
        print(f"  [{state}] {item['check']}")
        if not item["ok"]:
            repair_required = True
            print(f"           fix: {item['fix']}")
    optional = [c for c in checks if "opt-in" in c["check"]]
    print(
        f"optional (disclosed when absent): "
        f"{', '.join(c['check'] for c in optional)}"
    )
    if repair_required:
        print("environment INCOMPLETE for the default gates — repair first")
        return 1
    print("environment complete for the default gates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
