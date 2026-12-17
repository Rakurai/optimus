# ADR-0009: Planner schema burnout halts the chain

## Status

Superseded by ADR-0013. There is no planner Role; the exits table classifies each ending as a halt or an abandon (`docs/architecture.md`, Bounds and Exits).

## Context

When `experiment_planner` cannot produce parseable output within its schema-
retry budget, the current code emits an `AbandonSignal` that consumes a
`max_abandoned_iterations` slot and re-invokes the planner on the next
iteration with near-identical context. This burns LLM budget repeating a
failure mode the planner cannot escape from:

- The planner has **no upstream correction signal**. Unlike the proposer
  (which receives Check Feedback or repair direction) or the failure
  evaluator (which receives a different `RunnerOutput` each iteration),
  the planner's input is the experiment history — which doesn't change
  between retries within the same invocation context.

- Consuming an abandoned-iteration slot conflates **model-output quality
  failures** (proposer can't produce a valid patch, evaluator can't parse
  runner output) with **infrastructure-grade malformation** (the planner
  can't produce valid JSON at all). The former are recoverable on the
  next iteration (different plan, different context); the latter isn't.

- The operator sees `max_abandoned_iterations` exhaustion and diagnoses a
  "quality" problem when the root cause is a configuration or model error
  (wrong response format, model doesn't support structured output, etc.).

## Decision

Planner schema burnout raises a `RoleHalt` exception that the run loop
catches alongside `TransientCallError`. The chain exits with code 2,
`RunResult.halt` is populated with a typed `RoleHalt` payload, and no
abandoned-iteration slot is consumed.

### `RoleHalt` exception

```python
class RoleHalt(Exception):
    """A Role's schema burnout is configured as halt-the-chain."""
    def __init__(self, role: AgentRole, envelope: AbandonedEnvelope) -> None:
        self.role = role
        self.envelope = envelope
```

Lives in `core/`. Symmetric with `TransientCallError`'s halt behavior —
both represent "the chain cannot continue and retrying won't help."

### `RunResult.halt` union

```python
RunResult.halt: TransientHalt | RoleHalt | None
```

The CLI dispatches on the union for stderr formatting:
- `TransientHalt` → "Infrastructure error (network / auth / content-filter)"
- `RoleHalt` → "Role '{role}' could not produce valid structured output"

### `max_abandoned_iterations` semantic clarification

After this change, `max_abandoned_iterations` exclusively bounds proposer
and evaluator quality failures — iterations where the model produced
output that was structurally valid but quality-rejected (Check burnout)
or where the evaluator couldn't parse runner traces. These are recoverable:
the next iteration gets a different plan and different context.

Planner malformation is **not** recoverable by re-running with similar
context. It halts immediately.

### `RoleSpec` integration

The planner's `RoleSpec` sets `schema_burnout="halt"`. `drive_role`
dispatches on this field:

- `"halt"` → raises `RoleHalt(role, RoleMalformedPayload(reason=spec.malformed_reason))`
- `"abandon"` → returns `AbandonSignal(RoleMalformedPayload(...))`

The `schema_burnout` field is set per-Role, making burnout policy
declarative and visible in the spec definition.

## Consequences

- Operators see a clear exit on planner failure rather than budget waste.
- `max_abandoned_iterations` has cleaner semantics — bounds only
  recoverable quality failures.
- Future Roles can opt into `"halt"` if they have no upstream correction
  signal. The primitive is general; the planner is the first user.
- The run loop's `except` block grows by one clause (symmetric with
  `TransientCallError`). No other structural change to the run loop.
