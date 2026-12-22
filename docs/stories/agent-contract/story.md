# Agent-driven plugin and caller contract, step 1

## Outcome

A plugin author can declare, from the published contract alone, how Optimus equips the agents that execute and observe the plugin's artifact, and a caller can read and render what those agents produced, including whether it was verified. Both can build against the interface before enforcement is proven.

## Behavior

The feature amends the two contract documents, their fixtures and the importable plugin types to match the approved PRD amendments (P1 to P3, O4, R1, M2, S2 to S4, F1 to F3, C1 to C5, N1 to N3, A11). The contract documents keep only shape and spelling, cite PRD IDs, never restate behavior, and stay table-driven. They name no consumer.

1. **Execution mode and equipment** (`docs/plugin-contract.md`). How a plugin declares `hook` or `agent` execution, and per responsibility its skills, tool connections by logical server name and pinned reference, permitted actions, required environment names and role-specific instructions. The settings the plugin supplies for a server within operator approval.
2. **Roles and call order.** The per-try and per-run order under agent execution: the local Check, the executor commissioned after it, the isolated observer, and the deterministic check that compares the host call record with the assignment and the retained evidence. What each of `execute`, `analyze` and `cancel` means in each mode, and what stays deterministic in both. The opaque measurement context.
3. **Verification and evidence.** The `verified`, `incomplete` and `contradicted` states, separate from execution outcome, measurement availability and file evidence status, scoped by sample and output with reason codes, bounded messages and evidence references. The generic host call record and how acknowledged jobs and retrievals correlate with retained file digests.
4. **Caller surface** (`docs/caller-contract.md`). Per-prerequisite readiness in `effective` as satisfied, unsatisfied or not probed, with typed errors for missing model configuration, missing required environment and an unapproved server. The typed code, stage and guidance of the live-readiness stage. Declared execution controls and typed conflict codes. Per-role usage and per-sample realized settings in change and try records, run results and batch entries. Verification, counts per source and excluded samples in summaries and the combined view. The re-execution cap and attempt identity. Outstanding jobs on the terminal event, the error document and `clo status`.
5. **Types.** `clo.models.plugin` stops requiring `execute` and `observe` of every plugin and gains the mode, equipment, verification and usage types, importable and mypy-strict, with a test that loads the fixtures into them.
6. **Fixtures.** One example for each verification state, a combined view with one sample excluded, an unprobed prerequisite, a typed control conflict, and an interrupted operation whose outstanding job is still visible after a restart.
7. **Pending rows.** The grant vocabulary, the capability-refusal spelling and the cap rules are marked pending the enforcement spike (E2) and are not spelled here.

## Acceptance criteria

- Each amended PRD requirement that has contract-visible shape is answered in a contract document, or recorded as deliberately left to implementation with its reason.
- The documents and fixtures contain no version fields and name no consumer.
- The fixtures load into the amended types.
- The contract states nothing that the enforcement spike would contradict: every enforcement-bound row is marked pending.
- The consuming repositories' agents review each slice PR, and their objections are resolved or recorded. Findings arrive through the cross-repository coordinator.
- The amended contract conflicts with no PRD requirement.

## Scope boundaries

- No command behavior and no implementation beyond the types and the fixture-loading test.
- No grant, refusal or cap spelling (step 2, after E2).
- No consumer repository is edited.
- A non-Python plugin protocol, the reference plugin and E1 are out of scope.

## Open questions

None blocking. How `clo.models.plugin` names its new types, and where the verification states sit in each record, are settled in slice design with consumer review.
