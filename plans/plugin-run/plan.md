# Plan: plugin interface and `clo run`

Spec: [spec.md](spec.md). Story: [story.md](../../docs/stories/plugin-run/story.md). Retention: `docs/stories/plugin-run/` at completion.

## Route

| Slice | Outcome | State |
|---|---|---|
| 0. Interface types | The plugin interface types exist with a fixture-loading test. | Merged to `main`: PR #274. |
| 1. First run | `clo run` loads a fake plugin, validates against `describe`, executes the current tree once, observes under an empty rubric and returns outputs with local evidence. No commit. G3 writer and `clo status` kind `run`. | Merged: issue #275, PR #284 (independent review clean at `8572ad6`, CI green). |
| 2. Revision and samples | `--at` runs a named revision from a read-only worktree without touching the operator's checkout. `--count` with requested and actual counts and the sampling limitation reported. Issue #285. | Merged: issue #285, PR #289 (independent review clean at `2ab8592`, CI green). Two designer tests were repaired independently on the way. |
| 3. Rubric and summaries | The branch rubric supplies questions. Declared summaries (M2), `analyze` for `vlm` questions, supplied inputs, and the measurement failure cases. | Next. Issue #290. |
| 4. Batches and progress | Persisted batches, sample continuation and earlier-answer reuse (both need the stored batches), `--combine` and the combined view, `clo show --view batches`, and the event file written. | Tentative |
| 5. Cutover and contract | `clo evaluate` and the old adapter path removed, standards reassessed with the engineer's authorization, architecture updated, and consumer review of every contract amendment. | Tentative |

Later slices stay tentative until the earlier slice merges. Slice 5 may split if the contract amendment needs its own review.

## Decisions

- `clo evaluate` is removed here, not later (engineer, 2026-12-22).
- Contract key gaps from PR #274 are amended here with consumer review (engineer, 2026-12-22).
- The import path `clo.models.plugin` stands.
- Slice 2 design (issue #285). `--at` accepts any spelling Git resolves to a commit. The result's `at` and `pinned_revision` are that commit's full SHA. The manifest and plugin come from the named revision, not the tip. The revision is materialized exactly as slice 1 materializes `HEAD`: a detached read-only worktree, removed on every exit. The tree is not stripped of `clo/rubric.json`: the contract withholds the rubric only from `guidance` and `check` (R1's conversation roles), and `execute` receives its rubric through the request. The revision is resolved before the lock is taken, so an unresolved revision or a revision with no manifest writes nothing. An `--at` run skips the dirty-checkout refusal. A revision with no manifest is `NOT_A_PROJECT`. `counts.completed` is the number of samples that produced output. A limitation the plugin reports is the result key `sampling_limitation`. A flag and its request key given together are refused with `FIELD_VALUE`.

## Open for slice design

- Where batches live on disk, within G2 (slice 4). Evidence location and the manifest's `plugin` key are settled in slice 1.

## Owed to consumer review

Slice 2 amended `docs/caller-contract.md` without consumer review: the `sampling_limitation` result key of `run` and its fixture `result-run-samples.json`, the meaning of `samples_actual` and `completed` for a run, `NOT_A_PROJECT` for a revision that holds no manifest, and the refusal of a value given by both flag and request key.

Slice 1 amended `docs/caller-contract.md` and the fixtures without consumer review: `PLUGIN_UNAVAILABLE` and `EXECUTION_FAILED` error codes, `DIRTY_CHECKOUT` for `clo run`, `result-run.json` and `error-execution-failed.json`, and `FIELD_VALUE` and `FIELD_TYPE` on path `request` for a bad request file (the contract has no spelling for it). Gather these with later amendments and request the consuming plugin's review no later than slice 5.

## Carried forward

- An infrastructure failure that leaves partial output exits 0 with a warning. The engineer has not yet confirmed this. PRD F2 names only the change case.
- `counts.completed` was always 1 in slice 1, even when failures became warnings. Slice 2 reports the samples that produced output (R3).
- Slice 1 accepts `count` above 1 and passes it to `execute`. Slice 2 owns its behavior.
