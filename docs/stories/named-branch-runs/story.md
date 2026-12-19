# Make a change or run an experiment on a named branch

As an operator, I want to name a branch and have Optimus add its work there, so that the history sits where I already work and I decide what to keep.

## Outcome

`clo optimize --branch NAME` adds commits to an existing local branch. With `--instruction` it makes one change: one commit holding the edit, what was requested and where the output is. Without one it runs an experiment: tries chained tip to tip under the policy's stop conditions, each recorded whether it improved or not. With `--instruction` and `--experiment` the experiment's first try follows the instruction, for example to render the branch unchanged under a new goal or to start an integration, and the loop then continues toward the goal. Optimus never creates a branch. The operator reviews the branch and integrates it with Git.

Files the work needs, such as a goal description or a policy, are supplied with `--file DEST=SOURCE`. They are written into each try's worktree, included in its commit and available to the evaluator, and the conversation cannot edit them unless the manifest surface contains them.

## Behavior

- A change commits one child of the branch tip and nothing else. On a branch that is not checked out, only the ref moves. A clean checked-out branch follows the commit. A checked-out branch with uncommitted work is refused (`DIRTY_CHECKOUT`), as is a branch checked out in another worktree (`BRANCH_IN_USE`).
- A change that cannot produce output ends with exit 1 `change_abandoned`: no commit and no output directory left.
- An experiment chains tries from the tip, makes no baseline commit and ignores earlier experiments' cards when it counts its own. Its history is the unbroken run of tries with the same goal at the tip, so a re-run continues the count after a restart. A failed try is an empty marker commit holding the idea, reason and stage.
- Output that exists is committed. A try whose evaluation has no usable score commits as unscored with its edit and output. A failed lesson turn commits with no lesson. If the evaluator is broken, an experiment commits that try and halts (exit 2); a change commits and reports the scoring error with exit 0.
- An instruction that asks for no edit commits an unchanged tree with new output. The same try without an instruction fails Check, because an experiment must change something.
- The conversation sees the latest 10 recorded tries on the branch: idea, outcome, reason, score, lesson and a bounded diff. The evaluator's written feedback reaches it for tries made in the same process and is never committed.
- One run at a time per project: a held lock refuses a second run (`RUN_IN_PROGRESS`), and a killed run frees it. An interrupt (exit 130) leaves no commit and no leftovers, and the same command can be run again. Orphaned worktrees and their output from a killed run are removed at the next start; unrelated directories survive.
- `clo history --branch NAME` and `clo show SHA` read the record.

## Acceptance criteria

- A change on a branch that is not checked out adds exactly one commit whose plain diff is the edit, and no other branch appears.
- A clean checked-out branch follows the commit with HEAD and files matching. A dirty one is refused with the tip unchanged.
- A change that burns out its checks exits 1 with no commit and no output directory.
- An experiment stops at `max_iterations` with a chain of commits on the branch, and ignores an earlier experiment that already met the target.
- An exhausted experiment try is an empty commit with `Hypothesis`, `CLO-Abandoned` and `CLO-Stage`.
- An unjudged evaluation commits the edit as unscored with its output directory.
- A supplied file lands in the commit tree, the evaluator reads a supplied policy, and the conversation cannot edit either.
- The second try's opening turn shows the first try's idea, outcome, reason, score, lesson and a bounded diff. Evaluator feedback appears in the evaluation turn and the next opening, and in no commit.
- A held lock refuses the run, and a lock held by a killed process is free.
- An interrupt exits 130 with no commit, the same command then succeeds, and nothing is left behind.

## Not in this feature

Squash integration of a finished branch, project start, a command that installs a result into a checkout, hosted endpoints and concurrent runs.
