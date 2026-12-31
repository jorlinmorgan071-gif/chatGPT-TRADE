# Database Schema

Default engine: SQLite (WAL, foreign keys ON, busy timeout 5 s). Any
SQLAlchemy URL works — money uses `Numeric(20, 8)`, never floats. The schema
lives in `src/moneypulator/db/models.py` and is created exclusively by
Alembic migration `7ea7be7dc5ee` (initial platform schema). A test enforces
that the migrated database equals the models.

## Identity and security

| Table | Purpose / key columns |
|---|---|
| `users` | `id usr_…`, unique `username`, `role` (admin/user/service), `is_active`. |
| `auth_identities` | External identities: `(provider, provider_subject)` unique, `user_id` FK. Google OIDC rows go here once implemented. |
| `api_keys` | `key_id` (public), `secret_hash` (sha256 of secret — raw value never stored), `scopes` JSON (narrowing), `revoked_at`. |
| `sessions` | `token_hash` unique, `expires_at`, `revoked_at`, `last_seen_at`. |

## Memory engine

| Table | Purpose |
|---|---|
| `conversations` | Owner-scoped threads (`user_id`, `title`, `status`); index `(user_id, created_at)`. |
| `messages` | `conversation_id` FK, denormalised `user_id` (isolation), `role` (user/assistant/system/tool), `content`, `metadata` JSON. |
| `memories` | Long-term store: `kind` (note/preference/investigation/analysis/decision/journal), `title`, `content`, `tags` JSON, `importance` 0–10, `source`, `updated_by`. |

## AI core and orchestration

| Table | Purpose |
|---|---|
| `agents` | Registry snapshot: capabilities JSON, version, status, `is_builtin`, `last_heartbeat_at`. |
| `missions` | One orchestration run: `trace_id`, `workflow`, `requested_by_user_id`, `status` (running/succeeded/partial/failed), `input`/`summary` JSON, `error_count`, timings. |
| `mission_tasks` | Per-task record: `task_key`, `capability`, `assigned_agent_id`, `status`, `attempts`, `input`/`output`/`error` JSON, `duration_ms`. |
| `mission_jobs` | Durable async queue (Mission 03 worker): `user_id`, `workflow`, `input`, per-user unique `idempotency_key`, `status` (queued/running/succeeded/partial/failed/cancelled/dead), `attempts`/`max_attempts`, `leased_by`/`lease_expires_at`, `next_run_at`, `trace_id`, `mission_id`, structured `failure`, timestamps. Claims are conditional UPDATEs (exactly-once). |
| `tool_executions` | Every invocation: `trace_id`, `mission_id?`, `tool_name`, `principal_user_id`, `input`, `status` (succeeded/failed/timed_out/unconfigured), `error`, `output`, `duration_ms`. |

## Events, audit, notifications

| Table | Purpose |
|---|---|
| `events` | Validated event log: `name`, `version`, `producer`, `occurred_at`, `correlation_id` (request/trace), `causation_id` (mission/tool), `actor_user_id`, `payload` JSON. Index `(name, occurred_at)`. |
| `audit_events` | Security-relevant trail: `action`, `resource`, `result` (allowed/denied/failure), `reason`, `details` JSON, `correlation_id`. Denials persist in independent transactions. |
| `notifications` | User-facing notices (kind, title, body, data JSON, `read_at`). |

## Trading domain (schema established; feature agents build here)

| Table | Purpose |
|---|---|
| `market_observations` | Provider-sourced observations: `provider`, `instrument`, `timeframe`, `observed_at`, `payload` JSON. Quotes persist with the empty timeframe, candles with theirs — idempotent per (provider, instrument, timeframe, observed_at), bounded retention. |
| `strategies` | Registered strategies: `user_id?`, `kind`, `parameters` JSON, `status` (draft/active/archived), `evidence` JSON. |
| `demo_accounts` | Simulated accounts: `broker`, `currency`, `starting_balance`, `current_balance`, `status`. |
| `orders` | `demo_account_id` FK, `instrument`, `side`, `order_type`, `quantity`, `limit_price?`, `status`, `broker_order_id`, `idempotency_key?` (duplicate-order protection, indexed per user), timings. |
| `positions` | `demo_account_id` FK, `instrument`, `side`, `quantity`, `avg_price`, `realized_pnl`, `status`, timings. |
| `journal_entries` | Trading journal: `occurred_at`, `title`, `content`, `tags`, `trade_refs` JSON. |
| `performance_metrics` | Named metrics per period: `metric_name`, `period_start/end`, `value`, `unit`, `source`. |

## Forward observation & evaluation (Zhimski, Mission 03)

| Table | Purpose / key columns |
|---|---|
| `forward_decisions` | Immutable pre-registered strategy decisions: `instrument`, `timeframe`, `strategy_kind`/`version`, `action` (BUY/SELL/WAIT), `decided_at`, market snapshot JSON, `data_source`, entry/stop/target, `horizon_bars`/`horizon_end_at`, evaluation rules JSON, evidence JSON. No mutable status column - "evaluated" derives from the evaluation row. |
| `forward_evaluations` | One outcome per decision (UNIQUE `decision_id`): `outcome` (target_hit/invalidated/neither/unevaluable/abstained), terminal price, MFE/MAE (price + pct), elapsed bars/seconds, used-observation range, detail JSON. Written exactly once; idempotent. |
| `risk_limits` (Eurelia) | Per-user server-enforced demo risk limits: per-trade risk pct, position value, aggregate exposure, open positions, daily loss pct, drawdown pct, min trade interval, allowed instruments JSON, emergency stop + reason/timestamp. |
| `demo_missions` (Eurelia) | Persistent demo missions: account FK, strategy name/version, config JSON, state (paused/running/completed/failed/halted), state_reason, start/end/last-tick timings. |
| `demo_mission_events` (Eurelia) | Append-only mission journal: state changes, checkpoints, observations, decisions (kind, payload, occurred_at). |
| `alert_rules` (Eurelia) | User-scoped alert rules: instrument, kind (price_above/price_below/percent_change), threshold, window, cooldown, status, last-triggered tracking. |

## Integrity rules

- All user-owned rows: `user_id NOT NULL` + `FOREIGN KEY … ON DELETE CASCADE`.
- Trading rows are bound to demo accounts (`orders`/`positions` cannot
  exist without one) — real-money operations have no tables at all until
  explicitly enabled.
- Secrets appear only as sha-256 hashes; no token/password columns exist.
- Constraint names follow the naming convention in `db/base.py`, keeping
  migrations deterministic.

## Changing the schema

1. Edit `src/moneypulator/db/models.py`.
2. `alembic revision --autogenerate -m "…"` (review the generated file).
3. `alembic upgrade head`, then `pytest` — `test_migrations.py` fails if
   the migration and models drift apart.
