# Migration dependency map (integration candidate)

Generated read-only from actual refs on 64b719deb8cb21fa9f43e2eb22fe1a1072a7c8e5


## Union graph

```
7ea7be7dc5ee
    fdd0a4f2b791
        1c9198287f6e
            f9897e0e42ab
            ├─▶
                55a0b68f279a
            ├─▶
                be943b9f6cd8
                    a1f2c4d7e8b9
                        b2d3e4f5a6c7
            └─▶
                ffc887dbbea6
                    a7c94e2bd301
```

**Heads (3):** 55a0b68f279a, a7c94e2bd301, b2d3e4f5a6c7

## Duplicate revision IDs with differing content

None - shared-prefix revisions are byte-identical across branches.

## Divergent revisions by branch

- `HEAD`: a7c94e2bd301, ffc887dbbea6
- `origin/agent/zhimski-intelligence`: 55a0b68f279a
- `origin/agent/eurelia-market`: a1f2c4d7e8b9, b2d3e4f5a6c7, be943b9f6cd8

## DDL conflicts across divergent branches

None detected at the table/column level.

## Data-loss risks (downgrade paths)

- `1c9198287f6e` drops ['alert_rules', 'alter:alert_rules', 'alter:demo_mission_events', 'alter:demo_missions', 'demo_mission_events', 'demo_missions'] - downgrade drops data unconditionally
- `7ea7be7dc5ee` drops ['agents', 'alter:agents', 'alter:api_keys', 'alter:audit_events', 'alter:auth_identities', 'alter:conversations', 'alter:demo_accounts', 'alter:events', 'alter:journal_entries', 'alter:market_observations', 'alter:memories', 'alter:messages', 'alter:mission_tasks', 'alter:missions', 'alter:notifications', 'alter:orders', 'alter:performance_metrics', 'alter:positions', 'alter:sessions', 'alter:strategies', 'alter:tool_executions', 'alter:users', 'api_keys', 'audit_events', 'auth_identities', 'conversations', 'demo_accounts', 'events', 'journal_entries', 'market_observations', 'memories', 'messages', 'mission_tasks', 'missions', 'notifications', 'orders', 'performance_metrics', 'positions', 'sessions', 'strategies', 'tool_executions', 'users'] - downgrade drops data unconditionally
- `a7c94e2bd301` drops ['alter:stored_files'] - downgrade refuses when unsafe
- `f9897e0e42ab` drops ['alter:mission_jobs', 'mission_jobs'] - downgrade drops data unconditionally
- `fdd0a4f2b791` drops ['alter:orders', 'alter:risk_limits', 'risk_limits'] - downgrade drops data unconditionally
- `ffc887dbbea6` drops ['ai_turns', 'alter:ai_turns', 'alter:stored_files', 'stored_files'] - downgrade drops data unconditionally
- `55a0b68f279a` drops ['alter:forward_decisions', 'alter:forward_evaluations', 'forward_decisions', 'forward_evaluations'] - downgrade drops data unconditionally
- `b2d3e4f5a6c7` drops ['alter:risk_limits'] - downgrade drops data unconditionally
- `be943b9f6cd8` drops ['alter:orders', 'alter:paper_fills', 'paper_fills'] - downgrade drops data unconditionally

## Reconciliation

After the lead architect merges the peer branches, run:

    python scripts/migration_map.py --emit-reconciliation alembic/versions

which generates ONE head-merge revision whose down_revision is the
tuple of all current heads (Alembic multi-parent), yielding a single
intended head for the integration candidate. Nothing in this tool
rewrites or merges peer histories.
