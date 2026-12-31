#!/usr/bin/env bash
# Clean-install verification gate (Mission 08 Phase 0).
#
# The documented MANDATORY gate proving the CLI is green from a CLEAN
# environment - not a warmed venv. Creates a throwaway isolated venv,
# installs ONLY from the repository's declared dependencies under the
# committed constraints (constraints.txt when present), runs the doctor
# and the FULL backend suite inside it, then removes the venv.
#
# Rationale: no CI workflow exists on this branch (CI configuration is
# platform-level and shared - a proposal for the lead architect; see the
# mission report). Until CI is adopted repo-wide, this script is the
# reproducible clean-install evidence and should be run before handoffs:
#
#   ./scripts/verify_clean_install.sh
#
# Exits non-zero if ANY step fails, with the raw output preserved.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

WORK_DIR="$(mktemp -d /tmp/moneypulator-clean-XXXXXX)"
VENV="$WORK_DIR/venv"
trap 'rm -rf "$WORK_DIR"' EXIT

echo "== clean-install verification =="
echo "repo root : $REPO_ROOT"
echo "venv      : $VENV (throwaway)"

python3 -m venv "$VENV"
PY="$VENV/bin/python"

echo
echo "== bootstrap (constrained) =="
PYTHON="$PY" PATH="$VENV/bin:$PATH" ./scripts/bootstrap.sh

echo
echo "== doctor inside the clean venv =="
"$PY" scripts/doctor.py

echo
echo "== full backend suite inside the clean venv =="
"$PY" -m pytest tests/ -q -p no:cacheprovider

echo
echo "clean-install verification PASSED (doctor + full suite green from a fresh venv)"
