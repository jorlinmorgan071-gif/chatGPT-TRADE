"""Environment doctor tests (Mission 07).

The doctor is the bootstrap/doctor command the directive requires: it
must pass in a correct environment and give actionable messages for a
broken one. These tests run the REAL doctor against the real
environment (no doubles): in CI/the dev sandbox that environment is by
construction the one the gates need, so a green doctor is meaningful
evidence; the failure-path checks exercise the doctor's logic with
injected conditions.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestDoctor:
    def test_doctor_passes_in_the_gate_environment(self):
        """The real doctor exits 0 and reports READY here (the same
        environment the backend gate runs in)."""
        result = subprocess.run(  # noqa: S603 - fixed interpreter+script
            [sys.executable, str(ROOT / "scripts" / "doctor.py")],
            capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 0, (
            f"doctor failed in the gate environment:\n{result.stdout}\n"
            f"{result.stderr}"
        )
        assert "environment: READY" in result.stdout
        assert "ruff check src tests alembic" in result.stdout  # next steps

    def test_doctor_reports_optional_capabilities_with_repairs(self):
        result = subprocess.run(  # noqa: S603 - fixed interpreter+script
            [sys.executable, str(ROOT / "scripts" / "doctor.py")],
            capture_output=True, text=True, timeout=120,
        )
        for capability in ("tesseract", "pgserver", "node", "z-ai"):
            lines = result.stdout.splitlines()
            line = next(
                (ln for ln in lines if capability in ln), ""
            )
            assert line, (
                f"doctor must report the optional capability {capability}"
            )
            if "[opt " in line or "[FAIL" in line:
                # Missing optionals must carry their repair on the next line
                following = lines[lines.index(line) + 1]
                assert "repair:" in following, (
                    f"missing {capability} must print an actionable repair"
                )

    def test_doctor_detects_wrong_python(self, monkeypatch):
        """A 3.10 interpreter must fail the REQUIRED python check with a
        repair message (the doctor is often run precisely because the
        environment is wrong)."""
        from scripts.doctor import check_python

        monkeypatch.setattr(
            "sys.version_info", (3, 10, 0), raising=False
        )
        monkeypatch.setattr("sys.version", "3.10.0")
        assert check_python() is False

    def test_doctor_detects_foreign_install(self, monkeypatch, tmp_path):
        """A package resolving outside this checkout must FAIL with the
        editable-install repair (a stray installed copy would silently
        run instead of the working tree)."""
        import scripts.doctor as doctor

        foreign = tmp_path / "site-packages" / "moneypulator" / "__init__.py"
        monkeypatch.setattr(
            "moneypulator.__file__", str(foreign), raising=False,
        )
        assert doctor.check_editable_install() is False
