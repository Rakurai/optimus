# ADR-0007: Drop the Patch artifact; proposer edits the worktree directly

## Status

Accepted (supersedes the patch-emission pieces of `docs/revision.PRD.md` —
six agent roles, `has_comparable_output` router, `CLO-Outcome` trailer,
abandon markers, `post_process` hook, and the two-script plugin contract
all stand).

## Context

The post-revision `patch_proposer` emits a structured `PatchResult`
(`files_written: list[str]`, `change_description: str`) which is threaded
through `PatchOutput → ValidatorOutput → RouterOutput → EvalOutput →
SuccessEvalOutput | FailureEvalOutput` and ultimately into the commit
envelope. The `PatchResult` is *not* a diff — it is a side-channel
description of what the proposer claims it did. The actual edits already
landed on the iteration worktree via the `patch_writer` skill before the
proposer's pydantic value is constructed.

This double-bookkeeping has three concrete costs:

1. **The validator inspects the wrong artifact.** The mechanical
   pre-check (`_mechanical_precheck` in `workflow/executors.py`) already
   reads `git diff <baseline>..HEAD` of the worktree — `PatchResult` is
   ignored on that path. The adversarial validator agent receives
   `PatchResult.change_description` as prose, but anything load-bearing
   is in the diff. The structured `Patch` was meant to give the validator
   "a discrete object to reason about"; in practice it is redundant with
   the diff and worse than it (free-text summary vs. canonical change).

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

The proposer edits the iteration worktree directly. Validators and
downstream readers consume `git diff <baseline>..HEAD`, not a structured
patch.

### Proposer output

`PatchResult` is replaced by `ProposerResult`:

```python
class ProposerResult(BaseModel):
    rationale: str
    # Free-text. Consumed by memory_summarizer and the commit envelope.
    # Not consumed by the validator — the validator reads the diff.
```

`PatchOutput.patch_result: PatchResult | None` becomes
`PatchOutput.proposer_result: ProposerResult | None`. `validation_failure`
stays — the proposer can still signal "I gave up" without producing a
ProposerResult.

The `files_written` field is deleted. Surface compliance is determined
from the diff (already today's source of truth in `_mechanical_precheck`),
not from a self-reported list.

### Validator inputs

The validator receives the `ProposerResult` (for the rationale) plus
read access to the worktree and to `git diff`. It does not receive the
diff as a baked-in field on the message — the existing `IterationContext`
already exposes `worktree_path` and `baseline_ref`, and the validator
agent's skills already include `patch_validator` (which the mechanical
pre-check uses) and a diff-reading affordance to be added.

The mechanical pre-check is unchanged in shape; it already operates on
the diff. The adversarial validator's prompt loses the
`files_written` placeholder and gains an instruction to read the diff
via skill.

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

`success_evaluator` and `failure_evaluator` consume `ProposerResult.rationale`
where they previously read `PatchResult.change_description`. The diff
stays the source of truth for *what changed*; the rationale is the
source of truth for *why*. Memory writes and commit messages reflect
this split.

### Adapter implications

- The `validate(plugin_dir, manifest)` adapter method (manifest-shape
  static validation) is unchanged.
- The PRD's open question about `adapter.precheck_diff(diff, policy) ->
  list[Objection]` was deferred from this ADR. **Update (issue #14):**
  the hook has since landed as
  `PlatformAdapter.precheck_diff(diff_text, run) -> list[Objection]`,
  invoked from `_mechanical_precheck` after the optimus-owned surface +
  syntax checks pass and before the adversarial LLM validator runs.
  A non-empty return value blocks the iteration on the same path as a
  surface/syntax violation (no LLM call). `GenericPlatformAdapter`
  returns `[]` by default, so adapters that don't need mechanical
  diff-shape rules are unaffected. Adapters that *do* (freeze-list /
  structural-mutation enforcement) no longer need to fall back to
  prose rules in `prompt_fragment("validator")`.
- No new adapter methods land in this ADR. The runner-seam ADR-0006
  governs role-execution extension; this ADR is purely about the
  message shape between executors.

## What we explicitly do *not* do

These are constraints to keep this ADR aligned with the runner seam
(`docs/runner.PRD.md`, ADR-0006):

1. **Do not fatten `ProposerResult` beyond a rationale.** Adding fields
   the validator or memory_summarizer "might want" recreates the
   transcription tax `Patch` imposed and burdens subprocess runners.
   When a need arrives, that need names the field; until then,
   `rationale: str` is enough.
2. **Do not let the validator depend on `ProposerResult` for the diff.**
   The validator reads the diff via the worktree path. A subprocess
   runner that does not emit a parseable `ProposerResult` (because the
   CLI failed mid-stream) must still leave the worktree consumable by
   the validator.
3. **Do not introduce adapter methods that take `Patch`-shaped input.**
   `adapter.precheck_diff(diff, …)`-style hooks take a string/structured-
   diff, not an agent artifact. (Originally deferred; see "Adapter
   implications" above for the landed shape: `diff_text: str` +
   `RunContext`, returning `list[Objection]`. The constraint that the
   hook does **not** take an agent artifact still holds.)
4. **Repair worktree state stays on disk, not on workflow messages.**
   `run_role` (future) is stateless per call; coupling repair semantics
   to in-memory `PatchResult` would block that.

## Consequences

### Removed

- `models/agents.py: PatchResult` type and its `files_written` field.
- `PatchOutput.patch_result` (renamed `proposer_result`).
- `_build_patch_proposer_prompt`'s emission of "files_written" instructions
  and the matching language in `prompts/patch_proposer.md`.
- Validator-prompt placeholders that read `PatchResult.files_written` /
  `PatchResult.change_description`.

### Added

- `models/agents.py: ProposerResult` (rationale only).
- A diff-reading affordance for the validator agent (a skill or a context
  provider exposing `git diff <baseline>..HEAD` text). Implementation
  detail of the validator-side issue, not this ADR.

### Migrated

- Every reference to `PatchResult.change_description` in
  `success_evaluator_user.md`, `failure_evaluator_user.md`,
  `memory_summarizer_*_user.md`, and the corresponding executor prompt
  builders becomes a reference to `ProposerResult.rationale`.
- `ExperimentRecord.change_description` and `hypothesis` continue to be
  populated — sourced from the planner's hypothesis and the proposer's
  rationale rather than from `PatchResult`.

### Tests

- `tests/test_agents.py` and `tests/test_workflow_executors.py` swap
  `PatchResult(...)` constructions for `ProposerResult(...)`. The mocked
  LLM-client responses change shape; downstream assertions on
  `change_description` move to `rationale`.
- A new test asserts the validator reads the diff (not `ProposerResult`)
  to determine surface compliance — a regression guard for the wrong-
  artifact failure mode.
- Layer-boundary tests are unaffected.

### Plugin contract

No change. Plugins ship `runner.py` + `evaluator.py`; neither sees the
proposer's output type. Existing `examples/invoice-extractor/` is
unaffected.
