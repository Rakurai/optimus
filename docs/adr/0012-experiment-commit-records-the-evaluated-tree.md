# ADR-0012: The experiment commit records the evaluated tree

## Status

Accepted. Amends ADR-0007 on the Check-stage diff input. ADR-0002 still holds: `git_ops` owns Git plumbing and `experiment_history` owns pure derivation. The decision holds; the snapshot is taken in the iteration after the Check stage passes, before each `adapter.run`, and carried on `SuccessEvalOutput`, not by the retired `evaluation_executor` (ADR-0013).

## Context

The run loop committed in the primary checkout after the iteration worktree was removed, with `git add -A`. The commit therefore never held the evaluated tree, swept in run output and unrelated files, and `primary_before` took the baseline when the best score was exactly 0.0. The Check stage's diff omitted untracked added files. Evidence: `plans/research/findings.md`.

## Decision

**Commit by plumbing.** An experiment commit is created from an explicit tree with `git commit-tree` and the run branch ref is advanced with a compare-and-swap `update-ref`. The run loop no longer checks the experiment branch out in the primary checkout, so moving the ref cannot leave a stale index or working tree, and the caller's branch is never left.

**Snapshot, then verify.** `snapshot_surface(worktree, surface, parent)` builds a tree in a temporary index: seed it from the measured parent's tree, remove the declared surface paths, add them back from the worktree (additions and deletions follow), `write-tree`. Only `manifest.surface` paths are touched, so run output, traces and unrelated files cannot enter the tree. Untracked ignored files in a surface directory are never recorded; tracked files are always recorded. `evaluation_executor` takes the snapshot immediately after `adapter.evaluate` and carries it as `surface_tree` on `EvalOutput` and `SuccessEvalOutput`. Before committing, the run loop snapshots the still-present worktree again. A mismatch aborts the run as an infrastructure failure (`RunStatus.aborted`, nothing committed for that experiment); the last committed experiment remains the recovery point.

**Markers carry the starting tree.** Revise and abandoned commits are empty commits whose tree is their parent's. The tip of a run branch therefore always holds the starting tree for the next iteration, and `git show` of any experiment is its history diff. The starting tree needs no measured-parent trailer. An abandoned marker does carry one, `CLO-Measured-Parent`, because its purpose is to be read alone (see below).

**Measured parent.** The most recent `success` experiment, or the baseline when none exists. Its score is `primary_after` of that experiment, else the baseline's primary score. Absence is `None`; `0.0` is a score and is never replaced by a fallback. `derive_measured_parent_score(history, baseline)` is a pure function in `experiment_history`. The starting-tree rule stays provisional.

**Baseline record.** The first commit on a run branch, created after the baseline measurement (the branch does not exist before it). Subject `clo: baseline <run-id>`; trailers `CLO-Run`, `CLO-Baseline: measured`, `CLO-Primary-Metric`, `CLO-Primary-After` (the baseline's primary score), `CLO-Schema`; the full vector in the `clo-metrics` block's `metrics_after`. Its tree is the start commit's tree plus the policy snapshot, as the former start-run commit. `derive_experiment_log` skips commits carrying `CLO-Baseline`, so the baseline is not an experiment, is not counted and cannot become best. `derive_baseline` returns a `BaselineRecord`. A restart reads this record and does not measure again. A run branch without one predates this decision: the run loop aborts (`RunStatus.aborted`) without adding commits and tells the engineer to start a new run id; reading its history is unaffected. `clo apply` on such a branch refuses (see `docs/architecture.md`, CLI).

**Check stage sees additions.** `get_diff_stat` and `get_diff_text` include untracked, non-ignored files, computed in a temporary index so the worktree's own index is unchanged. They exclude framework artifacts under `clo/traces/` and `clo/output/`, which exist in a repair attempt after the runner has run.

**Abandoned marker (amendment).** An abandoned marker has no body. It records the measured parent's commit (`CLO-Measured-Parent`) and score (`CLO-Primary-Before`, `CLO-Primary-Metric`), the reason (`CLO-Abandoned`) and, when a retry cap ran out, the attempt count (`CLO-Attempts`). The stage is derived from the reason, not stored. No rejected edit, objection text or model output is written.

## Amendment: named-branch runs

The tree captured before the render is committed directly, on the tip of a named branch the operator chose. The second snapshot comparison after the evaluation guarded against a runner, evaluator or lesson that changed the surface; the tree committed is already the one snapshotted before the render, so the comparison is redundant and the integrity halt is removed. The baseline commit, the run branch and the measured-parent trailers are removed with it: a try is a child of the tip, an abandoned marker is an empty commit on the tip, and `CLO-Schema: 2` marks the layout.

## Consequences

- `commit_experiment` and `commit_abandoned` take the target branch and tree and no longer stage anything. Callers and tests that relied on `git add -A` move to explicit trees.
- ADR-0007's "Check stage reads `git diff <baseline>..HEAD`" now means that diff plus untracked added files.
- The observer's `commit_ref` is the evaluated tree's commit.
- A real interrupt can no longer strand the primary checkout on an experiment branch. The interrupt slice adds the cleanup that remained: the attempt's output is discarded, a restart discards the leavings of its own run id, and `clo optimize` reports the interrupt (exit 130).
- Rejected, not chosen: replaying the snapshot into the primary checkout and committing there (overwrites uncommitted surface edits and verifies nothing independent); a patch commit plus a metadata commit (empty `git show`, two commits per experiment); inheriting the best tree rather than the evaluated one (needs a measured-parent trailer and a diff-base change). Evidence in `plans/research/findings.md`.
