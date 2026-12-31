"""Mission 06: contract tests against Lin's REAL file-intelligence layer.

A detached git worktree of ``agent/lin-platform`` at an EXACT SHA is
created read-only (his tree is never merged or modified). The probe
script (``tests/lin_contract_probe.py``) runs as a SUBPROCESS inside that
worktree, boots HIS real app (Settings, migrations, FileIntake, tools,
registry) and drives genuine files through the real HTTP surface. The
JSON report is asserted here, proving the contracts Zhimski's
``research.chart`` / ``documents.research`` consume:

- exact tool names, operational statuses, permission scopes;
- image ownership isolation (cross-user 404), unauthenticated 401,
  non-image 422;
- OCR provenance on a genuinely rendered, labelled chart image;
- the vision-CONSENT default (false) and routing disclosure;
- the honest unavailable state when the OCR engine is missing;
- pdf/document extraction anchor shapes.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from .conftest import auth, eurusd_spec  # noqa: F401  (fixture availability)

#: Lin's branch, pinned at the exact SHA these tests exercise
#: (verified via git ls-remote; read-only worktree, never merged).
#: Override with the LIN_SHA environment variable to re-run this suite
#: against a future AUTHORISED integration candidate; the default is the
#: recorded, verified SHA (mission boundary: never a peer tip assumed
#: current without re-verification).

LIN_SHA = os.environ.get("LIN_SHA", "7a33d94e61a62769f979c2542e22340a9b3cb549")
LIN_BRANCH = "origin/agent/lin-platform"
PROBE = Path(__file__).parent / "lin_contract_probe.py"


@pytest.fixture(scope="module")
def lin_worktree(tmp_path_factory):
    """Detached read-only worktree of Lin's branch at LIN_SHA."""
    worktree = tmp_path_factory.mktemp("lin-wt") / "lin"
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(worktree), LIN_SHA],
        cwd=Path(__file__).parent.parent, check=True, capture_output=True,
    )
    yield worktree
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(worktree)],
        cwd=Path(__file__).parent.parent, capture_output=True,
    )


#: Interpreter for the probe subprocess. Default: the test runner's own
#: interpreter (it carries the full image/document stack through the dev
#: + intake extras). Override for environments where the runner lacks
#: them (clean-venv reproducibility runs): PROBE_INTERPRETER on the
#: environment selects a different interpreter; Lin's code is imported
#: from the WORKTREE via PYTHONPATH, not from the interpreter's site-packages.
PROBE_INTERPRETER = os.environ.get("PROBE_INTERPRETER", sys.executable)


