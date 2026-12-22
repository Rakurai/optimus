# Specification: agent-driven plugin and caller contract, step 1

Source: [`docs/stories/agent-contract/story.md`](../../docs/stories/agent-contract/story.md), approved by the lead on 2026-12-22 (copied from `main` at `7b29898`). The story owns the outcome, behavior, acceptance criteria and scope boundaries. This spec records the implementation agreement distilled from it.

- Feature branch: `feature/agent-contract/main`, from `main` at `7b29898`.
- Worktree: `.claude/worktrees/feature-agent-contract`, created by the workflow.
- Slice plan: [`plan.md`](plan.md). Retention destination at completion: `docs/stories/agent-contract/`.
- Governing requirements: the amended PRD (P1 to P3, O4, R1, M2, S2 to S4, F1 to F3, C1 to C5, N1 to N3, A11).

## Agreement

- The feature amends `docs/plugin-contract.md`, `docs/caller-contract.md`, `docs/fixtures/` and `clo.models.plugin`. It changes no command behavior.
- The two contract documents keep shape and spelling only, cite PRD IDs, stay table-driven, carry no version fields and name no consumer.
- Every enforcement-bound row (grant vocabulary, capability-refusal spelling, cap rules) is marked pending E2 and is not spelled.
- Each amended PRD requirement with contract-visible shape is answered in a contract document or recorded as deliberately left to implementation, with its reason.
- Fixtures load into the amended types. `clo.models.plugin` no longer requires `execute` and `observe` of every plugin.
- Consumer repositories are not edited. Their agents review each slice PR through the cross-repository coordinator, and objections are resolved or recorded.

## Slicing decisions (lead, 2026-12-22)

- Slice 1 is the plugin side: story items 1 to 3, 5 and 7, with the plugin fixtures (hook and agent declarations, one example per verification state) and the fixture-loading test.
- Slice 2 is the caller side: story item 4, with the remaining fixtures (combined view with an excluded sample, unprobed prerequisite, typed control conflict, interrupted operation with outstanding job).
- Type names in `clo.models.plugin` and where verification states sit in each record are settled in slice design with consumer review.
