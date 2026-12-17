# ADR-0001: Workflow graph as the canonical orchestrator

## Status

Superseded by ADR-0013. An iteration is one conversation that the run loop drives; there is no workflow graph. The current structure is in `docs/architecture.md` (The Iteration, Optimization Loop).

## Context

The codebase currently has two representations of the optimization iteration:

1. **Imperative run_loop** (`src/clo/core/run_loop.py:optimize()`) — a 200-line function that interleaves orchestration logic with git operations and direct calls to `mock_*` agent functions.
2. **Declarative workflow graph** (`src/clo/workflow/`) — an Agent Framework graph with `@executor` nodes and typed messages between them.

The PRD (§5) specifies the intended architecture:

```
Outer Loop (Python driver)
  ├── derives run state from git history
  ├── invokes single-iteration workflow
  └── repeats until stop condition met

Single-Iteration Workflow (Agent Framework graph)
  ├── experiment_planner executor
  ├── patch_proposer executor (Role + inline Check stage)
  ├── runner executor
  ├── result_router executor
  ├── evaluation executor
  ├── success_evaluator executor
  └── failure_evaluator executor
```

The current `optimize()` function was explicitly marked as a placeholder: "Placeholder — will be rewritten in Phase 5 as a workflow graph."

## Decision

The Agent Framework workflow graph is the canonical single-iteration orchestrator. The imperative `optimize()` function becomes a thin outer loop that:

1. Derives run state from git history (best metrics, stall count, iteration count).
2. Checks stop conditions.
3. Creates worktree for the iteration.
4. Invokes `run_iteration(IterationInput)` — the workflow graph.
5. Commits the experiment result from the workflow output.
6. Writes memory and cleans up worktree.
7. Loops back to step 1.

The outer loop owns git state management and stop-condition logic. The workflow graph owns the single-iteration agent pipeline. These are distinct concerns and should not be mixed.

## Consequences

- **Delete**: `mock_*` imports in `run_loop.py`. The outer loop calls `await run_iteration(input)`, not individual agent mocks.
- **Deepen**: Executors become the test surface for agent logic (tested via `._original_func` with mock context).
- **Simplify**: `run_loop.py` shrinks to ~80 lines: state derivation, stop checks, worktree lifecycle, commit, loop.
- **Async**: The outer loop becomes `async def optimize()` to call the async workflow runner.
- **Messages stay**: `IterationInput` is the contract from outer loop to workflow; the workflow yields one of three typed terminals (`SuccessEvalOutput | FailureEvalOutput | AbandonSignal` — see ADR-0010). Intermediate messages (`PlanResult`, `ProposerOutput`, `RouterOutput`, `EvalOutput`, `RepairRequest`) are internal to the workflow.
- **Edges carry data, state slots are for genuinely-shared values**. Per-iteration constant state (manifest, policy, worktree path, baseline ref, history, lessons, cost tracker) lives on `IterationContext` in the workflow's state bag; per-stage values (the failure analysis on a repair attempt, the prior-attempts list) ride on typed message edges so a downstream executor's input type tells the caller exactly what it sees.
