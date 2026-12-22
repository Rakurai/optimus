# Plan: agent-driven plugin and caller contract, step 1

Story: [story.md](story.md). The feature's specification was retired at completion and Git history keeps it.

## Route

| Slice | Outcome | State |
|---|---|---|
| 1. Plugin side | A plugin author can declare execution mode and equipment, and read the role order, verification states and evidence shapes, from `docs/plugin-contract.md`, with the importable types and plugin fixtures. | Merged: issue #337, PR #341. |
| 2. Caller side | A caller can read readiness, controls, per-role usage, realized settings, verification and outstanding jobs from `docs/caller-contract.md`, with fixtures. | Merged: issue #342, PR #347. Carried the slice 1 review notes. |
| Corrective | Findings of the whole-feature review: caller-contract consistency, a pending-E2 row, fixture counts and a pin spelling. | Merged: issue #348, PR #349. |

## Decisions

- Plugin side first: the caller surface reuses the verification, usage and evidence shapes slice 1 defines.
- Type names and the placement of verification states were settled in slice 1 design (issue #337).
- Left to implementation: stricter type validation (`Verification.reason_code` for non-verified states, `equipment` under `hook`, `ExcludedSample.reason_code`).
- Step 2 (grants, refusal spelling, N1 submission caps) waits for E2.
- Left to the engineer's decision: consumer review per slice is not required. A consumer that finds a gap reports it afterward through the coordinator.
- The `reexecution_cap` is a plain Optimus counter, default 0, settled in the caller contract. The types cannot express its refusal or allowance of a re-execution, because that is command behavior, so the tests check the published cap and that each fixture's `attempt_log` stays within it.
- A live readiness probe that cannot reach the service is `INFRASTRUCTURE_UNAVAILABLE` at stage `readiness`. `READINESS_FAILED` means the probe reached the service and found a prerequisite unsatisfied.
