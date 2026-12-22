# Plan: publish the caller and plugin contracts

Feature branch `feature/contract/main`. Spec: `plans/contract/spec.md`. Story: `docs/stories/contract/story.md`.

## Route

| Slice | Outcome | State |
|---|---|---|
| 1. Plugin interface | comfy-opt can write a plugin against a Python interface in `docs/plugin-contract.md` with fixtures. Closes comfy-opt G1–G8. | Merged (#260, issue #257). comfy-opt agent approved at `051a45e`. |
| 2. Caller surface | Trellis can build forms, submit requests, read history and follow progress from `docs/caller-contract.md` with fixtures. Closes the Trellis X-list. Also carries the plugin-contract wording follow-ups below. | Next |

## Carried into slice 2

Review of slice 1 left these non-blocking items against `docs/plugin-contract.md`:
- `ExecutionRequest.inputs` and the "Frozen files" row say "file" where a `directory` input is now possible.
- `environment` does not say how a hook receives its values. Hooks share one process, so delivery needs an argument on the request or a plugin-visible mapping (comfy-opt agent).
- It is unstated whether the `cancel` call runs under an N1 deadline.
- The frozen-regions settings row lacks the "for review" note.
- `provenance.measurement` wording ("run source only") in the Observation fields Provenance row.
- `clo start` (O1) has no plugin hook for creating a manifest. It waits on the deferred scaffold decision (roadmap `d-scaffold`) and is not a slice 2 item.

## Decisions carried

- No import passthrough (settled in the spec).
- Deferred: installed models as schema choices (comfy-opt Q4) waits for the schema export. Revisit in the schema-export implementation feature.
- comfy-opt owns its own follow-ups: its MCP allowlist for `cancel`, its PRD edits for the default sample count (X3) and version wording (B3, B6).
