# One-backend capability matrix (Mission 10 · B1)

Generated read-only from the four frozen branch tips by `scripts/candidate_matrix.py` (no checkout, no merge, no write).

Tool counts are SOURCE-DEFINED tool classes (class-level `name = "..."` attributes), not live-registry counts; live registration is proven by the candidate assembly's step-1 boot gate on the resolved union. The matrix is stale if any recorded branch commit no longer matches the remote tip — `tests/test_candidate_matrix.py` guards it (invalidation rule).

| Branch | Ref | Commit | Routes | Tools |
|---|---|---|---|---|
| `lin` | `origin/agent/lin-platform` | `1e135a708c8c` | 49 | 51 |
| `zhimski` | `origin/agent/zhimski-intelligence` | `0a5015d455c0` | 41 | 61 |
| `eurelia` | `origin/agent/eurelia-market` | `b37b6b07464d` | 42 | 52 |
| `morgaen` | `origin/agent/morgaen-experience` | `c15da40902b9` | 41 | 47 |

## Route co-residence analysis

- Shared across branches with IDENTICAL file content (base lineage, no merge decision): **0**
- Defined by only ONE branch (purely additive at assembly): **9**
- Same (method, path) with file content that differs SOMEWHERE across branches: **41** — each entry below is classified: CONVERGED to lin's content (no conflict) or CONFLICT CANDIDATE (both sides changed differently since the merge base)

  - `DELETE /api/v1/agents/{agent_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/agents.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `DELETE /api/v1/auth/api-keys/{key_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `DELETE /api/v1/auth/sessions/{session_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `DELETE /api/v1/memories/{memory_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/memories.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/agents` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/agents.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `GET /api/v1/agents/{agent_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/agents.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `GET /api/v1/audit-events` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/telemetry.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/auth/api-keys` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/auth/sessions` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/auth/whoami` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/conversations` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/conversations.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/conversations/{conversation_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/conversations.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/conversations/{conversation_id}/messages` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/conversations.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/events` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/telemetry.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/memories` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/memories.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/memories/export` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/memories.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/memories/{memory_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/memories.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/mission-jobs` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/mission_jobs.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/mission-jobs/{job_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/mission_jobs.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/missions` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/missions.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `GET /api/v1/missions/workflows` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/missions.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `GET /api/v1/missions/{mission_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/missions.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `GET /api/v1/notifications` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/telemetry.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/tools` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/tools.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /api/v1/users` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `GET /health/live` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/health.py'] · changed vs merge-base: ['lin']
  - `GET /health/ready` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/health.py'] · changed vs merge-base: ['lin']
  - `PATCH /api/v1/memories/{memory_id}` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/memories.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/agents` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/agents.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `POST /api/v1/agents/{agent_id}/heartbeat` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/agents.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `POST /api/v1/auth/api-keys` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/auth/sessions` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/conversations` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/conversations.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/conversations/{conversation_id}/messages` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/conversations.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/memories` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/memories.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/mission-jobs` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/mission_jobs.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/mission-jobs/{job_id}/cancel` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/mission_jobs.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/missions` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/missions.py'] · changed vs merge-base: ['eurelia', 'lin'] · CONVERGED to lin's content: ['eurelia']
  - `POST /api/v1/notifications/{notification_id}/read` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/telemetry.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/tools/{tool_name}/invoke` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/tools.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**
  - `POST /api/v1/users` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/api/routes/auth.py'] · changed vs merge-base: ['eurelia', 'lin'] **CONFLICT CANDIDATE**

## Tool-registry co-residence analysis

- Shared, identical implementation: **4**
- Unique to one branch (additive): **23**
- Same tool name, DIVERGENT implementation (collision — merge must pick or union): **43**

  - `alerts.evaluate` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `alerts.rule.set` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `alerts.rules.list` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `backtest.run` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/strategy_tools.py'] · changed vs merge-base: ['zhimski']
  - `demo.account.create` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `demo.account.list` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.cancel` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.create` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.get` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.list` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.pause` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.resume` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.mission.tick` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/missions_alerts.py'] · changed vs merge-base: ['eurelia']
  - `demo.order.cancel` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `demo.order.status` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `demo.order.submit` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `demo.orders.list` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `demo.positions.list` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `market.candles` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/market_data.py'] · changed vs merge-base: ['eurelia']
  - `market.health` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/market_data.py'] · changed vs merge-base: ['eurelia']
  - `market.observations` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/market_data.py'] · changed vs merge-base: ['eurelia']
  - `market.quote` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/market_data.py'] · changed vs merge-base: ['eurelia']
  - `math.kelly` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/math_tools.py'] · changed vs merge-base: ['zhimski']
  - `math.montecarlo` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/math_tools.py'] · changed vs merge-base: ['zhimski']
  - `math.pips` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/math_tools.py'] · changed vs merge-base: ['zhimski']
  - `math.stats` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/math_tools.py'] · changed vs merge-base: ['zhimski']
  - `math.trade` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/math_tools.py'] · changed vs merge-base: ['zhimski']
  - `risk.emergency_stop` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `risk.limits.get` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `risk.limits.set` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/demo_trading.py'] · changed vs merge-base: ['eurelia']
  - `risk.sizing` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/math_tools.py'] · changed vs merge-base: ['zhimski']
  - `strategy.evaluate` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/strategy_tools.py'] · changed vs merge-base: ['zhimski']
  - `strategy.list` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/strategy_tools.py'] · changed vs merge-base: ['zhimski']
  - `strategy.register` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/strategy_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.atr` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.bollinger` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.ema` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.fibonacci` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.macd` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.ohlcv` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.rsi` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.sma` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']
  - `ta.structure` — branches ['eurelia', 'lin', 'morgaen', 'zhimski'], files ['src/moneypulator/tools/builtin/trading/ta_tools.py'] · changed vs merge-base: ['zhimski']

## Dependency conflicts (same package, different constraints)

- None — every shared package has identical constraints.

## Settings / env surface

- Shared, identical: **30** · unique to one branch (additive): **27** · divergent declarations (merge decision): **0**


## Verdict for the one-backend assembly (B1)

Conflict candidates (changed by BOTH lin and a peer since the merge base `0f9b89c31c5a`): **30** route surfaces, **0** tool surfaces. Every DIVERGENT entry above is an explicit merge decision the
assembly sequence in `docs/integration-branch-proposal.md` must
already name (it does — see its per-step conflict surfaces).
UNIQUE entries are additive and co-register without conflict.
Scope note: this matrix is STATIC co-residence analysis; it makes
no unified-candidate claim (none exists - B0). Full create_app()
boot on the resolved union is the candidate assembly's own step-1
gate; migrations and dependencies are rehearsed in disposable
environments (tests/test_migration_map.py::TestPerBranchStartingSchema,
docs/schemas/merged-dependency-plan.json).
