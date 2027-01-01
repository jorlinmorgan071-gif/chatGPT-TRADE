#!/usr/bin/env python3
"""Merged dependency-resolution plan for the unified candidate (Mission 10 §3).

Builds the UNION of all four backend dependency declarations from the
frozen branch tips (pyproject.toml `[project] dependencies`, read via
`git show` — no checkout, no merge) and records the one clean-environment
resolution over that union. Per the directive (and Zhimski's Mission 09
recommendation, which this implements): per-branch constraints files are
NEVER concatenated — the merged set is resolved once, from a clean
environment, from the union of DECLARATIONS.

Stages (all recorded in the artifact):

1. ``union`` — mechanical: package -> per-branch constraints + conflict
   list (identical constraints across branches = no conflict).
2. ``resolution`` — evidence: the exact command run in a clean venv and
   its complete resolved freeze snapshot (point-in-time; regenerable
   with the same command).
3. ``rehearsal`` — evidence: clean-install of THIS branch against the
   resolved constraints (``pip install -c snapshot -e '.[dev]'``) and
   the full backend suite result, proving the merged resolution
   actually installs and runs the platform.

Usage:
    python scripts/merged_dependency_plan.py            # compute + print
    python scripts/merged_dependency_plan.py --write docs/schemas/merged-dependency-plan.json \
        [--snapshot freeze.txt] [--rehearsal-result '...'] [--rehearsal-exit 0]

The committed artifact is guarded by tests/test_merged_dependency_plan.py
(union matches live declarations; zero conflicts; snapshot covers the
union; rehearsal recorded green).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from candidate_matrix import (  # noqa: E402
    BRANCHES,
    analyse,
    refs_available,
)

ROOT = Path(__file__).resolve().parent.parent
ARTIFACT = ROOT / "docs/schemas/merged-dependency-plan.json"

RESOLUTION_COMMAND = (
    "python -m venv /tmp/m10_resolve && "
    "/tmp/m10_resolve/bin/pip install --upgrade pip && "
    "/tmp/m10_resolve/bin/pip install "
    "'alembic>=1.13' 'fastapi>=0.115' 'httpx>=0.27' 'openpyxl>=3.1' "
    "'pillow>=10.3' 'pydantic>=2.7' 'pydantic-settings>=2.3' 'pypdf>=4.2' "
    "'pypdfium2>=4.0' 'pytesseract>=0.3.10' 'python-docx>=1.1' "
    "'python-multipart>=0.0.9' 'sqlalchemy>=2.0' 'uvicorn>=0.30' && "
    "/tmp/m10_resolve/bin/pip freeze"
)

REHEARSAL_COMMAND = (
    "python -m venv /tmp/m10_cleaninstall && "
    "/tmp/m10_cleaninstall/bin/pip install --upgrade pip && "
    "/tmp/m10_cleaninstall/bin/pip install -c docs/schemas/merged-constraints-evidence.txt "
    "-e '.[dev]' && "
    "/tmp/m10_cleaninstall/bin/pip install pgserver 'psycopg[binary]' && "
    "/tmp/m10_cleaninstall/bin/python -m pytest tests/"
)


def compute_union() -> dict:
    """Union of the four branches' declarations + conflict analysis."""
    if not refs_available():
        raise SystemExit(
            "peer refs not present in this checkout — run locally after "
            "`git fetch origin` (single-branch CI)"
        )
    matrix = analyse(BRANCHES)
    per_branch: dict[str, dict[str, str]] = {
        name: data["dependencies"]
        for name, data in matrix["branches"].items()
    }
    union: dict[str, dict[str, str]] = {}
    for branch, deps in sorted(per_branch.items()):
        for pkg, constraint in deps.items():
            union.setdefault(pkg, {})[branch] = constraint
    conflicts = {
        pkg: per
        for pkg, per in sorted(union.items())
        if len(set(per.values())) > 1
    }
    # Only backend-owning branches declare deps; note MORGÆN's tree
    # carries the shared backend (frontend deps live in frontend/).
    return {
        "merge_base": matrix["merge_base"],
        "declared_per_branch": per_branch,
        "union": {pkg: sorted(per) for pkg, per in sorted(union.items())},
        "union_constraints": {
            pkg: sorted(set(per.values())) for pkg, per in sorted(union.items())
        },
        "conflicts": conflicts,
        "notes": [
            "The three peers declare the identical shared six; Lin adds "
            "the file/AI stack (python-multipart, httpx, pypdf, pillow, "
            "pypdfium2, python-docx, openpyxl, pytesseract).",
            "httpx is Lin-only BY SOURCE: his openai_compat adapter uses "
            "it; Eurelia's providers use stdlib urllib (verified via git "
            "grep at the frozen tips) — no hidden transitive need.",
            "Per-branch constraints files (Zhimski's constraints.txt) are "
            "deliberately NOT concatenated: the merged resolution is "
            "computed once, from a clean environment, over this union "
            "(the candidate regenerates its own lock the same way).",
            "MORGÆN's frontend dependencies are NOT part of the backend "
            "union (frontend/ has its own package.json lock).",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", metavar="PATH", default=None,
        help="write the plan JSON to PATH (default: the committed artifact)",
    )
    parser.add_argument(
        "--snapshot", metavar="PATH", default=None,
        help="pip freeze output of the clean-venv union resolution",
    )
    parser.add_argument(
        "--rehearsal-result", default=None,
        help="one-line result summary of the clean-install rehearsal",
    )
    args = parser.parse_args(argv)

    plan = compute_union()
    plan["resolution"] = {
        "command": RESOLUTION_COMMAND,
        "environment": "throwaway venv (python -m venv), no shared state",
        "snapshot_file": "docs/schemas/merged-constraints-evidence.txt",
        "resolved_versions": (
            Path(args.snapshot).read_text().splitlines()
            if args.snapshot
            else None
        ),
    }
    plan["rehearsal"] = {
        "command": REHEARSAL_COMMAND,
        "result": args.rehearsal_result,
    }
    plan["generated_by"] = "scripts/merged_dependency_plan.py"

    target = Path(args.write) if args.write else ARTIFACT
    target.write_text(json.dumps(plan, indent=2) + "\n")
    n = len(plan["union"])
    conflicts = len(plan["conflicts"])
    print(
        f"union packages: {n} · conflicts: {conflicts} · "
        f"plan written to {target}"
        + (""
           if args.snapshot
           else " (resolution snapshot not yet recorded)")
    )
    return 1 if conflicts else 0


if __name__ == "__main__":
    raise SystemExit(main())
