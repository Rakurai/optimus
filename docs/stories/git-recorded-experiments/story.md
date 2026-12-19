# Git-recorded experiments

## Outcome

An engineer can recover the exact change that earned any try's score from a fresh clone. The history is a record of what was evaluated, so the engineer can trust it after the session is gone.

## Behavior

Each completed try is one commit whose tree is the optimization surface the platform evaluated. The commit is checked against a snapshot taken before the render, including added and deleted files, so the recorded change cannot differ from the measured one.

The next try starts from the branch tip, whatever its result, including a regression or a score of 0.0. An abandoned marker leaves the surface intact.

Run output and unrelated files stay out of the record, and only the declared surface paths are staged. The Check stage validates added files as well as edited ones, so a candidate containing an addition is never recorded unchecked.

An abandoned try records which experiment stopped, at what stage and why, as a diagnostic that is safe to release. The rejected edit and the transcript are discarded.

An interrupt leaves the caller's branch as it was and commits nothing. A restart keeps every completed result and begins the next try fresh.

## Acceptance criteria

- In the case that scored 0.875 on a 7-step candidate and committed 20 steps, the commit's tree is the 7-step candidate, and re-scoring a fresh clone reproduces the recorded score.
- A candidate with an added file and one with a deleted file each record a commit whose tree matches the evaluated snapshot. A candidate whose added file violates the Check stage is rejected.
- After a comparable regression or a 0.0 result, the next try starts from that commit.
- A run's output and files outside the surface are absent from the commit, and a fresh clone is not enlarged by run output.
- An abandoned marker lets an engineer on a fresh clone answer which try was abandoned, at what stage and why, and it holds none of the rejected edit.
- After an interrupt, the interrupted try is absent from the record. A restart continues from the last commit.

## Scope boundaries

- The agent layer is unchanged. The Microsoft Agent Framework workflow, the Role runner and the direct Azure OpenAI client stay until the SDK-native loop replaces them.
- Rejected edits, objections and transcripts are not retained. Recovering a pending patch after a crash is out of scope until a measured cost of lost work justifies it.
- Legacy history is not re-scored or migrated. Commits without `CLO-Outcome` are skipped.
- Hosted endpoints, confidentiality controls and the adapter contract are out of scope.
- Repairing the five `test_isolation` failures is separate maintenance and is not part of this feature.

## Open questions

- None. The lead approved this story, including the legacy-history behavior, on 2026-12-16.
