"""Refresh + verify the machine-readable integration manifest
(Mission 07 §3).

    python scripts/export_manifest.py

Layer model (deliberate):

- RECORDED layer (committed by hand, verified by tests): peer SHAs and
  their roles, per-surface contract facts, interlock expectations,
  findings. These are facts verified READ-ONLY from peer source; the
  script re-verifies them against the actual remote refs when present.
- COMPUTED layer (refreshed by this script from this checkout): my
  commit, the OpenAPI version, the tool-catalogue count, the current
  migration heads.

In a single-branch checkout (CI) the peer refs are absent: the script
refreshes the computed layer, reports the peer verification as
skipped-with-reason, and still exits 0 - nothing is silently faked.
tests/test_peer_compatibility.py enforces both layers.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs" / "schemas" / "integration-manifest.json"
PEER_BRANCHES = [
    "agent/zhimski-intelligence",
    "agent/eurelia-market",
    "agent/morgaen-experience",
]


def _git(args: list[str]) -> str | None:
    try:
        proc = subprocess.run(  # noqa: S603 - fixed binary
            ["git", *args], capture_output=True, text=True, check=True,
            cwd=ROOT,
        )
        return proc.stdout.strip()
    except subprocess.CalledProcessError:
        return None


def _ref_available(ref: str) -> bool:
    return _git(["rev-parse", "--verify", "--quiet", ref]) is not None


def computed_layer() -> dict:
    """Facts derived from THIS checkout (always available)."""
    import tempfile

    from moneypulator.app import create_app
    from moneypulator.config import Settings

    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            _env_file=None,
            environment="test",
            database_url=f"sqlite:///{tmp}/manifest-export.db",
            secret_key="manifest-export-not-a-real-secret",
            run_migrations=True,
            log_level="error",
        )
        app = create_app(settings)
        spec = app.openapi()
        tool_count = len(app.state.tools.list_descriptors())

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    heads = sorted(ScriptDirectory.from_config(cfg).get_heads())

    return {
        "commit": _git(["rev-parse", "HEAD"]) or "unknown",
        "api_version": spec.get("info", {}).get("version", "unknown"),
        "tool_count": tool_count,
        "migration_heads": heads,
    }


def main() -> int:
    if not MANIFEST.exists():
        print(f"missing manifest artifact: {MANIFEST}")
        return 1
    manifest = json.loads(MANIFEST.read_text())

    computed = computed_layer()
    manifest["component"]["commit"] = computed["commit"]
    manifest["component"]["api_version"] = computed["api_version"]
    manifest["component"]["tool_catalogue"]["tool_count"] = computed[
        "tool_count"
    ]
    manifest["component"]["migration_heads"] = computed["migration_heads"]

    # Recorded-layer verification against the ACTUAL remote refs.
    drift: list[str] = []
    verified: list[str] = []
    for branch in PEER_BRANCHES:
        recorded = manifest["peers"][branch]["sha"]
        if _ref_available(f"origin/{branch}"):
            actual = _git(["rev-parse", f"origin/{branch}"])
            if actual != recorded:
                drift.append(f"{branch}: recorded {recorded} != actual {actual}")
            else:
                verified.append(f"{branch}@{actual[:12]}")
        else:
            verified.append(f"{branch}: refs absent in this checkout (skipped)")

    MANIFEST.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(f"manifest refreshed: {MANIFEST}")
    print(f"  component commit: {computed['commit'][:12]}")
    print(f"  api version: {computed['api_version']}; tools: {computed['tool_count']}")
    print(f"  migration heads: {computed['migration_heads']}")
    for line in verified:
        print(f"  peer verified: {line}")
    if drift:
        print("PEER SHA DRIFT (update the recorded layer deliberately):")
        for line in drift:
            print(f"  {line}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
