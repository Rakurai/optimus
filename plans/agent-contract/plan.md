# Plan: agent-driven plugin and caller contract, step 1

Spec: [spec.md](spec.md). Story: [story.md](../../docs/stories/agent-contract/story.md).

## Route

| Slice | Outcome | State |
|---|---|---|
| 1. Plugin side | A plugin author can declare execution mode and equipment, and read the role order, verification states and evidence shapes, from `docs/plugin-contract.md`, with the importable types and plugin fixtures. | Merged: issue #337, PR #341. Consumer review pending through the coordinator. Non-blocking review notes carried to slice 2 (see Decisions). |
| 2. Caller side | A caller can read readiness, controls, per-role usage, realized settings, verification and outstanding jobs from `docs/caller-contract.md`, with fixtures. | Next |

## Decisions

- Plugin side first: the caller surface reuses the verification, usage and evidence shapes slice 1 defines.
- Consumer review runs on each slice PR.
- Deferred: type names and where verification states sit in each record. Settled in slice 1 design.
- Slice 1 review notes carried forward, to fix alongside consumer review changes: `execution` presence is "Required" in the description table and "When agent" in the Equipment table; `ToolConnection.settings` and the per-server settings ownership row are not marked pending E2; a few cells restate PRD behavior and should cite the ID only.
- Consumer review of slice 1 and 2 is resolved or recorded before the feature PR.
