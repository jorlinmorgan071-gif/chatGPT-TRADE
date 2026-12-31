"""Reproducible contract artifact export (Mission 06).

Regenerates the published, machine-readable contract artifacts:

    python scripts/export_contracts.py

Outputs (both deterministic, sorted):

- ``docs/schemas/openapi-v1.json`` — the HTTP API contract (FastAPI's
  OpenAPI spec; superseded nothing, extended from Mission 05).
- ``docs/schemas/tools-v1.json`` — the TOOL contract catalogue: every
  registered tool with its name, description, required permissions and
  pydantic input schema.

Tool ``status`` is deliberately NOT exported: it is runtime truth
(provider configured? CLI present?) — a contract artifact must not
freeze it. Live status belongs to GET /api/v1/tools and /health/ready.

tests/test_integration_contracts.py guards both artifacts against
contract drift (semantic projection - see that file for why the guard
is not byte-level).
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


def export_artifacts(root: Path | None = None) -> dict:
    root = root or Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        from moneypulator.app import create_app
        from moneypulator.config import Settings

        settings = Settings(
            _env_file=None,
            environment="test",
            database_url=f"sqlite:///{tmp}/contracts-export.db",
            secret_key="contracts-export-not-a-real-secret",
            run_migrations=True,
            log_level="error",
        )
        app = create_app(settings)
        spec = app.openapi()
        tools = [
            {
                "name": d.name,
                "description": d.description,
                "required_permissions": sorted(d.required_permissions),
                "input_schema": d.input_schema,
            }
            for d in app.state.tools.list_descriptors()
        ]

    schemas = root / "docs" / "schemas"
    schemas.mkdir(parents=True, exist_ok=True)
    openapi_path = schemas / "openapi-v1.json"
    tools_path = schemas / "tools-v1.json"
    openapi_path.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n")
    tools_path.write_text(json.dumps(tools, indent=2, sort_keys=True) + "\n")
    print(
        f"openapi -> {openapi_path} ({len(spec['paths'])} paths); "
        f"tools -> {tools_path} ({len(tools)} tools)"
    )
    return {"openapi": spec, "tools": tools}


if __name__ == "__main__":
    export_artifacts(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
