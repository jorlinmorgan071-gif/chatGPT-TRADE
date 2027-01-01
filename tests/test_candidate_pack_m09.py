"""Mission 09 §4: the one-candidate quant integration test pack.

Candidate-agnostic: accepts ONE candidate root/SHA via the CANDIDATE_SHA
environment variable (a git SHA in this repository — any branch tip the
lead authorises). Default: THIS branch's HEAD, so the pack is
self-verified and my tree is proven quant-ready as a candidate. Against
a candidate WITHOUT the file-intelligence layer (like this branch), the
chart flow asserts the honest 503 unavailable state — never faked.
With a unified candidate (Lin's modules present), the chart flow runs
end-to-end. No peer worktree path is hardcoded: the candidate worktree
is created fresh under tmp per run.

Flows verified through the candidate's REAL app and HTTP surface:
(1) tool inventory (registration/scopes/statuses per quant family);
(2) chart upload → file API → research.chart (or honest 503);
(3) closed-candle CSV → dataset.csv → research.strategy;
(4) authoritative InstrumentSpec → risk.sizing;
(5) evidence → UI/API schema (Zhimski vocabulary, no order fields);
(6) distinct states 401/404/422/429 (+503 via the chart flow).

§2 is also pinned here: the evidence vocabulary distinction (Zhimski
`calculations` vs Lin's `deterministic_calculations`, no global alias)
and the `strategy_name` requiredness matrix.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import auth, eurusd_spec  # noqa: F401  (fixture availability)

REPO_ROOT = Path(__file__).parent.parent
PROBE = Path(__file__).parent / "candidate_probe.py"

#: The candidate this pack verifies. Default: THIS branch's HEAD (the
#: pack self-verifies; my tree is one candidate). Override with the
#: lead-authorised unified candidate: CANDIDATE_SHA=<sha>.
CANDIDATE_SHA = os.environ.get(
    "CANDIDATE_SHA", subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(REPO_ROOT),
        capture_output=True, text=True, check=True,
    ).stdout.strip(),
)


@pytest.fixture(scope="module")
def candidate_worktree(tmp_path_factory):
    """Detached read-only worktree of the candidate at CANDIDATE_SHA."""
    worktree = tmp_path_factory.mktemp("cand-wt") / "candidate"
    result = subprocess.run(
        ["git", "worktree", "add", "--detach", str(worktree), CANDIDATE_SHA],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    yield worktree
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(worktree)],
        cwd=str(REPO_ROOT), capture_output=True,
    )


def _probe(case: str, worktree: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(worktree / "src")
    result = subprocess.run(
        [sys.executable, str(PROBE), case],
        cwd=str(worktree), env=env, capture_output=True, text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


class TestCandidateFacts:
    """Mission 10 §1: the pack reports the candidate's ACTUAL SHA, root,
    migration heads and source path, and refuses stale/split roots."""

    def test_candidate_facts_reported_and_single_root(self, candidate_worktree):
        report = _probe("candidate_facts", candidate_worktree)
        facts = report["checks"]["candidate_facts"]
        assert facts["candidate_root"] == str(
            candidate_worktree.resolve()
        )
        assert facts["candidate_sha"] == CANDIDATE_SHA   # actual, resolved
        assert facts["dirty_files"] == []
        assert facts["split_root"] is False
        assert facts["source_path"].startswith(str(candidate_worktree))
        # migration heads: ONE head (single chain) on a clean candidate
        assert isinstance(facts["migration_heads"], list)
        assert len(facts["migration_heads"]) == 1

    def test_pack_does_not_read_peer_source_trees(self, candidate_worktree):
        """The candidate runs in a detached worktree created fresh under
        tmp; PYTHONPATH is exactly that root's src - no peer tree is on
        the path (split-root refusal is the guard)."""
        report = _probe("candidate_facts", candidate_worktree)
        facts = report["checks"]["candidate_facts"]
        source = facts["source_path"]
        assert ":" not in source          # exactly one root
        assert "chatGPT-TRADE/src" not in source or source.startswith(
            str(candidate_worktree)
        ) or str(candidate_worktree) in source


class TestCandidateInventory:
    def test_quant_families_registered_with_scopes(self, candidate_worktree):
        report = _probe("tools", candidate_worktree)
        families = report["checks"]["families"]
        for name in ("strategy.list", "strategy.evaluate",
                     "research.strategy", "research.strategies",
                     "dataset.csv", "documents.verify", "risk.sizing",
                     "backtest.run", "portfolio.analyze"):
            entry = families["strategy" if name.startswith("strategy") else
                             "research" if name.startswith("research") else
                             "dataset" if name.startswith("dataset") else
                             "documents" if name.startswith("documents") else
                             "backtest" if name.startswith("backtest") else
                             "sizing" if name.startswith("risk") else
                             "portfolio"][name]
            assert entry["registered"] is True, (
                f"{name} not registered on candidate {CANDIDATE_SHA[:12]}"
            )
            scopes = entry["required_permissions"]
            assert "tools:invoke" in scopes
            if name == "backtest.run":
                assert "demo:trade" in scopes

    def test_chart_tools_registered(self, candidate_worktree):
        report = _probe("tools", candidate_worktree)
        chart = report["checks"]["families"]["chart"]
        for name in ("chart.parse", "chart.analyze"):
            assert chart[name]["registered"] is True
            assert chart[name]["status"] in ("operational", "unconfigured")


class TestCandidateFlows:
    def test_dataset_to_strategy_research_flow(self, candidate_worktree):
        report = _probe("flows", candidate_worktree)
        dataset = report["checks"]["dataset_import"]
        assert dataset["status"] == 200
        assert dataset["candle_count"] == 120   # closed-candle CSV imported
        research = report["checks"]["strategy_research"]
        assert research["status"] == 200
        assert research["workflow"] == "strategy-research-v1"
        assert research["verdict_action"] in ("setups", "WAIT")
        assert research["steps"] == [
            "data_quality", "regime", "candidates", "verdict",
        ]

    def test_sizing_flow_deterministic_volume(self, candidate_worktree):
        report = _probe("flows", candidate_worktree)
        sizing = report["checks"]["sizing"]
        assert sizing["status"] == 200
        volume = sizing["volume"]
        assert volume is not None
        # Deterministic Decimal sizing on the lot grid
        from decimal import Decimal
        value = Decimal(str(volume))
        assert value % Decimal("0.01") == 0
        assert value >= Decimal("0.01")

    def test_evidence_shape_zhimski_vocabulary(self, candidate_worktree):
        """§2: my tools emit the Zhimski evidence vocabulary — `calculations`
        (NOT aliased to Lin's `deterministic_calculations`)."""
        report = _probe("flows", candidate_worktree)
        ev = report["checks"]["evaluate_evidence"]
        assert ev["status"] == 200
        keys = set(ev["evidence_keys"])
        assert "observed_facts" in keys
        assert "calculations" in keys
        assert "deterministic_calculations" not in keys   # NO global alias
        assert "interpretations" in keys
        assert "hypotheses" in keys

    def test_chart_flow_honest_state(self, candidate_worktree):
        """Chart upload → file API → research.chart. On THIS branch's
        candidate there is no file-intelligence layer: the pack asserts
        the DISTINCT 503 tool_unconfigured state (never a fake flow).
        On a unified candidate with Lin's modules the flow runs fully
        and the evidence keys are asserted instead."""
        report = _probe("flows", candidate_worktree)
        chart = report["checks"]["chart_flow"]
        assert chart["research_chart_registered"] is True
        if chart.get("file_layer_present") and \
                chart.get("research_chart_status") == "operational":
            assert chart["upload_status"] == 201
            assert chart["research_chart_status_code"] == 200
            assert "observed_facts" in chart["chart_evidence_keys"]
        else:
            state = chart["unavailable_state"]
            assert state["http"] == 503
            assert state["code"] == "tool_unconfigured"

    def test_distinct_states(self, candidate_worktree):
        report = _probe("flows", candidate_worktree)
        states = report["checks"]["states"]
        assert states["unauthenticated"]["http"] == 401
        assert states["missing_tool"]["http"] == 404
        assert states["malformed"]["http"] == 422
        assert states["rate_limited"]["http"] == 429
        assert states["rate_limited"]["code"] == "rate_limited"


class TestEvidenceVocabulary:
    """§2 (local vocabulary pinning, no candidate needed)."""

    def test_zhimski_evidence_vocabulary_pinned(self):
        """Zhimski tools' evidence models carry `calculations` — the name
        pinned since Mission 02; no rename, no alias."""

        from moneypulator.trading.strategy.engine import Decision

        fields = Decision.model_fields
        evidence_type = fields["evidence"].annotation
        assert evidence_type is not None
        names = set(getattr(evidence_type, "model_fields", {}).keys())
        assert "observed_facts" in names
        assert "calculations" in names
        assert "deterministic_calculations" not in names

    def test_lin_specialist_vocabulary_recorded(self):
        """Lin's SpecialistEvidence (verified read-only at 9cb2e85) uses
        `deterministic_calculations`; the mapping to my `calculations`
        is an explicit integration step — recorded, not aliased here."""
        record = Path(__file__).parent.parent / "docs" / (
            "research-workstation-contract.md"
        )
        text = record.read_text()
        assert "deterministic_calculations" in text
        assert "No global alias exists or is introduced" in text

    def test_strategy_name_requiredness_matrix(self):
        """§2: strategy_name is REQUIRED for demo.mission.create and NOT
        a field of any research/strategy-evaluate/dataset tool."""
        from moneypulator.tools.builtin.missions_alerts import (
            DemoMissionCreateInput,
        )
        from moneypulator.tools.builtin.trading.dataset_tools import (
            DatasetFileInput,
        )
        from moneypulator.tools.builtin.trading.research_tools import (
            ResearchChartInput,
            ResearchStrategiesInput,
            ResearchStrategyInput,
        )
        from moneypulator.tools.builtin.trading.strategy_tools import (
            EvaluateInput,
        )

        demo_required = set(
            DemoMissionCreateInput.model_fields.get(
                "strategy_name"
            ) is not None and
            getattr(DemoMissionCreateInput.model_fields["strategy_name"],
                    "is_required", lambda: True)()
            for _ in [0]
        )
        assert demo_required == {True}
        for model in (
            EvaluateInput, ResearchChartInput, ResearchStrategyInput,
            ResearchStrategiesInput, DatasetFileInput,
        ):
            assert "strategy_name" not in model.model_fields, (
                f"{model.__name__} must not carry strategy_name"
            )
