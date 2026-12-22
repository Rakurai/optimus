# Specification: publish the caller and plugin contracts

- **Story:** `docs/stories/contract/story.md` (tracked; distilled from the draft prepared in project planning, edited at intake).
- **Feature branch:** `feature/contract/main`, worktree `.claude/worktrees/feature-contract`, created by the workflow from `main` at `6fb9285`.
- **Plan:** `plans/contract/plan.md`. At completion it is retained beside the story in `docs/stories/contract/`.
- **Authority:** `docs/PRD.md` (as amended in PR #254) owns behavior. This feature adds shape and spelling only.

## Agreement (lead, 2026-12-21)

1. Two documents hold the contract: new `docs/caller-contract.md` and an extended `docs/plugin-contract.md`. Both hold only shape and spelling, cite PRD IDs, never restate behavior, and are table-driven. Worked fixtures sit in a directory beside them. A conflict with the PRD goes to the engineer as a separate PRD change.
2. The contract is tables, prose and worked fixtures. No hand-written JSON Schema. Implementation features validate the fixtures against their generated schemas.
3. The plugin interface is Python signatures in `docs/plugin-contract.md`. No `Protocol` module lands here; the plugin-interface implementation feature owns the real types.
4. Two slices, fixtures in each: (1) the plugin interface (comfy-opt G1–G8), (2) the caller surface (Trellis X-list). The plugin interface goes first because its declared row kinds and observation shapes feed the caller schemas, and the next implementation feature and the comfy-opt port for E1 depend on it.
5. A form row is not a rubric concept. The rubric holds questions and declared summaries. The target condition and the optimization direction live in the `optimize` request. A change carries the builder instruction and rubric edits separately.
6. Progress is one event per line with a sequence number in an event file. The default is a gitignored local location unless the caller names one. `clo status` reports kind, run, branch and event file for any active run.
7. No import passthrough and no import hook. This settles roadmap decision `d-import`.
8. The Trellis and comfy-opt agents review each slice PR. The feature PR comes to the engineer because it changes the plugin contract.

## Constraints

- No version fields, negotiation or compatibility tables anywhere in the contract or fixtures.
- No consumer checkout is edited. Reviews arrive through the cross-repository coordinator.
- A documentation-only slice runs no tests; validation is `make check-fast` and a read-through against the PRD IDs it cites.
