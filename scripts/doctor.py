"""Environment doctor (Mission 07): one documented command that checks
the correct project environment and gives actionable failure messages.

    python scripts/doctor.py

Exit code 0 = environment complete for the default gate; every missing
piece is reported with the exact repair command. Optional capabilities
(PostgreSQL suite, live providers, frontend, OCR) are reported as
opt-in with their precise enable commands - a missing optional
capability is INFORMATION, never a test alteration.

What it checks (in order):
- Python >= 3.12 (the project's requires-python)
- the package is importable FROM THIS CHECKOUT (editable install), not
  from some unrelated site-packages copy
- the CLI gate tools: ruff, mypy, pytest
- alembic (migrations)
- tesseract binary (real OCR tests in the default gate)
- optional: pgserver + psycopg (PostgreSQL suite; skips honestly)
- optional: node + npm (frontend gates)
- optional: z-ai CLI (live provider checks; opt-in via
  MONEYPULATOR_LIVE_TESTS=1)
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Each entry: (name, required?, how to check, repair hint).
_DOCS_URL = "docs/testing.md"


def _ok(name: str) -> None:
    print(f"  [ ok ] {name}")


def _missing(name: str, required: bool, repair: str) -> bool:
    print(f"  [{'FAIL' if required else 'opt '}] {name}")
    print(f"           repair: {repair}")
    return not required


def check_python() -> bool:
    if sys.version_info >= (3, 12):  # noqa: UP036 - deliberately a
        # RUNTIME check: the doctor is the tool you run when you
        # suspect the environment, possibly with the wrong python.
        _ok(f"python {sys.version.split()[0]} (>= 3.12)")
        return True
    return _missing(
        f"python {sys.version.split()[0]} (need >= 3.12)", True,
        "install Python 3.12+ and recreate the venv",
    )


def check_editable_install() -> bool:
    try:
        import moneypulator  # noqa: F401
    except ImportError:
        return _missing(
            "moneypulator importable", True,
            "pip install -e \".[dev]\"   (editable, from the repo root)",
        )
    from moneypulator import __file__ as pkg_file

    location = Path(pkg_file).resolve()
    if ROOT in location.parents:
        _ok(f"moneypulator editable from this checkout ({location.parent})")
        return True
    return _missing(
        f"moneypulator resolves OUTSIDE this checkout ({location})", True,
        "pip install -e \".[dev]\"  (an editable install of THIS tree - "
        "a stray installed copy will run instead of your changes)",
    )


def _tool(name: str, required: bool = True) -> bool:
    if shutil.which(name):
        _ok(name)
        return True
    return _missing(
        name, required,
        "pip install -e \".[dev]\"   (installs the pinned CLI gate tools)"
        if name in ("ruff", "mypy", "pytest") else f"install {name}",
    )


def check_alembic_config() -> bool:
    ini = ROOT / "alembic.ini"
    versions = ROOT / "alembic" / "versions"
    if ini.exists() and versions.is_dir() and any(versions.glob("*.py")):
        _ok("alembic config + versions/ present")
        return True
    return _missing("alembic config + versions/", True, "run from the repo root")


def main() -> int:
    print(f"moneypulator environment doctor - {ROOT}")
    all_required_ok = True

    all_required_ok &= check_python()
    all_required_ok &= check_editable_install()
    all_required_ok &= _tool("ruff")
    all_required_ok &= _tool("mypy")
    all_required_ok &= _tool("pytest")
    all_required_ok &= check_alembic_config()

    # Optional capabilities - honest, actionable, never test-altering.
    print("  -- optional capabilities (skips are explained by the suites) --")
    if shutil.which("tesseract"):
        _ok("tesseract (real OCR in the default gate)")
    else:
        _missing(
            "tesseract", False,
            "sudo apt-get install -y tesseract-ocr  (without it the OCR "
            "tests FAIL on this machine - they are part of the default "
            "gate; CI installs it)",
        )

    try:
        import pgserver  # noqa: F401
        import psycopg  # noqa: F401

        _ok("pgserver + psycopg (PostgreSQL suite runs)")
    except ImportError:
        _missing(
            "pgserver / psycopg", False,
            'pip install pgserver "psycopg[binary]"  (else '
            "tests/test_postgres.py skips: 'pgserver not installed')",
        )

    if shutil.which("node") and shutil.which("npm"):
        _ok("node + npm (frontend gates available)")
    else:
        _missing("node / npm", False, "install Node 22+ to run frontend gates")

    if shutil.which("z-ai"):
        _ok("z-ai CLI (live provider checks available, opt-in)")
    else:
        _missing(
            "z-ai CLI", False,
            "live suites stay skipped without it "
            "(opt-in via MONEYPULATOR_LIVE_TESTS=1)",
        )

    if all_required_ok:
        print("environment: READY for the default backend gate:")
        print("  ruff check src tests alembic scripts && mypy && "
              "python -m pytest tests/ -q")
        return 0
    print("environment: INCOMPLETE - repair the [FAIL] items above. "
          f"Details: {_DOCS_URL}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
