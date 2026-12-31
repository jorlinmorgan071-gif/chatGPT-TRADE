# Agent Interface Contract

Agents are named, addressable executors that handle tasks by **capability**.
The orchestration engine never references agents directly — it asks the
registry for healthy agents advertising a capability and routes round-robin.

## Concepts

| Concept | Definition |
|---|---|
| `AgentDefinition` | Serializable identity: `agent_id`, `name`, `description`, `capabilities`, `version`, `metadata`. |
| `AgentClient` | Execution seam: `execute(task_input: dict, ctx: ToolContext) -> dict`. Built-ins provide one; external agents must attach one before they can execute. |
| `AgentStatus` | `operational` (has client, fresh heartbeat) · `degraded` (heartbeat older than 300 s) · `unavailable` (no client / not executable). |
| Capability | Closed enum: `orchestration`, `math`, `memory`, `market_data`, `chart_analysis`, `strategy`, `backtesting`, `trading`, `notifications`. |

## Registration

```python
from moneypulator.agents.types import AgentCapability, AgentDefinition

definition = AgentDefinition(
    agent_id="zhimski-quant",            # ^[a-z][a-z0-9_-]*$, 3–44 chars
    name="Zhimski Quant",
    description="Technical analysis and strategy evaluation",
    capabilities=[AgentCapability.STRATEGY, AgentCapability.BACKTESTING],
    version="0.1.0",
)
```

- **In-process agent** (recommended for platform components):
  `registry.register(definition, client=my_client, builtin=False)`.
  The client is any object with
  `execute(task_input: dict, ctx: ToolContext) -> dict[str, Any]`.
- **Remote/descriptor agent**: `POST /api/v1/agents` (needs
  `agents:write`). The definition is visible in discovery with status
  `unavailable` and is **never routed tasks** until a client is attached
  in-process. This is deliberate honesty — a registered name is not a
  working agent.

Re-registering the same `agent_id` replaces the definition (version bump
recommended). `DELETE /api/v1/agents/{id}` deregisters;
`POST /api/v1/agents/{id}/heartbeat` refreshes liveness (stale > 300 s ⇒
`degraded`, excluded from discovery).

## Execution context (`ToolContext`)

| Field | Meaning |
|---|---|
| `user_id` | The authenticated user the task runs for. Never trust task input for identity. |
| `permissions` | That user's effective permissions — agents inherit them for tool calls. |
| `trace_id` | Correlation id for the whole mission (use on every event/log). |
| `mission_id` | Causation id (null for direct calls). |
| `db` | A session owned by the caller's transaction scope. |
| `bus` | Event bus — publish only via the ambient-bound helpers. |
| `settings` | Validated runtime settings. |

## Rules (enforced by the engine/registry)

1. `execute` must be idempotent-safe and must never write to another
   user's data — isolation derives from `ctx.user_id`.
2. Raise `AppError` subclasses for expected failures; the engine records
   them as failed task outcomes without failing the mission.
3. Do side effects through **tools**, not ad-hoc code, so validation,
   permission checks, timeouts, recording and events all apply.
4. Emit no events directly for tool work — the tool registry does it.
5. Deterministic agents must document `{"deterministic": true}` in
   definition metadata (the built-ins do).

## Built-in agents (reference implementations)

| Agent | Capabilities | Backing tool |
|---|---|---|
| `analyst` | `math` | `math.evaluate` |
| `archivist` | `memory` | `memory.recall` |

They are small on purpose: proof that the lifecycle, routing and recording
work end-to-end. Intelligent agents (Zhimski) register alongside them with
the same contract.

## HTTP surface

| Method & path | Permission | Notes |
|---|---|---|
| `GET /api/v1/agents` | `agents:read` | All agents with honest statuses. |
| `GET /api/v1/agents/{id}` | `agents:read` | |
| `POST /api/v1/agents` | `agents:write` | Descriptor registration (status `unavailable`). |
| `DELETE /api/v1/agents/{id}` | `agents:write` | |
| `POST /api/v1/agents/{id}/heartbeat` | authenticated | Liveness ping. |
