#!/usr/bin/env python3
"""Environment doctor for the Moneypulator backend (Mission 07 Phase 0).

Verifies that the intended interpreter has the project installed
(editable) plus the dev tools and the optional intake dependencies, and
that the system tesseract binary is reachable for the OCR seam. Prints
an actionable report and exits non-zero with a precise remediation
message when anything required is missing — so a recycled environment is
repaired from evidence, never masked.

Usage (from the repository root, with the intended interpreter):
    python scripts/doctor.py            # check + actionable report
    python scripts/doctor.py --fix      # check, then install what's missing
                                        # (pip install -e ".[dev]" + intake)

The script never alters tests or source; it only repairs the
environment. It avoids hardcoded home paths: everything is resolved
from the interpreter that runs it (sys.executable) and the repo root
derived from this file's location.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable

#: (module import name, pip distribution, why it matters)
REQUIRED = [
    ("moneypulator", "moneypulator",
     "the project itself (editable install) - without it every test fails "
     "with ModuleNotFoundError"),
    ("fastapi", "fastapi", "backend runtime"),
    ("sqlalchemy", "sqlalchemy", "backend runtime"),
    ("alembic", "alembic", "migrations"),
    ("pydantic", "pydantic", "validation"),
    ("pydantic_settings", "pydantic-settings", "configuration"),
]

DEV_TOOLS = [
    ("ruff", "ruff", "backend lint gate"),
    ("mypy", "mypy", "backend type-check gate"),
    ("pytest", "pytest", "backend test gate"),
    ("httpx", "httpx", "TestClient transport"),
]

#: Optional intake seam (honest UNCONFIGURED tooling without them).
OPTIONAL_INTAKE = [
    ("pytesseract", "pytesseract", "chart OCR (tesseract binary also required)"),
    ("openpyxl", "openpyxl", "XLSX dataset/document import"),
    ("docx", "python-docx", "DOCX document extraction"),
    ("pypdf", "pypdf", "PDF extraction"),
    ("pypdfium2", "pypdfium2", "scanned-PDF OCR rendering"),
    ("matplotlib", "matplotlib", "test chart rendering"),
    ("PIL", "pillow", "image handling"),
    ("multipart", "python-multipart",
     "peer-contract probe: Lin's files upload endpoint requires it"),
]

INTAKE_PIP_NAMES = {
    "pytesseract": "pytesseract",
    "openpyxl": "openpyxl",
    "docx": "python-docx",
    "pypdf": "pypdf",
    "pypdfium2": "pypdfium2",
    "matplotlib": "matplotlib",
    "PIL": "pillow",
}

MISSING: list[str] = []


def _module_version(module: str) -> str | None:
    try:
        return importlib.metadata.version(module)
    except importlib.metadata.PackageNotFoundError:
        return None


def _module_importable(module: str) -> bool:
    try:
        importlib.import_module(module)
    except ImportError:
        return False
    return True


def _check_importable(label: str, module: str, why: str) -> bool:
    if _module_importable(module):
        print(f"  ok       {label:<16} importable")
        return True
    print(f"  MISSING  {label:<16} {why}")
    MISSING.append(f"{label} ({why})")
    return False


def _check_installed(label: str, dist: str, why: str) -> bool:
    version = _module_version(dist)
    if version:
        print(f"  ok       {label:<16} {version}")
        return True
    print(f"  MISSING  {label:<16} {why}")
    MISSING.append(f"{label} ({why})")
    return False


def _fix(intake_missing: list[str]) -> int:
    """Install what the doctor found missing (environment repair only)."""
    print("\nfixing: installing runtime + dev gates")
    result = subprocess.run(
        [PYTHON, "-m", "pip", "install", "-e", ".[dev]"],
        cwd=str(REPO_ROOT),
    )
    if result.returncode != 0:
        print("pip install -e \".[dev]\" FAILED (see above)")
        return result.returncode
    if intake_missing:
        pkgs = [INTAKE_PIP_NAMES.get(m, m) for m in intake_missing]
        print(f"fixing: installing optional intake seam: {' '.join(pkgs)}")
        result = subprocess.run(
            [PYTHON, "-m", "pip", "install", *pkgs],
            cwd=str(REPO_ROOT),
        )
        if result.returncode != 0:
            print("optional intake install FAILED (see above)")
            return result.returncode
    print("\nre-running the check:")
    return subprocess.run(
        [PYTHON, str(Path(__file__).resolve())],
        cwd=str(REPO_ROOT),
    ).returncode


def main() -> int:
    fix = "--fix" in sys.argv[1:]
    print(f"interpreter : {PYTHON}")
    print(f"python      : {sys.version.split()[0]}")
    print(f"repo root   : {REPO_ROOT}")
    print(f"cwd         : {os.getcwd()}")
    print()
    print("required (runtime):")
    for module, dist, why in REQUIRED:
        _check_installed(module, dist, why)
    print()
    print("required (dev gates):")
    for module, dist, why in DEV_TOOLS:
        _check_installed(module, dist, why)
    print()
    print("optional intake seam:")
    intake_missing: list[str] = []
    for module, dist, why in OPTIONAL_INTAKE:
        if not _check_importable(module, module, why):
            intake_missing.append(module)
    print()
    tesseract = shutil.which("tesseract")
    if tesseract:
        try:
            version = subprocess.run(
                [tesseract, "--version"], capture_output=True, text=True,
                timeout=10,
            ).stderr.splitlines()[0]
            print(f"  ok       tesseract       {version} @ {tesseract}")
        except Exception:  # noqa: BLE001 - best-effort detail
            print(f"  ok       tesseract       {tesseract}")
    else:
        print("  MISSING  tesseract       OCR binary (chart.analyze is "
              "honestly UNCONFIGURED without it)")
        MISSING.append("tesseract binary on PATH")

    node = shutil.which("node")
    npm = shutil.which("npm")
    print(f"  {'ok' if node else 'MISSING'}       node/npm        "
          f"{'frontend gates' if node else 'frontend gates MISSING'}"
          f"{' @' + npm if npm else ''}")

    print()
    if not MISSING:
        print("environment OK - all required tools discoverable")
        return 0
    print(f"environment NOT READY ({len(MISSING)} missing):")
    for item in MISSING:
        print(f"  - {item}")
    print()
    print("remediation:")
    print(f"  {PYTHON} -m pip install -e \".[dev]\"        # runtime + gates")
    if intake_missing:
        intake_pkgs = " ".join(
            INTAKE_PIP_NAMES.get(m, m) for m in intake_missing
        )
        print(f"  {PYTHON} -m pip install {intake_pkgs}   # optional intake seam")
    if fix:
        return _fix(intake_missing)
    print("  (or run: python scripts/doctor.py --fix)")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
