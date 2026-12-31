"""Reproducible OpenAPI schema export (Mission 05 §4).

Regenerates the published API contract artifact:

    python scripts/export_openapi.py [output-path]

Defaults to docs/schemas/openapi-v1.json. The output is deterministic
(sorted keys, stable component names) so a committed artifact can be
diffed in CI to catch contract drift (see
tests/test_integration_contracts.py).

The app boots on a throwaway migrated SQLite database so startup
side-effects (registry snapshots, events) complete against real tables
and do not pollute the schema with error paths.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


def export_spec(output: Path | None = None) -> dict:
    output = output or (
        Path(__file__).resolve().parents[1] / "docs" / "schemas" / "openapi-v1.json"
    )
    with tempfile.TemporaryDirectory() as tmp:
        from moneypulator.app import create_app
        from moneypulator.config import Settings

        settings = Settings(
            _env_file=None,
            environment="test",
            database_url=f"sqlite:///{tmp}/schema-export.db",
            secret_key="schema-export-not-a-real-secret",
            run_migrations=True,
            log_level="error",
        )
        app = create_app(settings)
        spec = app.openapi()

    output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(spec, indent=2, sort_keys=True) + "\n"
    output.write_text(payload)
    print(f"openapi schema written to {output} ({len(spec['paths'])} paths)")
    return spec


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    export_spec(target)
