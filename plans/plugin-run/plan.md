# Plan: plugin interface and `clo run`

Spec: [spec.md](spec.md). Story: [story.md](../../docs/stories/plugin-run/story.md). Retention: `docs/stories/plugin-run/` at completion.

## Route

| Slice | Outcome | State |
|---|---|---|
| 0. Interface types | The plugin interface types exist with a fixture-loading test. | Merged to `main`: PR #274. |
| 1. First run | `clo run` loads a fake plugin, validates against `describe`, executes the current tree once, observes under an empty rubric and returns outputs with local evidence. No commit. G3 writer and `clo status` kind `run`. | Next. |
| 2. Revisions, samples and summaries | `--at` from another checkout, `--count` with continuation and reuse, rubric questions, declared summaries and `analyze`, with the failure vocabulary. | Tentative |
| 3. Batches and combined view | Persisted batches, `--combine`, `clo show --view batches`, event file. | Tentative |
| 4. Cutover and contract | `clo evaluate` and the old adapter path removed, architecture updated, contract gaps spelled with consumer review. | Tentative |

Later slices stay tentative until the earlier slice merges. Slice 4 may split if the contract amendment needs its own review.

## Decisions

- `clo evaluate` is removed here, not later (engineer, 2026-12-22).
- Contract key gaps from PR #274 are amended here with consumer review (engineer, 2026-12-22).
- The import path `clo.models.plugin` stands.

## Open for slice design

- How the project manifest names its plugin.
- Where evidence and batches live on disk, within G2.
