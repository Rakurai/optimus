# ADR-0010: Workflow yields typed terminals; run loop builds the experiment record

## Status

Accepted

## Context

The workflow graph today has a tail node (`memory_summarizer_executor`) that
does no orchestration — it serializes data. Record construction, memory
projection, and commit semantics are entangled across the workflow's terminal
executor and the run loop. `IterationOutput` wraps the outcome in a generic
container that the run loop unpacks immediately.

This causes three problems:

1. **The workflow graph models persistence, not decisions.** The graph should
   contain exactly the nodes that make routing decisions (planner → proposer →
   runner → router → evaluators). Memory projection and record construction
   are deterministic finalization — they don't branch, retry, or fail in ways
   the workflow can recover from.

2. **`IterationOutput` obscures the decision.** The workflow's true output is
   a three-way decision: success (metric improved), revise (metric didn't
   improve but model could reason about why), or abandon (model-output quality
   failure). `IterationOutput` wraps this in a uniform container that the run
   loop pattern-matches on immediately — the indirection adds nothing.

3. **State-bag coupling.** The run loop reaches into `WorkflowContext.shared_state`
   to recover the plan and other values needed for record construction. If the
   terminal message carried the plan, the run loop wouldn't need state-bag access.

## Decision

The workflow yields exactly one of three typed terminal messages. The run loop
owns record construction, memory projection, and commit.

### Terminal types

```python
type IterationTerminal = SuccessEvalOutput | FailureEvalOutput | AbandonSignal
```

Each terminal carries a `plan: ExperimentPlan` field so the run loop has the
hypothesis at terminal time without state-bag access.

### `IterationOutput` deletion

`IterationOutput` is deleted. The workflow's output contract is the
discriminated `IterationTerminal` union directly.

### No convergence node

The workflow has no convergence/merge node. Each terminal emits from the
executor that makes the final decision:

- `SuccessEvalOutput` — emitted by `success_evaluator_executor`
- `FailureEvalOutput` (revise) — emitted by `failure_evaluator_executor`
- `AbandonSignal` — emitted by `patch_proposer_executor` (schema/check burnout)
  or `failure_evaluator_executor` (repair burnout)

Planner burnout raises `RoleHalt` (ADR-0009) and never reaches the workflow
boundary.

### Run-loop dispatch

After `await workflow.run(...)` returns the terminal:

```python
terminal = await run_iteration(...)       # workflow yields IterationTerminal
record = build_record(terminal, ...)      # deterministic projection
prior_terminal = terminal                  # threaded into next iteration's IterationInput
commit_experiment(record, ...)            # git commit picks up memory files
```

`build_record` is a pure function that pattern-matches on the terminal type
and produces an `ExperimentRecord`. No workflow state, no state-bag access.
The next iteration's planner `RoleRunner` projects `prior_terminal` into the
plugin's memory directory before the LLM call (ADR-0008) — memory is
planner-internal state, not a framework lifecycle hook.

### Principle

**Workflow models decisions; run loop models persistence.** A node belongs in
the workflow graph if and only if it makes a routing decision (branching,
looping, or conditional emission). Deterministic finalization belongs in the
run loop.

## Consequences

- `memory_summarizer_executor` and its helpers are deleted from the workflow.
- The workflow graph shrinks from 8 executors to 7 (the memory node is gone).
- `IterationOutput` is deleted — one fewer wrapper type.
- `plan` rides on each terminal message; the run loop doesn't access shared state
  for record construction.
- Future "post-decision" processing (telemetry emission, notification) also goes
  in the run loop, not in a workflow node. The precedent is set.
- Testing is simpler: terminal dispatch is a pure function testable without
  workflow infrastructure.
