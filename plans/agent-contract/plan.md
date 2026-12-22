# Plan: agent-driven plugin and caller contract, step 1

Spec: [spec.md](spec.md). Story: [story.md](../../docs/stories/agent-contract/story.md).

## Route

| Slice | Outcome | State |
|---|---|---|
| 1. Plugin side | A plugin author can declare execution mode and equipment, and read the role order, verification states and evidence shapes, from `docs/plugin-contract.md`, with the importable types and plugin fixtures. | Next |
| 2. Caller side | A caller can read readiness, controls, per-role usage, realized settings, verification and outstanding jobs from `docs/caller-contract.md`, with fixtures. | Tentative. Waits for slice 1 to merge. |

## Decisions

- Plugin side first: the caller surface reuses the verification, usage and evidence shapes slice 1 defines.
- Consumer review runs on each slice PR.
- Deferred: type names and where verification states sit in each record. Settled in slice 1 design.
