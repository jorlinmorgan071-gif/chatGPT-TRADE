# Moneypulator — Core Platform

Moneypulator is an AI-powered trading intelligence and autonomous
demo-simulation platform. This repository contains the **core platform
services** (Mission 01 / platform foundation): the agent registry, tool
registry, orchestration engine, memory engine, event infrastructure,
security layer and the HTTP API that the product's feature agents build on.

**Status:** foundation complete and tested — see `docs/architecture.md`.
No broker or market-data integration is faked: where a provider is not
configured, the platform reports `unconfigured` and refuses to serve.

## Stack

- Python 3.12, FastAPI, Pydantic v2 (typed contracts)
- SQLAlchemy 2 + Alembic migrations; SQLite by default (PostgreSQL-ready)
- pytest for the integration suite; ruff + mypy enforced

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                  # adjust to taste; safe defaults

# Run all migrations and start the API on 127.0.0.1:8000
moneypulator                           # or: python -m moneypulator

# Mission worker for async jobs (separate process, same database)
moneypulator-worker                    # or: python -m moneypulator.worker

# Interactive API docs
open http://127.0.0.1:8000/docs
```

AI agent turns (free models only, per-turn provenance) run via
`POST /api/v1/ai/conversations/{id}/agent-turn`; file intelligence
(PDF incl. OCR, DOCX/XLSX/CSV, images with OCR + free vision) starts
at `POST /api/v1/files`. See `docs/runbook.md`.

Long-running missions are enqueued non-blocking via
`POST /api/v1/mission-jobs` (202) and executed by the worker; short
workflows stay synchronous on `POST /api/v1/missions`. Full operations
guide: [docs/runbook.md](docs/runbook.md).

The server runs `alembic upgrade head` on startup (disable with
`MONEYPULATOR_RUN_MIGRATIONS=false`).

### Bootstrapping the first admin

Set `MONEYPULATOR_BOOTSTRAP_ADMIN_TOKEN=<long-random-secret>` before the
first start: the platform then ensures an `admin` user whose API key is
exactly that token. Alternatively, any existing admin can create users and
API keys via `POST /api/v1/users` and `POST /api/v1/auth/api-keys`.

```bash
curl -H "Authorization: Bearer $ADMIN_TOKEN" http://127.0.0.1:8000/api/v1/auth/whoami
```

## Development
### Bootstrap / environment doctor

One command checks the full project environment and prints the exact
repair for anything missing (a missing tool is an environment failure
to repair - never a reason to alter tests):

    python scripts/doctor.py

It verifies Python >= 3.12, the editable install of THIS checkout, the
gate tools (ruff/mypy/pytest), alembic, and reports optional
capabilities (tesseract OCR, pgserver for the PostgreSQL suite, node
for frontend gates, the z-ai CLI for opt-in live checks) with their
precise enable commands.
 commands

| Task | Command |
|---|---|
| Run tests | `pytest` |
| Lint | `ruff check src tests alembic` |
| Type check | `mypy` |
| Migrate DB | `alembic upgrade head` (uses `MONEYPULATOR_DATABASE_URL`) |
| New migration | edit `src/moneypulator/db/models.py`, then `alembic revision --autogenerate -m "..."` |
| Run server | `moneypulator` |

## Environment configuration

All settings use the `MONEYPULATOR_` prefix; see `.env.example` and
`docs/environment-variables.md` for the full reference. Highlights:

- `MONEYPULATOR_DATABASE_URL` — SQLite default; any SQLAlchemy URL works.
- `MONEYPULATOR_SECRET_KEY` — **required in production**; ephemeral in dev
  (reported as a degraded health state).
- `MONEYPULATOR_REAL_TRADING_ENABLED` — real-money trading is **off by
  default** and additionally requires
  `MONEYPULATOR_REAL_TRADING_ACK=REAL-TRADING-ENABLED-I-ACCEPT-RISK`.

## Testing

The suite (100+ integration tests) runs against real per-test SQLite
databases created by the actual Alembic migrations — no production mocks:

```bash
pytest          # full suite
pytest tests/test_orchestration.py -v
```

## Frontend (MORGÆN workstation)

The web client lives in [`frontend/`](frontend/README.md) — a React 18 +
TypeScript trading intelligence workstation built on this API. It talks to
the same-origin `/api/v1` in development (Vite proxy) and can be enabled
for cross-origin deployments with `MONEYPULATOR_CORS_ORIGINS`.

```bash
cd frontend
npm install
npm run dev      # http://localhost:5173 with the API on :8000
```

See [frontend/README.md](frontend/README.md) for the full command set,
architecture and the honest capability classification.


## Repository layout

```
src/moneypulator/     core package (config, db, events, security, memory,
                      tools, agents, orchestration, observability, api)
alembic/              migration environment and versions
tests/                integration test suite
frontend/             MORGÆN workstation (React + TypeScript web client)
docs/                 architecture, contracts and integration guides
```

Full map: `docs/folder-structure.md`.

## Documentation

- Canonical API & tool contract catalogue: `docs/contract-catalogue.md` (machine artifacts under `docs/schemas/`)

- [Architecture overview](docs/architecture.md)
- [Database schema](docs/database-schema.md)
- [Agent interface contract](docs/agent-contract.md)
- [Tool interface contract](docs/tool-contract.md)
- [API conventions](docs/api-conventions.md)
- [Security](docs/security.md)
- [Environment variables](docs/environment-variables.md)
- [Error handling](docs/error-handling.md)
- [Testing](docs/testing.md)
- [Runbook: API, worker, market data, troubleshooting](docs/runbook.md)
- [Integration guide for feature agents](docs/integration-guide.md)

## Contribution conventions

1. Work only on your assigned `agent/<name>-...` branch; never merge to
   `main` yourself.
2. Every change keeps `ruff check`, `mypy` and `pytest` green.
3. Models change **only** together with an Alembic migration (a test
   enforces schema parity).
4. New tools/agents/events follow the existing contracts
   (`docs/tool-contract.md`, `docs/agent-contract.md`).
5. Never commit secrets; logs and errors must stay redacted.
6. Commit messages: `type(scope): summary` — coherent, completed milestones.

## License

MIT — see [LICENSE](LICENSE).
