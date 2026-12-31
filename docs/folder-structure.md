# Folder Structure

```
moneypulator/
├── README.md                     project entry point
├── LICENSE                       MIT
├── pyproject.toml                deps, tool config (ruff/mypy/pytest), entry points
├── alembic.ini                   migration configuration (URL resolved in env.py)
├── .env.example                  documented environment template (no real secrets)
├── alembic/
│   ├── env.py                    migration environment; URL from app/env/injection
│   ├── script.py.mako            revision template
│   └── versions/                 one revision: initial platform schema
├── .github/workflows/ci.yml      lint + type check + tests on every push
├── docs/                         architecture and contracts (this directory)
├── src/moneypulator/
│   ├── __init__.py               package version
│   ├── __main__.py               `moneypulator` console entry (uvicorn)
│   ├── app.py                    application factory; migrations; wiring; lifespan
│   ├── common.py                 ids, clock, hashing, redaction
│   ├── config.py                 Settings + security invariants
│   ├── errors.py                 AppError taxonomy and stable error codes
│   ├── logging.py                JSON logging, correlation, redaction
│   ├── db/
│   │   ├── base.py               DeclarativeBase, id/timestamp mixins, naming
│   │   ├── models.py             all 22 tables
│   │   └── session.py            engine builder (SQLite pragmas), ping
│   ├── events/
│   │   ├── contracts.py          EventName catalogue + Event envelope
│   │   ├── bus.py                in-process bus, subscriber isolation
│   │   ├── store.py              persistence, notification fan-out
│   │   └── ambient.py            transactional binding for subscribers
│   ├── security/
│   │   ├── permissions.py        roles, permission sets, real-trading tier
│   │   ├── auth.py               SecurityService (keys/sessions/principals)
│   │   ├── audit.py              in-transaction + independent audit writers
│   │   └── rate_limit.py         token bucket
│   ├── memory/service.py         conversations, messages, memories (isolated)
│   ├── trading/                 Zhimski deterministic trading intelligence
│   │   ├── instruments.py        typed, validated contract metadata
│   │   ├── trade_math.py         Decimal trade arithmetic (pips, P&L, costs)
│   │   ├── stats.py              descriptive + performance statistics
│   │   ├── montecarlo.py         reproducible bootstrap + capped Kelly
│   │   ├── risk/sizing.py        position sizing on the volume grid
│   │   ├── ta/                   ohlcv, indicators, structure, fibonacci
│   │   ├── strategy/             models, versioned catalog, engine
│   │   └── backtest/             costs, no-look-ahead engine, validation
│   ├── tools/
│   │   ├── types.py              Tool ABC (generic input), ToolContext
│   │   ├── registry.py           validation/permission/status/timeout/recording
│   │   └── builtin/              calculator, clock, memory tools, market seam
│   │       └── trading/          19 Zhimski tools (math/ta/strategy/backtest)
│   ├── agents/
│   │   ├── types.py              definitions, capabilities, statuses
│   │   ├── registry.py           register/discover/heartbeat/persist snapshot
│   │   ├── builtin.py            analyst + archivist executors
│   │   └── zhimski.py            zhimszki-quant dispatch agent
│   ├── orchestration/
│   │   ├── models.py             TaskSpec/TaskOutcome/MissionRecord
│   │   ├── workflows.py          workflow definitions + planning/aggregation
│   │   └── engine.py             parallel execution, per-task transactions
│   ├── ai/                       free-model core
│   │   ├── contracts.py           model/provider/routing contracts
│   │   ├── roster.py              data-driven model roster (verified only)
│   │   ├── router.py              free-only selection + deterministic fallback
│   │   ├── service.py             turn lifecycle + provenance persistence
│   │   └── providers/             zai_cli.py (verified) + openai_compat.py
│   ├── files/                     secure intake + extraction engines
│   │   ├── intake.py              signature validation, storage, lifecycle
│   │   └── extract.py             PDF(+OCR)/TXT/MD/CSV/DOCX/XLSX/images
│   ├── worker/                   mission job queue + worker process
│   │   ├── queue.py              enqueue/claim/lease/retry/dead-letter
│   │   ├── runner.py             poll loop, heartbeat, graceful shutdown, CLI
│   │   ├── __init__.py │ __main__.py
│   ├── observability/health.py   component health + readiness aggregation
│   └── api/
│       ├── deps.py               db session, principal, require(permission)
│       ├── middleware.py         request ids/access log, rate limiting
│       ├── errors.py             problem-envelope handlers
│       ├── schemas.py            request/response models
│       └── routes/               health, auth(+users), conversations, memories,
│                                 agents, tools, missions, telemetry
│                                 (events/audit/notifications)
└── tests/                        integration suite (per-test migrated SQLite)
    ├── conftest.py               fixtures + seeding helpers
    ├── test_config.py            validation invariants
    ├── test_migrations.py        upgrade, persistence, FK integrity, parity
    ├── test_health.py            honest readiness states
    ├── test_auth.py              credentials, sessions, scopes, bootstrap
    ├── test_isolation.py         cross-user access is impossible
    ├── test_memory.py            CRUD, search, correction, export
    ├── test_agents.py            registry lifecycle and discovery
    ├── test_tools.py             validation, permissions, timeouts, honesty
    ├── test_orchestration.py     success/partial/failure, conflicts, history
    ├── test_events.py            contracts, persistence, access control
    └── test_rate_limit.py        429 + Retry-After behaviour

    Zhimski additions (branch agent/zhimski-intelligence):
    test_trading_instruments/trade_math/stats/montecarlo/sizing.py,
    test_ta_ohlcv/indicators/structure/fibonacci.py,
    test_strategy_engine.py, test_backtest_engine/validation.py,
    test_trading_tools.py, test_zhimski_agent.py,
    test_workflow_strategy_research.py
```

Naming conventions:

- Ids: prefixed opaque tokens (`usr_`, `cnv_`, `mem_`, `msn_`, `tsk_`,
  `tex_`, `evt_`, `aud_`, `ntf_`, `trc_`, `req_`).
- Tables: plural snake_case; constraints use the naming convention in
  `db/base.py` (stable names for Alembic).
- Tools: `<domain>.<action>` (`math.evaluate`, `memory.recall`).
- Events: `UPPER_SNAKE` from the closed catalogue in `events/contracts.py`.
- Endpoints: `/api/v1/<plural-resource>`, kebab-case path segments.
