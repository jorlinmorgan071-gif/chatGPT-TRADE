#!/usr/bin/env bash
# Moneypulator backend bootstrap (Mission 07 Phase 0).
#
# Reproducible environment recovery for a recycled sandbox: installs the
# project (editable) + dev gates + the optional intake seam with the
# interpreter that invoked it, then verifies with the doctor. No
# hardcoded home paths: python is resolved from the environment (first
# from PATH, else python3). Usage, from the repository root:
#
#   ./scripts/bootstrap.sh            # install + doctor check
#
# Exits non-zero when the environment is still not ready after the
# install, with the doctor's actionable report on stdout.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON="${PYTHON:-}"
if [ -z "$PYTHON" ]; then
  if command -v python >/dev/null 2>&1; then
    PYTHON=python
  else
    PYTHON=python3
  fi
fi

echo "interpreter: $($PYTHON --version 2>&1) at $(command -v "$PYTHON")"
echo "repo root : $REPO_ROOT"

echo
echo "== installing project (editable) + dev gates =="
"$PYTHON" -m pip install -e ".[dev]"

echo
echo "== installing optional intake seam =="
# One command; pip resolves what is already present. Failure of an
# optional package is reported by the doctor, not fatal here.
"$PYTHON" -m pip install \
  pytesseract openpyxl python-docx pypdf pypdfium2 matplotlib pillow \
  || echo "NOTE: some optional intake packages failed to install; the doctor will list them"

echo
echo "== doctor check =="
"$PYTHON" scripts/doctor.py
