# ADR-0010: Workflow yields typed terminals; run loop builds the experiment record

## Status

Accepted in substance: the iteration returns a typed terminal and the run loop builds the record, commits it and fires the observers from it, so deterministic finalization stays out of the conversation. The body's workflow, executors, planner and `RoleHalt` are retired (ADR-0013). The iteration is one conversation and the loop produces `SuccessEvalOutput` or `AbandonSignal`, or the conversation stops the run. `FailureEvalOutput` (outcome `revise`) stays in the terminal union as reader vocabulary for records already in history, and nothing in the loop produces it (`docs/architecture.md`, Core and The Iteration). The body's "most recent `success`" starting point is now the feasible measured parent (ADR-0012).

## Context

Workflow graphs should contain exactly the nodes that make routing
decisions. Deterministic finalization — record construction, memory
projection, commit — does not branch, retry, or fail in ways the
workflow can recover from, and belongs in the run loop.

Wrapping the workflow's three-way decision in a uniform container hides
the decision structure. The workflow's true output is a discriminated
choice — success (metric improved), revise (metric didn't improve but
the model could reason about why), or abandon (model-output quality
failure). A wrapper type forces the run loop to pattern-match on the
inner shape immediately; the indirection adds nothing.

A workflow that reaches into `WorkflowContext.shared_state` to recover
values needed for record construction (e.g. the experiment plan) is
also a smell — it couples persistence logic to workflow internals. If
the terminal message itself carries the values the run loop needs,
state-bag access disappears.

## Decision

The workflow yields exactly one of three typed terminal messages. The
run loop owns record construction, prior-terminal threading, and commit.

### Terminal types

```python
type IterationTerminal = SuccessEvalOutput | FailureEvalOutput | AbandonSignal
```

Each terminal carries a `plan: ExperimentPlan` field so the run loop
has the hypothesis at terminal time without state-bag access.

### No convergence node

The workflow has no convergence/merge node. Each terminal emits from
the executor that makes the final decision:

- `SuccessEvalOutput` — emitted by `success_evaluator_executor`
- `FailureEvalOutput` (revise) — emitted by `failure_evaluator_executor`
- `AbandonSignal` — emitted by `patch_proposer_executor` (schema/check
  burnout) or `failure_evaluator_executor` (repair burnout)

Planner burnout raises `RoleHalt` (ADR-0009) and never reaches the
workflow boundary.

### Run-loop dispatch

After `await workflow.run(...)` returns the terminal:

```python
terminal = await run_iteration(...)       # workflow yields IterationTerminal
record = build_record(terminal, ...)      # deterministic projection
prior_terminal = terminal                  # threaded into next iteration's IterationInput
commit_experiment(record, ...)            # git commit
```

`build_record` is a pure function that pattern-matches on the terminal
type and produces an `ExperimentRecord`. No workflow state, no
state-bag access. The next iteration's planner reads `prior_terminal`
inline in its dynamic prompt (ADR-0008) — there is no framework memory
lifecycle hook.

### Principle

**Workflow models decisions; run loop models persistence.** A node
belongs in the workflow graph if and only if it makes a routing
decision (branching, looping, or conditional emission). Deterministic
finalization belongs in the run loop.

## Consequences

- The workflow graph contains exactly seven executors — one per
  routing decision.
- `plan` rides on each terminal message; the run loop doesn't access
  shared state for record construction.
- Future "post-decision" processing (telemetry emission, notification)
  goes in the run loop, not in a workflow node. The precedent is set.
- Testing is simpler: terminal dispatch is a pure function testable
  without workflow infrastructure.