def _probe(case: str, worktree: Path, *, no_tesseract: bool = False) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(worktree / "src")
    if no_tesseract:
        # Keep the probe interpreter's bin dir (no tesseract there) but
        # drop /usr/bin (where the system tesseract lives): his code then
        # honestly reports ocr_available=False.
        env["PATH"] = str(Path(PROBE_INTERPRETER).parent)
    result = subprocess.run(
        [PROBE_INTERPRETER, str(PROBE), case],
        cwd=str(worktree), env=env, capture_output=True, text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return json.loads(lines[-1])


class TestLinToolInventory:
    def test_file_tools_present_operational_with_scopes(self, lin_worktree):
        report = _probe("tools_inventory", lin_worktree)
        tools = report["checks"]["tools"]
        for name in (
            "file.image.analyze", "file.list",
            "file.pdf.extract", "file.document.extract",
        ):
            entry = tools[name]
            assert entry is not None, f"{name} missing from his registry"
            assert entry["status"] == "operational", entry
            assert sorted(entry["required_permissions"]) == [
                "files:read", "tools:invoke",
            ]


class TestRealImageContract:
    def test_default_is_no_vision_routing_and_real_ocr(self, lin_worktree):
        """Default (vision omitted) must NOT route the image to any model,
        must return real OCR from the labelled chart, and the exact fields
        research.chart consumes."""
        report = _probe("image_analyze", lin_worktree)
        default = report["checks"]["default_vision_omitted"]
        assert default["status"] == 200
        output = default["output"]
        # Exact consumed fields
        assert output["format"] == "png"
        assert output["width"] > 100 and output["height"] > 100
        assert output["file_id"]
        assert output["file_name"] == "chart.png"
        assert output["ocr_available"] is True
        assert "EURUSD" in output["ocr_text"]     # REAL OCR on a real image
        assert output["visual_analysis"] is None   # no vision by default
        assert output["vision_model"] is None
        assert "no external model routing" in output["routing_disclosure"]
        assert "not requested" in output["uncertainty_note"]

    def test_vision_true_changes_routing_disclosure(self, lin_worktree):
        report = _probe("image_analyze", lin_worktree)
        consent = report["checks"]["vision_true"]
        assert consent["status"] == 200
        # In this sandbox no free vision model is configured: the honest
        # disclosure says requested-but-unavailable (never a fabrication).
        assert consent["routing_disclosure"] and (
            "no free" in consent["routing_disclosure"]
            or "vision model" in consent["routing_disclosure"]
        )

    def test_ownership_isolation_and_auth(self, lin_worktree):
        report = _probe("image_analyze", lin_worktree)
        assert report["checks"]["cross_user_status"] == 404
        assert report["checks"]["unauthenticated_status"] == 401
        assert report["checks"]["non_image_status"] == 422
        assert report["checks"]["upload_status"] == 201
        assert report["checks"]["file_list"]["status"] == 200
        assert report["checks"]["file_list"]["count"] >= 1

    def test_honest_unavailable_state_without_ocr_engine(self, lin_worktree):
        """PATH stripped of the system tesseract -> ocr_available False,
        empty OCR text, explicit disclosure: never fabricated."""
        report = _probe("image_no_ocr", lin_worktree, no_tesseract=True)
        output = report["checks"]["default_vision_omitted"]["output"]
        assert output["ocr_available"] is False
        assert output["ocr_text"] == ""


class TestRealDocumentContracts:
    def test_pdf_extract_pages_anchors(self, lin_worktree):
        report = _probe("pdf_extract", lin_worktree)
        assert report["checks"]["pdf_extract"]["status"] == 200
        output = report["checks"]["pdf_extract"]["output"]
        assert output["format"] == "pdf"
        assert output["file_id"]
        pages = output["pages"]
        assert pages[0]["page"] == 1            # 1-based page anchors
        assert "contract size 100000" in pages[0]["text"]   # embedded text
        assert pages[0]["ocr_used"] is False    # embedded, honestly marked
        assert "ocr_available" in output

    def test_xlsx_extract_sheet_row_anchors(self, lin_worktree):
        report = _probe("xlsx_extract", lin_worktree)
        assert report["checks"]["xlsx_extract"]["status"] == 200
        output = report["checks"]["xlsx_extract"]["output"]
        assert output["format"] == "xlsx"
        sheet = output["sheets"][0]
        assert sheet["sheet"] == "Terms"
        rows = sheet["rows"]
        assert rows[0]["row"] == 1               # 1-based row anchors
        assert rows[1]["cells"][0] == "contract size"

    def test_txt_extract_line_anchors(self, lin_worktree):
        report = _probe("txt_extract", lin_worktree)
        assert report["checks"]["txt_extract"]["status"] == 200
        output = report["checks"]["txt_extract"]["output"]
        lines = output["lines"]
        assert lines[0]["line"] == 1             # 1-based line anchors
        assert "RSI(14)" in lines[0]["text"]


@pytest.fixture()
def grant_files_read(monkeypatch):
    """My branch's Permission enum predates Lin's FILES_READ member; grant
    the pinned value at the resolver boundary (clearly-named test seam)."""
    from moneypulator.security import auth as auth_mod
    from moneypulator.security import permissions as perms

    original = perms.resolve_permissions

    def patched(role: str, scopes: list[str] | None) -> frozenset[str]:
        base = original(role, scopes)
        return base | {"files:read"} if role == "user" else base

    monkeypatch.setattr(perms, "resolve_permissions", patched)
    monkeypatch.setattr(auth_mod, "resolve_permissions", patched)


class TestResearchChartVisionConsent:
    """My side of the contract: research.chart propagates consent and the
    routing disclosure (fixture implements the pinned contract)."""

    def test_default_is_no_vision(
            self, client, alice, app, monkeypatch, grant_files_read):
        from ._lin_file_contract import (
            ContractFixtureFileStore,
            LinFileImageAnalyzeContractFixture,
        )
        from .test_chart_research_workflow import make_chart_png

        store = ContractFixtureFileStore()
        tool = LinFileImageAnalyzeContractFixture(store)
        monkeypatch.setitem(app.state.tools._tools, tool.name, tool)
        store.add("fil_vision0001", name="chart.png", mime="image/png",
                  data=make_chart_png(), user_id=alice["user_id"])
        response = client.post(
            "/api/v1/tools/research.chart/invoke", headers=auth(alice),
            json={"input": {"file_id": "fil_vision0001"}},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        # No consent -> no vision output, routing disclosure surfaced
        assert output["vision_observations"]["text"] is None
        assert "no external model routing" in str(
            output["vision_observations"]["routing_disclosure"]
        )
        assert any("provider routing disclosure" in fact
                   for fact in output["evidence"]["observed_facts"])
        assert output["stages"][0]["provenance"]["vision_consent"] is False

    def test_explicit_consent_enables_vision_path(
            self, client, alice, app, monkeypatch, grant_files_read):
        from ._lin_file_contract import (
            ContractFixtureFileStore,
            LinFileImageAnalyzeContractFixture,
        )
        from .test_chart_research_workflow import make_chart_png

        store = ContractFixtureFileStore()
        tool = LinFileImageAnalyzeContractFixture(store, vision_responses={
            "fil_vision0002": (
                "This appears to be a GBPUSD hourly chart. UNCERTAINTY: "
                "timeframe label may be misread."
            ),
        })
        monkeypatch.setitem(app.state.tools._tools, tool.name, tool)
        store.add("fil_vision0002", name="chart.png", mime="image/png",
                  data=make_chart_png(title="EURUSD H1"),
                  user_id=alice["user_id"])
        response = client.post(
            "/api/v1/tools/research.chart/invoke", headers=auth(alice),
            json={"input": {
                "file_id": "fil_vision0002", "vision_consent": True,
            }},
        )
        assert response.status_code == 200
        output = response.json()["output"]
        assert output["vision_observations"]["text"].startswith(
            "This appears to be a GBPUSD"
        )
        assert "sent to the FREE vision model" in str(
            output["vision_observations"]["routing_disclosure"]
        )
        assert output["stages"][0]["provenance"]["vision_consent"] is True
        # OCR-vs-vision disagreement still detected
        assert any("OCR instrument candidates" in d and "disagree" in d
                   for d in output["evidence"]["disagreements"])
