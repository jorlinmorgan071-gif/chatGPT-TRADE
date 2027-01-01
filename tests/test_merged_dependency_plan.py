"""Merged dependency-plan guards (Mission 10 §3).

The committed plan (`docs/schemas/merged-dependency-plan.json`) plus its
resolution snapshot (`docs/schemas/merged-constraints-evidence.txt`) are
the one-backend dependency half of the approval packet. These tests
enforce:

- the union is computed from the four frozen branch tips and matches
  the LIVE declarations (invalidation rule: a moved tip or a changed
  pyproject makes the plan stale);
- zero constraint conflicts across branches;
- the resolution snapshot covers every union package and pins exact
  versions;
- the clean-install rehearsal is recorded with its result.

Peer-dependent recomputation skips honestly in single-branch CI.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.candidate_matrix import refs_available
from scripts.merged_dependency_plan import compute_union

ROOT = Path(__file__).resolve().parent.parent
PLAN = ROOT / "docs/schemas/merged-dependency-plan.json"
SNAPSHOT = ROOT / "docs/schemas/merged-constraints-evidence.txt"

_SKIP = pytest.mark.skipif(
    not refs_available(),
    reason="peer branch refs not present in this checkout (single-branch CI)",
)


def _plan() -> dict:
    return json.loads(PLAN.read_text())


def _snapshot_packages() -> set[str]:
    pkgs: set[str] = set()
    for line in SNAPSHOT.read_text().splitlines():
        if "==" in line and not line.startswith(("#", "-")):
            pkgs.add(line.split("==")[0].lower().replace("_", "-"))
    return pkgs


class TestCommittedPlan:
    def test_artifacts_exist_and_parse(self) -> None:
        assert PLAN.exists() and SNAPSHOT.exists()
        plan = _plan()
        assert plan["union"], "the union must record packages"
        assert plan["resolution"]["command"], "command must be recorded"
        assert plan["rehearsal"]["command"], "rehearsal command required"

    def test_union_has_no_conflicts(self) -> None:
        assert _plan()["conflicts"] == {}, (
            "same package with different constraints across branches - "
            "the merged resolution must resolve these explicitly first"
        )

    def test_snapshot_pins_exact_versions_for_the_whole_union(self) -> None:
        plan = _plan()
        snap = _snapshot_packages()
        missing = sorted(set(plan["union"]) - snap)
        assert missing == [], (
            f"union packages absent from the resolved snapshot: {missing}"
        )
        assert all("==" in line for line in SNAPSHOT.read_text().splitlines()
                   if line.strip() and not line.startswith(("#", "-"))), (
            "every resolved line must be an exact == pin"
        )

    def test_rehearsal_is_recorded_green(self) -> None:
        result = _plan()["rehearsal"]["result"]
        assert result and "exit 0" in result, (
            "the clean-install rehearsal (fresh venv, "
            "pip install -c snapshot -e '.[dev]', full suite) must be "
            "recorded with its exit status"
        )

    def test_no_constraints_concatenation(self) -> None:
        """The directive forbids concatenating per-branch constraints:
        the plan's resolution must be over the DECLARATIONS union."""
        plan = _plan()
        assert "constraints.txt" not in plan["resolution"]["command"], (
            "the resolution must install the union declarations, never a "
            "concatenation of per-branch constraints files"
        )


@_SKIP
class TestPlanMatchesLiveDeclarations:
    def test_union_matches_the_live_branch_declarations(self) -> None:
        committed = _plan()
        live = compute_union()
        assert committed["union"] == live["union"], (
            "the four branches' dependency declarations changed since the "
            "plan was generated - regenerate the merged dependency plan"
        )
        assert committed["conflicts"] == live["conflicts"]
