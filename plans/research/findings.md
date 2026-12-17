# Findings: make Git tell the truth (issue #1)

_Status: retained research evidence. It approves nothing and describes `main` at `24ecf9d`, before the evaluated-tree commit shipped. ADR-0012 and `docs/architecture.md` govern the current behavior._

Evidence base: Optimus `main` at `24ecf9d` (worktree `feature/git-truth/main`), real Git in temporary repositories, the real `clo.core.run_loop.optimize`, `clo apply` and `clo show` through Typer's `CliRunner`, and the real `CLISubprocessAdapter`. No LLM call, no gateway, no `pytest -m smoke`. Nothing under `src/`, `tests/` or `docs/` changed. The sibling `comfy-opt` checkout (`cfe3c8d`) was not needed: the defect reproduces from Optimus code alone.

Files in this directory:

- `spike_harness.py`: the harness. `uv run --python 3.12 python plans/research/spike_harness.py [section ...]` prints the traces. Sections: `cases lineage paths restart failed output clone best loc`.
- `trace-output.md`: the full generated trace (every case under every driver, every field the issue asks for). Shas differ per run; descriptions such as `[steps=7 extra=Y lora=-]` and verdicts do not.
- `test_patch_loss_regression.py`: the 7-versus-20 case drafted as a regression test. `uv run --python 3.12 pytest plans/research/test_patch_loss_regression.py` gives 2 passed, 1 xfailed (the xfail is the defect on `main`). It sits outside `testpaths`, so `make check` is unaffected (run on the whole repo: 324 passed).

## Answer in one paragraph

On `main` the experiment commit never contains the evaluated tree. A fresh checkout cannot recover the change and cannot explain the metric movement: re-scoring the commit gives the baseline score, not the recorded one. Both candidate shapes (patch commit plus metadata commit, "S1"; single commit of the evaluated tree, "S2") fix this: in every traced case the commit's surface tree equals the evaluated tree byte for byte, re-scoring it reproduces the recorded `primary_after`, and `clo apply` restores it. Neither shape alone fixes four neighbouring faults that the traces exposed: broad staging (`git add -A`) in the primary checkout, `clo apply` not deleting files, the Check stage not seeing added files, and `primary_before` meaning "best or baseline" rather than "the measured parent".

Vocabulary used below: the **measured parent** is the commit whose tree the iteration's worktree started from, so its score is the honest "before". The **evaluated tree** is the surface tree the adapter scored. The **history diff** is what `clo show` prints (`git show --patch <experiment>`).

## 1. The defect, mechanism and evidence

`run_loop._optimize_async` creates a detached worktree (`git worktree add --detach`), runs the iteration there, leaves the `with worktree_context(...)` block (which removes the worktree), and only then calls `commit_experiment(cwd=repo_path)`. That function runs `git add -A` and `git commit --allow-empty` in the primary checkout, which never held the edits. Verified (`trace-output.md`, "Case: improvement", S0):

| field | value on `main` |
| --- | --- |
| evaluated tree | `steps=7 extra=Y lora=-`, score 0.875 |
| experiment commit surface tree | `steps=20 extra=Y lora=-` (the baseline) |
| `git diff <parent> <experiment> -- surfaces` | empty |
| re-scoring the experiment commit | 0.55, recorded 0.875 |
| observer `commit_ref` tree equals evaluated tree | no |
| `clo apply` restores | `steps=20` (the baseline) |
| next iteration starts from | the baseline tree (every iteration does) |

The same holds for every case. The defect is not specific to improvements: comparable regression, zero score, added file and deletion all lose their edits, and the abandoned and revise commits are empty markers by design.

What the commit does contain (added-file case with an unrelated untracked `NOTES.txt` in the primary checkout): `NOTES.txt`, `clo/output/run-spike/baseline/result.bin`, `clo/output/run-spike/exp-001/result.bin`, `clo/traces/trace.json`. That is broad staging picking up the user's scratch file, the baseline run's output, the baseline trace and the iteration's output, and none of the iteration's edits.

## 2. Case traces

