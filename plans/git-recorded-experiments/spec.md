# Specification: Git-recorded experiments

## Source and agreement

- Story: `docs/stories/git-recorded-experiments/story.md`, drafted in project planning and approved by the lead on 2026-12-16. Behavior and acceptance criteria are owned there.
- Roadmap entry: `plans/roadmap.html#f-record`. Settled decisions: commit shape, inherited tree, what counts as best, restart, failed-edit retention, current-code repair.
- Product intent: `docs/intent.md`, "Settled direction for the experiment record".
- Evidence: `plans/research/findings.md` (Git-truth findings) and `plans/research/trace-output.md`. The harness in `plans/research/` is a simulator, not an implementation.
- Slice plan: `plans/git-recorded-experiments/plan.html`, archived to `docs/stories/git-recorded-experiments/` at feature completion.

## Branch

- Feature branch: `feature/git-recorded-experiments/main`, base `main` at `00e62be`.
- Worktree: `.claude/worktrees/feature-git-recorded-experiments`, created by the workflow.
- Slice branches: `feature/git-recorded-experiments/slice-<issue-number>`.

## Scope

Repair the current loop so that Git records what was evaluated. The faults in scope, with the code the findings locate them in:

1. The experiment commit omits the evaluated tree (`run_loop._optimize_async` commits in the primary checkout after the worktree is removed).
2. Broad staging (`git add -A` in `commit_experiment` and `commit_abandoned`) sweeps in unrelated files and run output.
3. `primary_before` is `best or baseline`, which takes the baseline when the best score is exactly 0.0 (`run_loop.py` near lines 456-458). It becomes the measured parent's score. `search_experiments` prints `N/A` for a 0.0 `primary_after`.
4. The baseline measurement is not recorded in Git.
5. `clo apply` does not delete files, can install a lone comparable regression as best, installs committed run output, and fails on a fresh clone with no local experiment branch.
6. The Check stage diff omits untracked added files.
7. The caller's branch is not restored after an interrupt.
8. The abandoned marker lacks a releasable diagnostic of experiment, stage, reason and measured parent.

Line numbers are from the research and must be re-checked at design.

## Constraints

- The agent layer is unchanged. The Check stage stays inline in `patch_proposer_executor`; no peer validator.
- Resolve adapters through `registry.load_adapter`. Layering is enforced by `tests/test_layer_boundaries.py`.
- Tests make no LLM calls and mock at `clo.role_runner.get_openai_client`.
- The starting-tree rule is provisional and is not tuned here.
- Pending-patch recovery, retaining rejected edits or transcripts, legacy re-scoring or migration, hosted behavior and the adapter contract are out of scope.
- The commit mechanism, trailer format and where the baseline record lives are design decisions for slice design. Record them in `docs/architecture.md` and, where consequential, an ADR. Review ADRs 0002 and 0007 for continued applicability.
- Doc updates owed by this feature: Git and history portions of `docs/architecture.md`; `docs/GLOSSARY.md` terms it introduces (for example measured parent).

## Slice acceptance split

The 0.0 case spans two slices. Slice 1 owns `primary_before` and the display of 0.0. Slice 2 owns `clo apply` with a best score of 0.0.

## Prerequisite

Five `tests/test_isolation.py` failures appear when Git's `init.defaultBranch` is `master`. The lead decided to fix them first as a separate maintenance issue, which must begin by reproducing the diagnosis. Slice 1 is published after it lands. This feature does not own that fix.

## Deferred and unresolved

- Effect of a carried regression on search quality: empirical, needs a real model.
- Cost of lost work on restart: unmeasured.
