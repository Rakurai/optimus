# Git-recorded experiments

## Outcome

An engineer can recover the exact change that earned any experiment's score from a fresh clone, and `clo apply` installs an experiment only when it strictly improves on the baseline. The history is a record of what was evaluated, so the engineer can trust it after the session is gone. The feature repairs the current loop and does not change the agent layer.

## Behavior

Each completed experiment is one commit whose tree is the optimization surface the platform evaluated. The commit is checked against a snapshot taken at evaluation, including added and deleted files, so the recorded change cannot differ from the measured one.

The baseline measurement is recorded in Git. A later experiment starts from the most recent tree that produced a comparable result, and its `primary_before` is that tree's measured score, including 0.0. A comparable regression is carried forward, and a revise or abandoned marker leaves the starting surface and its score intact.

Run output and unrelated files stay out of the record, and only the declared surface paths are staged. The Check stage validates added files as well as edited ones, so a candidate containing an addition is never recorded unchecked.

`clo apply` selects among experiments with the baseline counted as a candidate. When an experiment strictly improves on the baseline under the configured objective, it installs that experiment's surface, including added and deleted files. When the baseline wins or ties, it reports that no experiment improved on the baseline and leaves the engineer's working tree untouched. A best score of 0.0 is a score, and a lone comparable regression is never reported as best. It works on a fresh clone with no local experiment branch.

A branch created before this change has no baseline record, so strict improvement cannot be established. `clo apply` refuses, leaves the working tree untouched and prints a diagnostic saying why. `clo show` and the search commands remain readable for such history.

An abandoned iteration records which experiment stopped, at what stage, why it stopped, and which measured parent remains in effect, as a diagnostic that is safe to release. The rejected edit and the transcript are discarded.

An interrupt restores the caller's branch. A restart discards the interrupted attempt, keeps every completed result and begins the next attempt fresh.

## Acceptance criteria

- In the case that scored 0.875 on a 7-step candidate and committed 20 steps, the experiment commit's tree is the 7-step candidate, and re-scoring a fresh clone reproduces the recorded score.
- A candidate with an added file and one with a deleted file each record a commit whose tree matches the evaluated snapshot. A candidate whose added file violates the Check stage is rejected.
- The baseline measurement is present in Git. After a comparable regression, the next experiment's `primary_before` is the regression's actual score. After a 0.0 result, `primary_before` is 0.0.
- A run's output and files outside the surface are absent from the commit, and a fresh clone is not enlarged by run output.
- On a fresh clone with no local experiment branch, `clo apply` installs the strictly best experiment, including its deletions and additions.
- When the baseline wins or ties, when the only comparable result is a regression, or when the best score is 0.0, `clo apply` reports that nothing improved where that is true and leaves the working tree byte-identical.
- On a branch created before this change, `clo apply` exits with the diagnostic and an unchanged working tree, and `clo show` still lists its experiments.
- An abandoned iteration's marker lets an engineer on a fresh clone answer which experiment was abandoned, at what stage, why, and which measured parent remains in effect, and it holds none of the rejected edit.
- After an interrupt, the caller's branch is checked out and the interrupted attempt is absent from the record. A restart continues from the last completed experiment.

## Scope boundaries

- The agent layer is unchanged. The Microsoft Agent Framework workflow, the Role runner and the direct Azure OpenAI client stay until the SDK-native loop replaces them.
- Rejected edits, objections and transcripts are not retained. Recovering a pending patch after a crash is out of scope until a measured cost of lost work justifies it.
- Legacy history is not re-scored or migrated.
- The starting-tree rule is provisional until a real model shows how it recovers from a carried regression, and this feature does not tune it.
- Hosted endpoints, confidentiality controls and the adapter contract are out of scope.
- Repairing the five `test_isolation` failures is separate maintenance and is not part of this feature.

## Open questions

- None. The lead approved this story, including the legacy-history behavior, on 2026-12-16.
