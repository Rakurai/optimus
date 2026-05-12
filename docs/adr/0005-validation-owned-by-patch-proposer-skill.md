# ADR-0005: Validation owned by patch proposer skill, not outer loop

## Status

Accepted

## Context

The current `run_loop.py` calls `validate_candidate()` after the patch proposer mock writes files:

```python
# run_loop.py:170
errors = validate_candidate(worktree, manifest, policy, adapter, baseline_ref)
if errors:
    continue  # discard iteration
```

And `validate_candidate()` in `validator.py:106` is a god function combining:
1. Surface compliance checking
2. Syntax validation
3. Adapter validation (runtime-specific structural checks)

The PRD (§11) is explicit about the intended design:

> Validation is enforced by the **patch proposer agent's `patch-validator` skill**. The agent iterates with its validate skill until changes are clean.

And the PRD §8 (Candidate Isolation):

> 3. Patch proposer agent validates internally (using its validate skill — iterates until clean or gives up)
> 4. Core runs adapter.run_and_evaluate() in worktree

The outer loop should NOT validate — it runs evaluation. The patch proposer is responsible for producing a valid candidate using its skills.

## Decision

### Static validation → patch proposer's validate skill

Surface compliance and syntax checking move entirely into the `patch-validator` skill. The patch proposer agent iterates with this skill until clean, or gives up (signals validation failure in its output).

The outer loop does NOT call `validate_candidate()`. It trusts the patch proposer executor's output:
- `PatchOutput.patch_result` is set → proceed to evaluation.
- `PatchOutput.validation_failure` is set → skip this iteration (no commit).

### Adapter validation → evaluator executor

`adapter.validate()` checks runtime-specific structural correctness (evaluator exists, entrypoint exists). This is a distinct concern from "did the agent write valid files." It belongs in the evaluator executor, as a pre-check before calling `run_and_evaluate()`:

```python
@executor(id="evaluator")
async def evaluator_executor(msg: PatchOutput, ctx: ...):
    adapter_errors = adapter.validate(worktree, manifest)
    if adapter_errors:
        # Treat as execution failure (committed with passed=false)
        ...
    result = adapter.run_and_evaluate(worktree, manifest, config)
    ...
```

### What happens to `validator.py`

The file stays but becomes a utility module consumed by skills:
- `check_surface_compliance()` — called by `patch-validator` skill's `validate_surface_compliance` script.
- `check_syntax()` — called by `patch-validator` skill's `validate_syntax` script.
- `resolve_effective_surface()` — called when building the skill context.
- `validate_candidate()` — deleted. It was orchestration disguised as validation.

### `is_path_in_surface()` stays

This utility function validates a single path against the surface declaration. It's used by the `patch-writer` skill to reject writes before they happen.

## Consequences

- **Delete**: `validate_candidate()` from `validator.py`. It mixed orchestration (call adapter, collect results, compose errors) with validation logic.
- **Delete**: `validate_candidate()` call from `run_loop.py` (and `executors.py:71`). The outer loop doesn't validate.
- **Deepen**: `patch-validator` skill becomes the single interface for "is this candidate valid?" — the agent calls it, iterates, and reports. Self-correction rather than outer-loop rejection.
- **Separate concerns**: Static validation (agent's job) vs. runtime validation (adapter's job) are distinct steps in the pipeline, owned by different executors.
- **Error categorization preserved**: Validation failures = no commit (agent couldn't self-correct). Adapter failures = committed with `CLO-Passed: false` (execution failure per PRD §12).
