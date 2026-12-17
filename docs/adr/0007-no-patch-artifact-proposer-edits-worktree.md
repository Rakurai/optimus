# ADR-0007: Drop the Patch artifact; proposer edits the worktree directly

## Status

Accepted (supersedes the patch-emission pieces of `docs/revision.PRD.md` —
six agent roles, `has_comparable_output` router, `CLO-Outcome` trailer,
abandon markers, `post_process` hook, and the two-script plugin contract
all stand).

Amended by ADR-0012: the Check-stage diff also covers untracked added files.

The decision holds: the conversation edits the worktree and the Check stage reads the diff, not a structured patch. The mechanism the body describes is retired: the `proposer_precheck` and `proposer_check` adapter hooks, the critic agent and its skills, `ProposerOutput`, `ProposerResult` and its `rationale`, the repair-context provider, and the workflow. The Check stage now runs inline in the iteration and the adapter's part is `check` (`docs/architecture.md`, Adapters and The Iteration; ADR-0013). The hypothesis and lesson of an experiment come from the conversation's structured replies, and a repair is a follow-up turn in the same conversation against the same worktree. Read the sections below as the historical reasoning for dropping the patch artifact.

## Context

A pre-Role-primitive design had the `patch_proposer` emit a structured
`PatchResult` (`files_written: list[str]`, `change_description: str`)
threaded through `PatchOutput → ValidatorOutput → RouterOutput →
EvalOutput → SuccessEvalOutput | FailureEvalOutput` and into the commit
envelope. The `PatchResult` was *not* a diff — it was a side-channel
description of what the proposer claimed it did, while the actual edits
landed on the iteration worktree via the `patch_writer` skill before the
proposer's pydantic value was constructed.

This double-bookkeeping has three concrete costs:

1. **The Check stage inspects the wrong artifact.** The mechanical
   pre-check (`core/proposer_precheck.py`) reads `git diff <baseline>..HEAD`
   of the worktree — `PatchResult` is ignored on that path. The adversarial
   critic LLM receives `PatchResult.change_description` as prose, but
   anything load-bearing is in the diff. The structured `Patch` was
   meant to give the critic "a discrete object to reason about"; in
   practice it is redundant with the diff and worse than it (free-text
   summary vs. canonical change).

2. **It forecloses richer proposer behavior.** A proposer that wants to
   read a file, edit it, read another file, then revisit the first file
   (the natural mode for multi-file refactors and for adapters whose
   surface is large) cannot describe that arc as a single `PatchResult`
   without transcription error. The current `PatchResult.files_written`
   is a flat enumeration — coordinated cross-file edits collapse into it
   without their structure.

3. **It points the wrong way for the runner seam (PRD: `runner.PRD.md`,
   ADR-0006).** A future `ClaudeCLIRoleRunner` invokes `claude -p` with
   the worktree mounted; Claude Code edits files directly and returns
   prose. Forcing it to also emit a structured `PatchResult` reparseable
   into pydantic is a transcription tax the in-process runner doesn't
   pay. The runner seam wants the proposer's output to be uniform and
   thin: a rationale string and "I'm done." Anything richer couples the
   workflow graph to runner internals.

A repair attempt today re-invokes the proposer with a `RepairContextProvider`
carrying the original plan + the failure_evaluator's repair direction. The
worktree state from the prior attempt is preserved by the workflow
(no reset between attempts), so the repair already operates on top of
prior edits — the `PatchResult` from the prior attempt is dead state by
the time the repair runs.

## Decision

The proposer edits the iteration worktree directly. The Check stage and
all downstream readers consume `git diff <baseline>..HEAD`, not a
structured patch.

### Proposer output

The proposer emits `ProposerResult`:

```python
class ProposerResult(BaseModel):
    rationale: str
    # Free-text. Consumed by the success/failure evaluators and the commit
    # envelope. Not consumed by the Check stage — mechanical and critic
    # checks both read the diff directly.
```

`ProposerOutput.proposer_result: ProposerResult | None` carries the
rationale to the runner and onward. There is no `files_written` field —
surface compliance is determined from the diff (the source of truth in
`core/proposer_precheck.py`), not from a self-reported list.

### Check-stage inputs

The Check stage operates on the diff, never on the proposer's structured
output. The framework-floor mechanical pre-check reads
`git diff <baseline>..HEAD` from the worktree path on
`IterationContext`; the adapter's `proposer_check` hook is handed the
diff text directly. The adversarial critic agent (`agents/proposer_critic.py`,
invoked from inside `adapter.proposer_check` by adapters that want one)
uses the `diff_reader` skill to inspect the change. Adapters that don't
want a critic LLM return `None` from `proposer_check`.

