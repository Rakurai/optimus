# Git records the tree that was evaluated: feature specification

Feature kind: research. The feature delivers findings, not product behavior. No `story.md` is kept; the project roadmap entry `k-git-truth` in `plans/roadmap.html` is the source, taken from `main` at `24ecf9d` on 2026-12-15 and approved by the lead in feature planning the same day.

## Branch and context

- Feature branch: `feature/git-truth/main`, from `main` at `24ecf9d`. Worktree: `.claude/worktrees/feature-git-truth`, created by the workflow.
- Planning directory: `plans/git-truth/`. Slice plan: `plans/git-truth/plan.html`. At feature completion the plan is archived to `docs/stories/git-truth/` and the planning directory removed.
- Findings and the harness live in `plans/git-truth/spike-results/`. Nothing is written under `src/` or `tests/`.

## Question

What commit shape lets a fresh checkout recover the evaluated tree, explain its metric movement, and tell which tree a later experiment inherited?

## Why it is next

The loop can score one tree and record another. An offline reproduction in the sibling `comfy-opt` checkout (`cfe3c8d`) ran the iteration with 7 sampler steps against a baseline of 20. The test passed, yet `git show clo/experiments/r1:surfaces/sampler.yaml` still showed 20 and the experiment commit had an empty tree diff, because the edited worktree was removed before the commit in the primary checkout. Every later design choice depends on a trustworthy record. The spike needs no model and no gateway.

## Scope

The spike uses real Git in temporary repositories, against Optimus `main` at `24ecf9d`, seeded with the 7-versus-20 reproduction. It traces these cases:

- an improvement
- a comparable regression
- an exhausted repair
- a restart
- a zero score
- an added file
- a deletion

For each case it records the measured parent, evaluated tree, experiment SHA, history diff, next parent, observer event, and the tree `clo apply` restores. It checks the actual paths touched, because ordinary diffs omit untracked files and broad staging can pick up unrelated output. It also reports where failed edits and bulky run output could live.

## Decisions the findings feed

The spike traces both options of each decision against the same cases, reports evidence and a recommendation, and does not choose. The lead settles them in project planning.

- `d-next-tree`: the next experiment inherits the evaluated tree, or the best tree.
- `d-restart`: an interrupted iteration is discarded, or resumes from its patch commit.
- `d-failed-edits`: rejected and exhausted edits are not retained, or are retained outside the experiment branch.
- `d-current-fix`: deferred. Whether to repair the current implementation is decided after the findings show the size of a repair. Until then the patch-loss defect stays on `main`.
- Patch commit versus single commit, the measured parent, the history diff base, and the target of `clo apply`.

## Acceptance criteria

- A written findings note with the evidence for every case above, so a reader can reproduce each trace.
- A harness that reproduces the traces, with the 7-versus-20 case drafted as a regression test. The test lands in `tests/` with the implementation, once the commit shape is chosen.
- For each decision above, both options traced and a recommendation stated, with limitations of the evidence named.
- A statement of whether a fresh checkout recovers the selected change and explains its metric movement under each candidate commit shape.

## Constraints

- Tests and harness make no LLM calls and need no authorization. Offline fixtures and temporary Git repositories establish every claim.
- Git commits remain the only durable experiment state. The sequential single-branch loop and halt versus abandon semantics are fixed boundaries.
- A change to what the engineer observes is raised as a decision, not folded into a finding.
