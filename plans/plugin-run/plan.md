# Plan: plugin interface and `clo run`

Spec: [spec.md](spec.md). Story: [story.md](../../docs/stories/plugin-run/story.md). Retention: `docs/stories/plugin-run/` at completion.

## Route

| Slice | Outcome | State |
|---|---|---|
| 0. Interface types | The plugin interface types exist with a fixture-loading test. | Merged to `main`: PR #274. |
| 1. First run | `clo run` loads a fake plugin, validates against `describe`, executes the current tree once, observes under an empty rubric and returns outputs with local evidence. No commit. G3 writer and `clo status` kind `run`. | Merged: issue #275, PR #284 (independent review clean at `8572ad6`, CI green). |
| 2. Revision and samples | `--at` runs a named revision from a read-only worktree without touching the operator's checkout. `--count` with requested and actual counts and the sampling limitation reported. Issue #285. | In design. |
| 3. Rubric and summaries | The branch rubric supplies questions. Declared summaries (M2), `analyze` for `vlm` questions, supplied inputs, and the measurement failure cases. | Tentative |
| 4. Batches and progress | Persisted batches, sample continuation and earlier-answer reuse (both need the stored batches), `--combine` and the combined view, `clo show --view batches`, and the event file written. | Tentative |
| 5. Cutover and contract | `clo evaluate` and the old adapter path removed, standards reassessed with the engineer's authorization, architecture updated, and consumer review of every contract amendment. | Tentative |

Later slices stay tentative until the earlier slice merges. Slice 5 may split if the contract amendment needs its own review.

## Decisions

- `clo evaluate` is removed here, not later (engineer, 2026-12-22).
- Contract key gaps from PR #274 are amended here with consumer review (engineer, 2026-12-22).
- The import path `clo.models.plugin` stands.

## Open for slice design

- How the project manifest names its plugin.
- Where evidence and batches live on disk, within G2.

## Owed to consumer review

Slice 1 amended `docs/caller-contract.md` and the fixtures without consumer review: `PLUGIN_UNAVAILABLE` and `EXECUTION_FAILED` error codes, `DIRTY_CHECKOUT` for `clo run`, `result-run.json` and `error-execution-failed.json`, and `FIELD_VALUE` and `FIELD_TYPE` on path `request` for a bad request file (the contract has no spelling for it). Gather these with later amendments and request the consuming plugin's review no later than slice 5.

## Carried forward

- An infrastructure failure that leaves partial output exits 0 with a warning. The engineer has not yet confirmed this. PRD F2 names only the change case.
- `counts.completed` is always 1, even when failures became warnings. Settled in slice 2 (R3).
- Slice 1 accepts `count` above 1 and passes it to `execute`. Slice 2 owns its behavior.