Full per-case fields are in `trace-output.md`. Compact result per driver ("tree ok" = the experiment commit's surface tree equals the evaluated tree and re-scoring reproduces `primary_after`; "apply ok" = `clo apply` in a fresh clone restores the evaluated tree of the best experiment):

| case | S0 current | P1 (current loop plus 29-line replay prototype) | S1 patch+meta | S2 single |
| --- | --- | --- | --- | --- |
| improvement (20 to 7 steps) | tree NO, apply NO | tree ok, apply ok | tree ok, apply ok, `clo show` EMPTY | tree ok, apply ok |
| comparable regression (0.30 vs 0.55 baseline) | tree NO, apply NO | ok | ok, `clo show` EMPTY | ok |
| exhausted repair (3 failing attempts) | abandoned marker, edits lost | marker only, edits dropped (same as S0) | marker; 3 patch commits exist until gc | marker; nothing was ever committed |
| revise | marker, edits lost | commits the failed edit and the next iteration inherits `steps=0` (fault, see d-current-fix) | marker, tree = tip | marker, tree = tip |
| restart | see d-restart | see d-restart | see d-restart | see d-restart |
| zero score (comparable, 0.0) | recorded 0.0, tree NO | ok | ok | ok |
| added file | tree NO, Check diff blind | ok | ok, Check diff sees it | ok, Check diff blind unless staged |
| deletion | tree NO | tree ok, apply NO (file not deleted) | tree ok, apply NO | tree ok, apply NO |

Per-experiment fields for the first column under "improvement" (shas abbreviated, full list in `trace-output.md`):

| field | S0 | S1 | S2 |
| --- | --- | --- | --- |
| measured parent | start-run commit, `steps=20` | same | same |
| evaluated tree | `steps=7`, 0.875 | same | same |
| experiment sha and tree | tree `steps=20` | metadata commit, tree `steps=7` (patch commit is its parent) | commit, tree `steps=7` |
| history diff | only `clo/output/...` and `clo/traces/...` additions | empty | `M surfaces/sampler.yaml` |
| diff measured parent to experiment | empty | `M surfaces/sampler.yaml` | `M surfaces/sampler.yaml` |
| next parent | baseline tree | `steps=7` tree | `steps=7` tree |
| observer `commit_ref` tree equals evaluated | no | yes | yes |
| `clo apply` restores | baseline tree | `steps=7` tree | `steps=7` tree |

Fresh checkout, as asked: recovers the selected change and explains its metric movement under S1 and S2 (re-scoring the experiment commit and the measured parent reproduced both recorded values in every S1 and S2 case where a score exists); under S0 and under the unmodified loop in general it does neither.

## 3. Decisions

### d-next-tree: inherit the evaluated tree, or the best tree

Lineage run: baseline 0.55; exp-001 sets steps 7 (0.875); exp-002 sets steps 30 (0.300); exp-003 only adds `lora.yaml`.

| | Inherit evaluated (S1/S2/P1) | Inherit best, linear history (S1/S2) | Inherit best, sibling parent (S1/S2) |
| --- | --- | --- | --- |
| exp-003 measured parent | exp-002 (regressed, steps 30) | exp-001 (best) | exp-001 |
| exp-003 score | 0.40 (lora edit worth +0.10 over its parent) | 0.975 | 0.975 |
| git first parent equals measured parent | yes | no (git parent is the regressed tip) | yes |
| `git show` of exp-003 under S2 | `A lora.yaml` (correct) | `A lora.yaml` plus `M sampler.yaml` (diff against the regressed parent; the edit was only `lora.yaml`) | `A lora.yaml` (correct) |
| experiments in `get_experiment_log(branch)` | exp-001, 002, 003 | exp-001, 002, 003 | exp-001, exp-003 |
| commits reachable from any ref | 5 | 5 | 4 (exp-002's commit is unreachable and will be garbage-collected) |
| `clo apply` | best (exp-001) tree, correct | best (exp-003) tree, correct | best (exp-003) tree, correct |

- Evidence for evaluated: the history is a straight line, the git first parent is the measured parent, `git show` is already a correct history diff, and each commit explains its own metric movement with no new trailer. Cost: a regression is carried forward (exp-003's `lora.yaml` gain is measured from 0.30 and can never beat the 0.875 best), so search quality depends on the planner recovering. That is a search-policy concern, not a record-truth concern.
- Evidence for best: later experiments are measured from the best known tree. Cost under a single branch ("linear"): the commit's git ancestry no longer says which tree was inherited, so a new `CLO-Measured-Parent` trailer is required and the history diff base must change in `clo show`, `history_explorer.get_experiment_details` and any observer consumer. Cost under a sibling parent (the roadmap's "history becomes a tree of attempts"): the existing branch log loses the regression entirely (`get_experiment_log` returns two experiments) and its commit becomes unreachable, so keeping "regressions stay in history as negative results" needs a ref per experiment, which the current single-branch `get_raw_experiment_commits(branch)` cannot read.
- P1 inherits the evaluated tree but keeps the loop's `primary_before` (best or baseline): in the lineage trace exp-003 records `primary_before=0.875` while its measured parent scores 0.30, so re-scoring the measured parent mismatches. Recording the truth needs the `primary_before` change below, not just the tree.
- Both options change what the engineer observes: under evaluated, `primary_before` must become the measured parent's score (today it is the best experiment's score, or the baseline). That is a decision for the lead, not a finding to fold in.
- Recommendation: evaluated, if the goal is the smallest change that makes the record true. Choose best only together with linear history, a measured-parent trailer, and a diff base change; do not choose best with sibling parents on a single branch.
- Limits: scores come from a synthetic deterministic evaluator; no experiment of how an LLM planner behaves after inheriting a regression; the "best" selection used here is the existing `derive_best_experiment` (baseline is not a candidate, see the `clo apply` target paragraph).

### d-restart: discard an interrupted iteration, or resume from its patch commit

- Observed on `main` (KeyboardInterrupt at two points: after the proposer's edit; after evaluation, before commit): the `finally` in `worktree_context` removes the worktree (no orphan left), the branch log is unchanged, the primary checkout is left on `clo/experiments/<run>`, and untracked `clo/output/...` and `clo/traces/...` remain. Re-running `optimize` with the same run id completes. Because the restart reads `current_branch` as its `original_branch`, it ends on the experiment branch: the user is not returned to their branch after the restart. (A hard kill was not simulated; `cleanup_orphaned_worktrees` covers the worktree directory, by code reading only.)
- Discard (simulated S1 and S2): no persistent artifact needed. The iteration is redone: the proposer ran twice in the discard trace, once in the resume trace. The re-run produced the identical record only because the fake proposer is deterministic.
- Resume (simulated, pending ref `refs/clo/pending/<run>/<exp>` pointing at the latest patch commit): recovery finds the ref, re-runs the runner and evaluation on the patch tree, and writes the experiment commit. The patch commit must carry what the record needs without the planner and proposer: the measured parent, hypothesis and rationale. The success evaluator's lesson is not in Git, so that Role call still happens. Resume works under both shapes; with S2 it needs the same pre-evaluation patch commit, kept on the pending ref and squashed into the single commit. The pending ref must be removed after the commit; a rule for a stale ref (policy changed, base moved) was not exercised.
- Recommendation: discard for the first Git-true version. Resume is separable from the commit shape (it needs only a durable patch commit and a stale-ref rule), so choosing S2 does not close it.
- Limits: no real LLM nondeterminism, so the cost of lost work and the risk that a resumed patch no longer matches a fresh plan are not measured; interruption was a Python exception, not SIGKILL.

### d-failed-edits: not retained, or retained outside the experiment branch

- Not retained: S2 never commits a failed tree. S1 commits patch commits in the detached worktree; after the pending ref is deleted they are dangling, and `git gc --prune=now` removed all three (verified). The abandoned marker commit keeps the reason and envelope only; its history diff is empty, as on `main`.
- Retained: a ref per failed iteration keeps the objects through `gc` (verified). `refs/heads/clo/failed/<run>-<exp>` appears in a fresh clone as a remote-tracking branch, so it travels with clones and pushes of all branches; `refs/clo/failed/...` is not cloned. Names under the experiment branch cannot work: `clo/experiments/<run>/failed/<exp>` cannot be created while `clo/experiments/<run>` exists (Git ref directory/file conflict, verified), and a sibling `clo/experiments/<run>-failed` would be returned by `find_latest_experiment_branch` as the latest branch (verified). The namespace has to sit outside `clo/experiments/*`. The marker commit can name the ref in a trailer. A cleanup rule is needed and was not designed here.
- Failed edits have no evaluated tree and no metric to explain, so no record-truth requirement depends on retaining them.
- Recommendation: not retained until an engineer need for inspection is stated; retaining is a small addition (one ref write plus a lifetime rule) under either shape, and cheaper under S1.
- Limits: inspection value to engineers is not something Git traces can show; a Check-stage-rejected patch (Check burnout) was reasoned about, not traced.

### Patch commit plus metadata commit (S1), or single commit (S2)

- Both recover and explain, per section 2. Differences observed:
  - Commits: S1 makes two commits per experiment (8 commits on the branch for three experiments, against 5 for S2).
  - `clo show` and `get_commit_diff` use `git show --patch <experiment>`: with S1 that is empty for every experiment (verified through the real command); with S2 it is the edit.
  - Parser: a patch commit that carries `CLO-Run` and no `CLO-Outcome` is parsed as a `success` experiment with no metrics (verified with `derive_experiment_log`); the harness patch commits therefore carry `CLO-Patch` only.
  - Check stage: `get_diff_stat` and `get_diff_text` run `git diff --name-only <baseline>`, which omits untracked files. On `main` and under S2 an added file is invisible to surface compliance, syntax checks, `adapter.proposer_precheck` and the critic. S1's pre-Check patch commit makes it visible; `git add -N <path>` before the diff does too (verified), so this is not a reason to choose S1.
  - Evaluated tree identity: with S1 the committed object is evaluated (the patch commit exists before evaluation). With S2 the tree is staged after evaluation; in every traced case the staged surface tree equalled the evaluated tree, but only because nothing mutates the surface during evaluation.
- Recommendation: S2 as the experiment record (least change to `clo show`, `history_explorer`, observers and the parser); add a pre-evaluation patch commit on a pending ref only if resume is chosen.
- Limits: sizes of real plugins and monorepo-style surfaces were not tested; patch-commit chains over repair attempts were traced for exhausted repair only.

### Measured parent, history diff base, target of `clo apply`

- Measured parent: the commit the worktree was created from. Recommendation: make `primary_before` the measured parent's score and keep the git first parent equal to it (the evaluated option); if "best" is chosen, add `CLO-Measured-Parent`. The baseline score is not recorded in Git on `main` (the loop re-measures it at every start, `run_loop.py:303-305`); the first experiment's "before" can be reproduced only by re-scoring the start-run commit, which the trace did successfully.
- History diff base: the measured parent. It equals `git show` exactly when the first parent is the measured parent; it differs for best-linear (section 3, d-next-tree).
- `clo apply` target: the best experiment's evaluated tree. `apply_cmd.py` runs `git checkout <best> -- .` and then `git checkout HEAD -- clo/traces/`. Traced faults: (a) it does not delete files the best experiment deleted (deletion case: `extra.yaml` stays; verified under P1, S1 and S2); (b) it restores everything committed in the tree, including `clo/output` (on `main` with committed output, six files); (c) because the baseline is not an experiment record, one comparable regression with no better experiment becomes "best" and `clo apply` installs it (verified); (d) in a fresh clone `clo apply` fails with `No experiment branches found.` until a local branch exists, because it lists local heads and a clone has only the remote-tracking ref (verified).

### Where bulky run output could live (1 MB per iteration, five iterations)

| layout | files under `clo/output` in the branch tip tree | origin `.git` | fresh clone `.git` |
| --- | --- | --- | --- |
| `main`: output under `clo/output`, committed by `git add -A` | 6 | 6604 KB | 6276 KB (and `clo apply` restores all six into the user's tree) |
| output untracked (path scoped staging) | 0 | 340 KB | 128 KB |
| output committed on `refs/clo/output/<run>/<exp>` (simulated) | 0 | 5620 KB | 128 KB (not cloned) |

The existing `CLO-Output-Dir` trailer already records the path. Recommendation: keep run output out of the experiment tree and stage only declared surface paths; use a side ref only if durability beyond the local disk is wanted and a lifetime rule exists. Limit: `clone` sizes use `file://` clones of loose objects; no packing or remote transport was measured.

### d-current-fix: size of repairing the current code (deferred, not decided)

- Prototype `p1_repair` in the harness is 29 non-blank, non-comment lines. It captures the worktree's surface diff before teardown and replays it into the primary checkout before the existing `commit_experiment`. It made improvement, regression, zero score, added file and deletion record the evaluated tree and let the next iteration inherit it (section 2, column P1).
- A repair fit for `src/` is larger, because the prototype exposes four faults it does not fix:
  1. Revise: `commit_experiment` is also called for revise terminals, so a replay commits an edit that never produced comparable output, and the next iteration inherits `steps=0`. The replay must be tied to a success terminal.
  2. `git add -A` in `commit_experiment` and `commit_abandoned` (`git_ops.py:229`, `:269`) still sweeps `NOTES.txt`, `clo/output` and `clo/traces` into the commit; staging must be path scoped.
  3. `clo apply` deletions, Check-stage blindness to added files, `clo show`'s diff base if the shape changes.
  4. `primary_before`: `(best.metrics_after.get(m) if best else None) or baseline` (`run_loop.py:456-458`) takes the baseline when the best score is exactly 0.0 (verified: exp-002 recorded `primary_before=0.55` while the best scored 0.0), and `search_experiments` prints `N/A` for a 0.0 `primary_after` (verified).
- Estimate (judgment, not measured): 60 to 100 changed lines of `src/` across `git_ops.py`, `run_loop.py`, `apply_cmd.py` and the diff helpers; 150 to 250 lines of tests (the existing tests that call `commit_experiment` or `commit_abandoned`: `test_git_ops.py` 7, `test_experiment_history.py` 7, `test_skills.py` 3, `test_abandon_envelope.py` 1); and prose changes to the architecture sections on candidate isolation, git-backed lineage and resumability. The regression test drafted here moves into `tests/` with it.

## 4. Cases the harness does not reach

- Check burnout (no evaluated tree exists; same handling as exhausted repair, reasoned not traced).
- Multiple concurrent runs, several `clo/experiments/*` branches in one repository (`find_latest_experiment_branch` picks the last by name).
- `parent_ref` forks and git-notes retractions (reserved meta-layer terms, out of scope).

## 5. Limits of the evidence

- The workflow's LLM Roles are replaced by scripted terminals. Everything about Roles, Check retries, repair routing and planner behavior is outside the evidence; only the run loop, `git_ops`, the adapter, `clo apply` and `clo show` are real.
- The evaluator is a deterministic synthetic scorer over three surface files; no timing, flakiness or nondeterminism.
- S1 and S2 are modelled by the harness's `Sim`, a simulator of the shapes, not an implementation in `src/`. The observer event in the simulator is a `commit_ref` plus parsed record, not the real `IterationCommitted` seam. Where the table says "yes" for S1 and S2 it means the model holds, not that the shipped code does.
- The P1 prototype is capture-and-replay and is not a proposal; its only purpose is sizing and showing which faults survive a minimal repair.
- Interruption is a Python `KeyboardInterrupt`; hard kills, disk-full and permission errors were not simulated.
- Single plugin shape (`CLISubprocessAdapter` layout, no `.gitignore` in the plugin repository, as in `examples/invoice-extractor/`); a plugin repository with an ignore file would hide some of the stray paths this trace shows.
- Fresh-checkout results use local `file://` clones, not a remote.
