# ADR-0005: Validation owned by patch proposer skill, not outer loop

## Status

Superseded by ADR-0013. The Check stage runs inline in the iteration, with no proposer skill or validator executor. The split between `clo scaffold-check` (static plugin scaffold) and the per-iteration Check stage is kept and now lives in `docs/architecture.md` (Adapters, The Iteration).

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

### Static validation → patch proposer's validate skill, then the proposer Role's Check stage

Surface compliance and syntax checking are exposed to the proposer agent via the `patch_validator` skill (`validate_syntax`, `validate_surface_compliance`, `diff_summary`). The agent iterates with this skill while writing, then the proposer Role's inline **Check stage** runs the same checks as a non-suppressible framework floor before yielding `ProposerOutput`. The skill is the agent's self-correction tool; the Check stage is the framework's contract with the proposer.

The outer loop does NOT call any free-standing `validate_candidate()`. It trusts the patch proposer executor's typed output:
- `ProposerOutput` (from `ProposerCheckPassed`) → proceed to runner.
- `AbandonSignal(envelope=ProposerCheckBurnoutPayload)` → abandoned commit; skip the runner.

### Plugin-scaffold static check → `clo scaffold-check`

`adapter.scaffold_check(plugin_dir, manifest)` checks the plugin's authored layout (entrypoint exists, evaluator exists, secrets resolvable). It is invoked by the `clo scaffold-check` CLI subcommand, not from inside the iteration workflow. This is distinct from the proposer's per-iteration Check stage: scaffold_check inspects the plugin's authored layout; `proposer_check` inspects a candidate diff.

### What lives in `core/proposer_precheck.py`

The framework-floor mechanical pre-check is exposed as two pure functions — both consumed by the `patch_validator` skill (so the agent self-checks while writing) and by the proposer Role's Check stage (so the framework re-checks the final diff before the runner runs):

- `check_surface_compliance(changed_files, surface, surface_constraints)`
- `check_syntax(target)`

`is_path_in_surface()` stays alongside, used by the `patch_writer` skill to reject writes before they happen.

## Consequences

- **No standalone `validate_candidate()`** — orchestration responsibility has moved into the proposer Role's Check stage; pure surface/syntax helpers live in `core/proposer_precheck.py`.
- **Outer loop is validation-free.** The run loop reads typed messages from the workflow and writes commits or abandoned envelopes; the Check stage owns "is this candidate valid?" and dispatches retry vs burnout itself.
- **Self-correction first, framework floor second.** The skill lets the proposer fix its own mistakes mid-write; the Check stage guarantees nothing reaches the runner that violates surface or syntax.
- **Adapter rules layer on top.** `adapter.proposer_precheck` adds platform-specific mechanical objections; `adapter.proposer_check` runs the umbrella critic. Neither can suppress the framework floor.
- **Error categorization preserved.** Check-stage burnout = abandoned (not a commit). Runner / evaluator failure = `CLO-Outcome: revise` commit.
