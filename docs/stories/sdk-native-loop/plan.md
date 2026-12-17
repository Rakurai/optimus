# Slice plan: SDK-native experiment loop

_As of 2026-12-17 · [story](story.md) · [approved specification](https://github.com/Rakurai/optimus/blob/04de3b7d89dc04304ceea2b641f5a039ee7d842a/plans/sdk-native-loop/spec.md) · feature branch `feature/sdk-native-loop/main`_

Delivery is a single feature PR, requested by the lead end to end: each slice PR merges into the feature branch after independent review and green checks, without stopping for the lead (the delivery request relaxes the primer's slice merge policy for this feature). Later slices are tentative and each is published only after its predecessor merges.

## Context

The feature moved `clo optimize` from a workflow graph of single-purpose Roles onto one Claude Agent SDK conversation per iteration, and published optimus's adapter contract. The feature branch started from `main` at `ee12097`. The approved specification, with the lead's one correction pinning Python to 3.12 or 3.13, is linked above and was retired from the planning directory when the feature completed. Its approved behavior and acceptance criteria are in the [story](story.md), and the current design is in `docs/architecture.md`. The research that fed the plan is under `plans/research/` and listed below.

## Decisions taken

The lead approved these in the specification. The rationale for the loop's shape is in ADR-0013.

| Decision | Chosen | Why |
| --- | --- | --- |
| Conversation shape | One conversation per iteration, with feedback as follow-up turns | It held a standing constraint and repaired from feedback in the live trial, and no repair history has to be assembled. |
| History access | A released projection in the opening turn and no history tool | It is the smallest code and it passes the release point. A tool can come later. |
| Permission denial | In-turn feedback that does not count against the Check cap, bounded by the turn limit | A denial leaves nothing on disk, and a cap of 0 would otherwise burn on one denial. |
| Surface enforcement | Path-scoped allow and deny rules with no shell, then the diff check, and no reliance on a hook | A hook fails open, and rules held in the research cases. |
| Halt versus abandon | A table of endings, with nothing classified by `subtype` alone | It follows the failure findings. |
| Constraint mechanism | Eligibility before score | It honors the lead's approval without optimus interpreting the adapter's checks. |
| Run-start criteria | `--from <rev>` replaces only the surface, `--policy` gives the objective, and the baseline is measured in the run's worktree | It is generic for any caller and removes the shared-checkout baseline that blocks concurrent runs. |
| Roles | No planner, evaluators, critic or lesson writer, so the one conversation proposes and writes the lesson | A role is added only for a job the evidence shows. |

## Evidence and links

- [Conversation, edits and permissions report](../../../plans/research/conversation-edits-permissions.md) for the single-conversation and path-scoped-rule results.
- [Failure findings](../../../plans/research/trust-failure-failure-findings.md) for the halt and abandon table and the cap behavior (a cap of 0 gave one attempt and an abandon, a cap of N gave N + 1).
- [Confidentiality findings](../../../plans/research/trust-failure-confidentiality-findings.md) for the release rule and the lesson.
- [Structured-output bound findings](../../../plans/research/runtime-evidence-findings.md), [gateway findings](../../../plans/research/runtime-evidence-gateway-findings.md) and the [feature report](../../../plans/research/runtime-evidence-report.md) for the deadline as the only observable bound.
- [Git-truth findings](../../../plans/research/findings.md) for the evaluated-tree commit (ADR-0012).

## Slices

1. **[Constraints decide eligibility](https://github.com/Rakurai/optimus/issues/42)** · Accepted ([PR #48](https://github.com/Rakurai/optimus/pull/48))
   The evaluation result carries `constraints` and `evidence_ref`, and every consumer of results honors them: commit trailers, `clo history`/`clo show`, measured parent, stop conditions and `clo apply`. It comes first because the spec publishes the result shape first and it runs on the current loop, so a program can build against it before the loop changes. Covers acceptance criterion 1.
2. **[Run start and reading a run in progress](https://github.com/Rakurai/optimus/issues/49)** · Accepted ([PR #55](https://github.com/Rakurai/optimus/pull/55))
   `DIRTY_SURFACE`, `--from`, `--policy`, the baseline measured in the run's own worktree, and `clo history --run` / `clo show --run`. Also on the current loop. Covers criteria 2 and 3.
3. **[One conversation per iteration](https://github.com/Rakurai/optimus/issues/57)** · Accepted ([PR #65](https://github.com/Rakurai/optimus/pull/65))
   `clo optimize` runs an iteration on the Claude Agent SDK: opening turn, structured proposal, Check stage and repair turns with their caps, evaluation feedback, lesson, commit. Includes the endpoint, release and audit functions, adapter `check` and `prompt_fragment`, and the `claude-agent-sdk` dependency. Offline against the loopback stub gateway. The largest slice: it migrates the loop-driven tests' harness onto the stub, and the designer may propose a split. Covers criteria 4 and 8.
4. **[Edits stay on the surface](https://github.com/Rakurai/optimus/issues/66)** · Accepted ([PR #71](https://github.com/Rakurai/optimus/pull/71))
   Path-scoped permission rules, no shell, and the diff check as the backstop. Waits on slice 3. Covers criterion 5.
5. **[Bounds and exits](https://github.com/Rakurai/optimus/issues/72)** · Accepted ([PR #78](https://github.com/Rakurai/optimus/pull/78))
   The turn deadline and limit enforced, and the failure rows of the exits table (halt, malformed structured output, interrupted stream, application cancel) with their slot, worktree and child-process outcome; the Check and repair cap abandons arrive with slice 3 and are exercised again here. Waits on slice 3; independent of slice 4. Covers criteria 6 and 7. Carried from slice 3's review: `turn_deadline_seconds` is stored but unenforced and the deadline must be wall-clock, since `max_turns` bounds only a model that keeps calling tools; a CLI-level test of the exit-2 `conversation_halt` mapping; a test that the worktree is removed after a failed turn; replacement coverage for the retired malformed-Role scenarios (`proposer_malformed`, `lesson_malformed`); guard `AuditLog.append` so it cannot replace an in-flight cancellation; widen the endpoint's suppressed variables (`CLAUDE_CODE_USE_FOUNDRY`, `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_SMALL_FAST_MODEL`, `ANTHROPIC_CUSTOM_HEADERS`, `ANTHROPIC_BEDROCK_BASE_URL`, `AWS_BEARER_TOKEN_BEDROCK`) or switch to an allow-list; the README's "not yet enforced" line. Carried from slice 4's review: `TestTheDiffCheckStillCatchesWhatTheRulesAllow::test_the_objection_counts_against_the_cap` takes about 185 s while passing (the next slowest test takes 8 s), probably the cap-0 abandon path waiting on the conversation's teardown; find the cause, because the full suite grew from about 420 s to 873 s; a test that no CLI child process remains after an interrupted or timed-out turn (an earlier test run left one alive for hours); no test covers a worktree reached through a symlinked directory.
6. **[Retire the old stack and publish the contract](https://github.com/Rakurai/optimus/issues/79)** · Accepted ([PR #87](https://github.com/Rakurai/optimus/pull/87))
   Remove the Role runner, `typed_call`, `clo.llm`, the workflow graph, the agents and skills layers and the Agent Framework and Azure dependencies; update the architecture, glossary and ADRs; publish the adapter contract and CLI outcomes. Waits on slices 3–5. Covers criteria 9 and 10; the contract link goes to the cross-repository coordinator for the consumer's planner.
7. **[Invalid structured output abandons, release is guarded, stale references corrected](https://github.com/Rakurai/optimus/issues/88)** · Accepted ([PR #90](https://github.com/Rakurai/optimus/pull/90))
   Corrective slice from the whole-feature acceptance review. A turn the CLI ends at its structured-output retry limit (`error_max_structured_output_retries`, `is_error` true) classified as `api_error` and halted the run; the spec's failure table says abandon. It now abandons (`proposer_malformed` or `lesson_malformed`, slot consumed). A static test fails when `Released` is constructed outside `release.py` (criterion 8). Stale references corrected. Known limit: the release guard misses an aliased import, rebinding and `getattr`.

8. **[Measure and record one baseline policy snapshot](https://github.com/Rakurai/optimus/issues/92)** · Accepted ([PR #94](https://github.com/Rakurai/optimus/pull/94), 2026-12-17)
   A new run captures the selected working policy at validation. The runner and Git receive separate copies of those bytes, so changing the source during execution cannot change the recorded baseline. Applies to the working default and an explicit policy file.

9. **[Classify SDK failures that produce no result](https://github.com/Rakurai/optimus/issues/95)** · Accepted ([PR #97](https://github.com/Rakurai/optimus/pull/97), 2026-12-17)
   Connection, query and receive failures from the SDK now produce an unclassified halt with exit 2. A disconnect error cannot replace a prior halt or cancellation.

## Accepted exception for [PR #91](https://github.com/Rakurai/optimus/pull/91)

On 2026-12-17 the lead accepted the documented filename limitation for [slice 4, R2](https://github.com/Rakurai/optimus/issues/66). An absolute `Glob` pattern can list names outside the worktree. File contents remain inaccessible and the write boundary stays unchanged.

## Follow-up after acceptance review

- A disconnect failure after a successful result can still surface an SDK exception and lose an uncommitted iteration. Decide whether to keep the result or halt without a record. Test a successful reply followed by a failed disconnect, checking the CLI outcome, committed tree and cleanup. [Slice #95](https://github.com/Rakurai/optimus/issues/95) covers failures without a result and preserves failures already in flight.
- A continued run and `clo apply` can use a different objective if the caller's policy changes. Exercise opposing directions when selecting the policy source.
- The permission rules narrow writes to the effective surface. The diff check uses the manifest surface. Test a policy-excluded manifest entry in the backstop before relying on that narrower boundary.
- [Slice #42](https://github.com/Rakurai/optimus/issues/42) treats an infeasible experiment as a stall. It cannot reset the counter or meet the target.

## Open decisions

These stayed unresolved when the feature was delivered, and this archive decides none of them. The `clo apply` policy source, a continued run's objective, the retained `revise` path and the permission boundary against the manifest surface remain open for the project planner.

- **Which policy does `clo apply` use?** It reads the caller's `clo/policy.yaml`, not the run's snapshot, so a run started with `--policy` and a different objective direction would be applied under the wrong one. A: apply under the run's baseline snapshot (the snapshot exists since slice 2). B: keep today's rule. Recommended: A, as a small change in slice 6 or earlier. Nothing in slices 1–3 depends on the answer.

- **Slice 3 behaviors for the lead to confirm** (all conform to the spec text): the new loop never records `revise`, so a non-comparable run abandons with `repair_burnout` and uses a `max_abandoned` slot; the only credential source is one API-key environment variable, so Bedrock, Vertex and token-authenticated users cannot run `clo optimize` yet; the audit unit is a conversation turn, not each model call (R9 says "every model call").
- **Failure rows of the exits table (criterion 6, slice 5).** Under a structured-output schema the pinned CLI re-prompts a failed API call without end (2,144 requests in 20 s after a 400), so through the real CLI the "failed API call" and "interrupted stream" rows are observable only as `deadline_exceeded`; the classification of `is_error`, authentication failure and `error_during_execution` is proven only through a fake client at the SDK boundary. A: accept the deadline as the bound for those rows. B: authorize one live observation of whether the CLI ever returns `is_error` under a schema. Recommended: A, and B with the value spike's live run.
- **Observer events (slice 5).** An abandon fires one observer event; a halt or an application cancel fires none because nothing is committed. Confirm, or ask for a halt event.
- **Ending a stalled CLI (slice 5).** The driver kills the CLI child through the SDK's private `client._transport._process` because the SDK's `close()` waits on the child with no timeout. The SDK is pinned `==0.1.48` and the real-CLI child-gone tests fail if it changes. Revisit when the SDK offers a bounded close.
- **A run that stops without a typed halt exits 0.** Secrets that fail to load, a baseline without metrics, a run branch without a baseline record, and an evaluated surface that changes before the commit (ADR-0012) all end the run with status `aborted` and exit 0. The last has no test. Confirm exit 0 is intended.
- **Behaviors the whole-feature review raised, unchanged.** (a) The Check retry count resets after each repair, so an iteration can see up to cap × (repairs + 1) objections; the spec does not say per iteration or per attempt. (b) An empty diff passes the Check stage and records a success experiment whose tree equals its parent. (c) A model edit during the evaluation (lesson) turn trips the ADR-0012 compare and aborts the run silently with exit 0; a prompt line or an abandon would be gentler. (d) The history projection in each opening turn is unbounded. (e) Against a failing endpoint the CLI re-issues requests without pause, so the default 900 s deadline is the only bound on request volume; consider a lower default or a README warning.
- **Kept on purpose.** `FailureEvalOutput` and the `revise` path, the unread Policy fields (`schema_retry_cap`, `transient_retry_cap`, `optimizer.deployment`, `temperature`, `log_llm_content`), `IterationInput.prior_terminal` (observer context only) and the `AgentRole` literal remain until a later feature decides their fate. `.claude/skills/azure-wf/SKILL.md` still documents the retired Agent Framework stack and awaits the lead's decision.
- **Standards reassessment.** `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` describe only the old stack's test convention. Slice 3 added the stub-gateway convention; slice 4 added scripted tool calls with recorded results and testing permission behavior through the real bundled CLI, and `CODE_STANDARDS.md` has no home for the rule that a tool denial is in-turn feedback, not a Check rejection or a halt. A proposal via `poc:standards-compilation` comes with the feature PR; editing the standards needs the engineer's authorization.

The value spike is a decision point after acceptance and needs the lead's separate authorization for its live run.