### Repair path

Repair re-enters the proposer against the same worktree. No reset.
This matches today's behavior (the workflow does not currently reset
worktrees between repair attempts). The `RepairContextProvider` continues
to inject the original plan + repair direction + prior repair-attempt
history.

A future `reset_worktree: bool` hint on the failure analysis (open
question 3 in the PRD) is **not** part of this ADR. Default behavior
stays "preserve prior edits."

### Commit envelope

`success_evaluator` and `failure_evaluator` consume
`ProposerResult.rationale` for the experiment commit envelope. The diff
is the source of truth for *what changed*; the rationale is the source
of truth for *why*. Memory writes and commit messages reflect this
split.

### Adapter implications

- `PlatformAdapter.scaffold_check(plugin_dir, manifest)` covers the
  static plugin-scaffold check (file existence, basic shape) and is
  invoked by the `clo scaffold-check` CLI subcommand.
- Adapter mechanical objections on the candidate diff are exposed via
  `PlatformAdapter.proposer_precheck(diff_text, ctx) -> list[ProposerCheckObjection]`,
  invoked from inside the proposer Role's Check stage after the
  framework-floor surface + syntax checks pass. A non-empty return value
  contributes objections to the next-attempt Feedback under the same
  `proposer_check_retry_cap` budget the critic LLM shares.
  `BasePlatformAdapter` returns `[]` by default, so adapters that
  don't need mechanical diff-shape rules are unaffected. Adapters that
  *do* (freeze-list / structural-mutation enforcement) state those rules
  here rather than as prose in a critic prompt.
- The umbrella `PlatformAdapter.proposer_check(diff_text, ctx, plan,
  prior_failed_attempts) -> str | None` hook is the seam adapters use to
  spawn their own critic LLM (typically via `agents/proposer_critic.py`)
  and combine its prose with any other adapter-owned concerns into a
  single Feedback string.

## What we explicitly do *not* do

These are constraints to keep this ADR aligned with the runner seam
(`docs/runner.PRD.md`, ADR-0006):

1. **Do not fatten `ProposerResult` beyond a rationale.** Adding fields
   the Check stage or downstream evaluators "might want" recreates the
   transcription tax `Patch` imposed and burdens subprocess runners.
   When a need arrives, that need names the field; until then,
   `rationale: str` is enough.
2. **Do not let the Check stage depend on `ProposerResult` for the diff.**
   Mechanical and critic checks read the diff via the worktree path. A
   subprocess runner that does not emit a parseable `ProposerResult`
   (because the CLI failed mid-stream) must still leave the worktree
   consumable by the Check stage.
3. **Do not introduce adapter methods that take `Patch`-shaped input.**
   `adapter.proposer_precheck(diff_text, ctx)` and
   `adapter.proposer_check(diff_text, ctx, plan, prior_failed_attempts)`
   take a string + `IterationContext`, not an agent artifact.
4. **Repair worktree state stays on disk, not on workflow messages.**
   The `RepairRequest` edge carries the typed `FailureAnalysis` and the
   prior-attempts list — but the worktree itself is preserved between
   repair attempts on disk; the edge does not transport the candidate.

## Consequences

### Shape

- The proposer's structured output is `ProposerResult(rationale: str)` —
  rationale only. There is no `files_written`, no `change_description`,
  no other side-channel description of the change.
- `ProposerOutput.proposer_result` carries it from the proposer Role to
  the runner and onward; `success_evaluator` and `failure_evaluator`
  consume `ProposerResult.rationale` for the experiment commit envelope.
- `ExperimentRecord.change_description` and `hypothesis` are sourced
  from the planner's hypothesis and the proposer's rationale.
- The critic LLM (`agents/proposer_critic.py`, invoked by adapters from
  inside `adapter.proposer_check`) reads the diff via the `diff_reader`
  skill. The mechanical pre-check reads it via `git diff` directly.

### Tests

- `tests/test_agents.py` and `tests/test_workflow_executors.py`
  construct `ProposerResult(...)` directly; mocked LLM responses match
  that shape.
- A regression test asserts the Check stage reads the diff (not
  `ProposerResult`) to determine surface compliance.
- Layer-boundary tests cover the import direction; the proposer's
  `core/role_loop.py` deps stay inside `core/` (the proposer's two Check
  stages register inline at the executor's `run_role_loop` call site —
  there is no separate proposer-loop module).

### Plugin contract

No change. Plugins ship `runner.py` + `evaluator.py`; neither sees the
proposer's output type. `examples/invoice-extractor/` is unaffected.
