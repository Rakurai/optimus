# Plan: publish the caller and plugin contracts

Feature branch `feature/contract/main`. Spec: `plans/contract/spec.md`. Story: `docs/stories/contract/story.md`.

## Route

| Slice | Outcome | State |
|---|---|---|
| 1. Plugin interface | comfy-opt can write a plugin against a Python interface in `docs/plugin-contract.md` with fixtures. Closes comfy-opt G1–G8. | Next, awaiting issue approval |
| 2. Caller surface | Trellis can build forms, submit requests, read history and follow progress from `docs/caller-contract.md` with fixtures. Closes the Trellis X-list. | Tentative |

Slice 2 is defined after slice 1 merges, so its schemas can use the row kinds and observation shapes the plugin declares.

## Decisions carried

- No import passthrough (settled in the spec).
- Deferred: installed models as schema choices (comfy-opt Q4) waits for the schema export. Revisit in the schema-export implementation feature.
