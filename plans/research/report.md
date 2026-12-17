# Git records the tree that was evaluated: research report

_Status: retained research evidence. It approves nothing and describes `main` at `24ecf9d`, before the evaluated-tree commit shipped. ADR-0012 and `docs/architecture.md` govern the current behavior._

Spike issue: https://github.com/Rakurai/optimus/issues/1 (closed). Evidence base: Optimus `main` at `24ecf9d`, real Git in temporary repositories, no LLM calls. Findings commit: `e836bc1`. This report summarizes the outcome and the decisions it hands to the lead. The per-case evidence is in `findings.md`, the traces in `trace-output.md`, the harness in `spike_harness.py`, and the drafted regression test in `test_patch_loss_regression.py`, all in this directory.

## Answer

On `main` the experiment commit never holds the evaluated tree. The 7-versus-20 case reproduces from Optimus code alone:

- The iteration scores 7 sampler steps at 0.875, but the commit's surface tree still has 20 steps, so its tree diff is empty. Re-scoring the commit gives 0.55.
- `clo apply` restores the baseline, and the next iteration starts from the baseline.
- Comparable regression, zero score, added file and deletion fail the same way.
- Broad staging (`git add -A` in the primary checkout) also commits an unrelated untracked file, the baseline output and trace, and the iteration output, none of the iteration's edits.

The cause is ordering in `run_loop`: the detached worktree that held the edits is removed before `commit_experiment` runs in the primary checkout.

A fresh checkout recovers the selected change and explains its metric movement under both a patch commit plus metadata commit (S1) and a single commit of the evaluated tree (S2), in every traced case. Re-scoring the commit and its measured parent reproduced the recorded values, and `clo apply` restored the evaluated tree. It does neither under current behavior.

## Decisions for the lead

These are recommendations from the investigation. None is chosen. Both `d-next-tree` options change `primary_before`, so they change what the engineer observes.

| Decision | Recommendation | Why | Evidence limit |
| --- | --- | --- | --- |
| Commit shape | S2, single commit | Least change to `clo show`, `history_explorer`, observers and the parser. S1 makes `clo show` print an empty diff for every experiment, and a patch commit carrying `CLO-Run` parses as a success experiment with no metrics. | S1 and S2 are modeled by a simulator, not implemented in `src/`. |
| `d-next-tree` | Inherit the evaluated tree | Git ancestry equals the measured parent and `git show` is a correct history diff with no new trailer. Cost: a regression is carried forward (an orthogonal edit scored 0.40 from the regressed tree against 0.975 from the best). Inheriting the best needs linear history, a `CLO-Measured-Parent` trailer and a new diff base. With sibling parents the regression leaves `get_experiment_log` and its commit becomes unreachable. | Synthetic deterministic evaluator. Planner behavior after inheriting a regression is unmeasured. |
| `d-restart` | Discard first | Resume needs a pending ref, a patch commit carrying the measured parent, hypothesis and rationale, and a stale-ref rule, and the success evaluator still reruns. Resume does not depend on the commit shape, so choosing S2 does not close it. | Interruption was a Python exception, not SIGKILL. Cost of lost work is not measured. |
| `d-failed-edits` | Not retained until an engineer need is stated | S2 never commits a failed tree. Dropped S1 patch commits are gone after `gc --prune=now`. A retaining ref must sit outside `clo/experiments/*`: a nested name fails with a ref conflict and a sibling name hijacks `find_latest_experiment_branch`. | Inspection value to engineers cannot be shown by Git traces. A cleanup rule was not designed. |
| `d-current-fix` | Deferred, sized below | A 29-line capture-and-replay prototype fixes tree recording for improvement, regression, zero score, added file and deletion. | Estimate is judgment, not measured. |

## Other faults found under every commit shape

- `clo apply` does not delete files the best experiment deleted.
- `clo apply` restores everything committed in the tree, including `clo/output` when it was committed.
- One comparable regression with no better experiment becomes "best", because the baseline is not an experiment record.
- In a fresh clone `clo apply` fails with "No experiment branches found." until a local branch exists.
- The Check stage cannot see added files, because `git diff --name-only <baseline>` omits untracked paths. `git add -N <path>` before the diff fixes it under either shape.
- A best score of exactly 0.0 falls back to the baseline in `primary_before`, and `search_experiments` prints `N/A` for a 0.0 score.
- On `main`, an interrupt leaves the primary checkout on the experiment branch, and a restart never returns to the original branch.

## Bulky run output

Five iterations at 1 MB each, committed under `clo/output` by `git add -A`, make a fresh clone about 6.3 MB. Untracked, or on a side ref, a fresh clone is 128 KB. Recommendation: keep run output out of the experiment tree and stage only declared surface paths. The `CLO-Output-Dir` trailer already records the path. Clone sizes use local `file://` clones of loose objects, so packing and remote transport are unmeasured.

## Size of repairing the current code

The prototype is 29 non-blank, non-comment lines and is a sizing aid, not a proposal. A repair fit for `src/` also needs:

- the replay tied to a success terminal, because a revise terminal otherwise commits an edit that never produced comparable output and the next iteration inherits `steps=0`
- path-scoped staging in `commit_experiment` and `commit_abandoned`
- `clo apply` deletions, the Check-stage added-file fix, and the `clo show` diff base if the shape changes
- the `primary_before` fix for a 0.0 best score

Estimate: 60 to 100 changed lines in `src/` across `git_ops.py`, `run_loop.py`, `apply_cmd.py` and the diff helpers, 150 to 250 lines of tests, and prose changes to the architecture sections on candidate isolation, git-backed lineage and resumability. The drafted 7-versus-20 regression test moves into `tests/` with that work.

## Limits of the evidence

- The workflow's LLM Roles are replaced by scripted terminals. Planner behavior, Check retries, repair routing and nondeterminism are outside the evidence.
- The evaluator is a deterministic synthetic scorer over three surface files.
- Single plugin shape with no `.gitignore` in the plugin repository, as in `examples/invoice-extractor/`. An ignore file would hide some of the stray paths traced here.
- Check burnout, concurrent runs, hard kills and fresh checkouts from a real remote were not traced.

## Reproduce

- `uv run --python 3.12 python plans/research/spike_harness.py [section ...]` prints the traces. Sections: `cases lineage paths restart failed output clone best loc`.
- `uv run --python 3.12 pytest plans/research/test_patch_loss_regression.py` gives 2 passed and 1 xfailed, where the xfail is the defect on `main`. The file sits outside `testpaths`, so `make check` is unaffected (324 passed on the whole repo).
