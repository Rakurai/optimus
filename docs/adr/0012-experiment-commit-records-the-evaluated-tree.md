# ADR-0012: A try's commit records the evaluated tree

## Status

Accepted. The decision survives the move to optimization branches (PRD G1, F1). The mechanism lives in `core/git_ops.py` and `docs/architecture.md`; this record holds the reasons.

## Context

An earlier run loop committed in the primary checkout after the try's worktree was removed, using `git add -A`. The commit never held the tree that was evaluated, swept in run output and unrelated files, and a baseline score of exactly 0.0 was treated as missing. The Check stage's diff also omitted untracked added files. The evidence for these defects is in `plans/research/findings.md` at commit `e836bc1`.

## Decision

**Commit by plumbing.** A try's commit is created from an explicit tree with `git commit-tree`, and the branch ref advances by compare-and-swap `update-ref`. Nothing is staged, so the primary checkout, index and working tree cannot be left stale and the caller's branch is never switched.

**Snapshot only the declared paths.** The tree is built in a temporary index: seed it from the parent's tree, remove the declared surface paths and the supplied files, add them back from the worktree (additions and deletions follow), then `write-tree`. Run output, traces, ignored files and unrelated files cannot enter the record. The snapshot is taken after the Check stage passes and before each execution, so what is recorded is what was executed. A change made during the execution, evaluation or lesson turn is never recorded, and a comparison after the evaluation would be redundant.

**Markers carry the parent's tree.** An abandoned marker is an empty commit with its parent's tree. The tip therefore always holds the starting tree for the next try, and `git show` of any try is its diff.

**The Check stage sees additions.** The Check diff includes untracked non-ignored files, computed in a temporary index so the worktree's own index is unchanged, and excludes framework output under `clo/traces/` and `clo/output/`.

**A score of zero is a score.** Absence is `None` and is never replaced by a fallback.

## Consequences

- A try is recorded whole or not at all, and a real interrupt cannot strand the checkout on another branch.
- Callers and tests give explicit trees. Nothing relies on `git add -A`.

## Rejected

- Replaying the snapshot into the primary checkout and committing there. It overwrites uncommitted surface edits and verifies nothing independent.
- A patch commit plus a metadata commit. `git show` is empty for the metadata commit and each try takes two commits.
- Inheriting the best tree instead of the evaluated one. It needs a parent-score trailer and a different diff base, and it ranks tries, which the PRD does not do.
