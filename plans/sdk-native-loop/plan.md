# Slice plan: SDK-native experiment loop

_As of 2026-12-16 · story: [story.md](../../docs/stories/sdk-native-loop/story.md) · spec: [spec.md](spec.md) (approved 2026-12-16) · feature branch `feature/sdk-native-loop/main`_

Delivery is a single feature PR, requested by the lead end to end: each slice PR merges into the feature branch after independent review and green checks, without stopping for the lead (the delivery request relaxes the primer's slice merge policy for this feature). Later slices are tentative and each is published only after its predecessor merges.

1. **[Constraints decide eligibility](https://github.com/Rakurai/optimus/issues/42)** · Accepted ([PR #48](https://github.com/Rakurai/optimus/pull/48))
   The evaluation result carries `constraints` and `evidence_ref`, and every consumer of results honors them: commit trailers, `clo history`/`clo show`, measured parent, stop conditions and `clo apply`. It comes first because the spec publishes the result shape first and it runs on the current loop, so a program can build against it before the loop changes. Covers acceptance criterion 1.
2. **[Run start and reading a run in progress](https://github.com/Rakurai/optimus/issues/49)** · Accepted ([PR #55](https://github.com/Rakurai/optimus/pull/55))
   `DIRTY_SURFACE`, `--from`, `--policy`, the baseline measured in the run's own worktree, and `clo history --run` / `clo show --run`. Also on the current loop. Covers criteria 2 and 3.
3. **[One conversation per iteration](https://github.com/Rakurai/optimus/issues/57)** · Accepted ([PR #65](https://github.com/Rakurai/optimus/pull/65))
   `clo optimize` runs an iteration on the Claude Agent SDK: opening turn, structured proposal, Check stage and repair turns with their caps, evaluation feedback, lesson, commit. Includes the endpoint, release and audit functions, adapter `check` and `prompt_fragment`, and the `claude-agent-sdk` dependency. Offline against the loopback stub gateway. The largest slice: it migrates the loop-driven tests' harness onto the stub, and the designer may propose a split. Covers criteria 4 and 8.
4. **Edits stay on the surface** · Tentative
   Path-scoped permission rules, no shell, and the diff check as the backstop. Waits on slice 3. Covers criterion 5.
5. **Bounds and exits** · Tentative
   The turn deadline and limit enforced, and the failure rows of the exits table (halt, malformed structured output, interrupted stream, application cancel) with their slot, worktree and child-process outcome; the Check and repair cap abandons arrive with slice 3 and are exercised again here. Waits on slice 3; independent of slice 4. Covers criteria 6 and 7. Carried from slice 3's review: `turn_deadline_seconds` is stored but unenforced and the deadline must be wall-clock, since `max_turns` bounds only a model that keeps calling tools; a CLI-level test of the exit-2 `conversation_halt` mapping; a test that the worktree is removed after a failed turn; replacement coverage for the retired malformed-Role scenarios (`proposer_malformed`, `lesson_malformed`); guard `AuditLog.append` so it cannot replace an in-flight cancellation; widen the endpoint's suppressed variables (`CLAUDE_CODE_USE_FOUNDRY`, `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_SMALL_FAST_MODEL`, `ANTHROPIC_CUSTOM_HEADERS`, `ANTHROPIC_BEDROCK_BASE_URL`, `AWS_BEARER_TOKEN_BEDROCK`) or switch to an allow-list; the README's "not yet enforced" line.
6. **Retire the old stack and publish the contract** · Tentative
   Remove the Role runner, `typed_call`, `clo.llm`, the workflow graph, the agents and skills layers and the Agent Framework and Azure dependencies; update the architecture, glossary and ADRs; publish the adapter contract and CLI outcomes. Waits on slices 3–5. Covers criteria 9 and 10; the contract link goes to the coordinator for the comfy-opt planner.

## Open decisions

- **Which policy does `clo apply` use?** It reads the caller's `clo/policy.yaml`, not the run's snapshot, so a run started with `--policy` and a different objective direction would be applied under the wrong one. A: apply under the run's baseline snapshot (the snapshot exists since slice 2). B: keep today's rule. Recommended: A, as a small change in slice 6 or earlier. Nothing in slices 1–3 depends on the answer.
- **Baseline policy with uncommitted edits.** If `clo/policy.yaml` has uncommitted edits and `--policy` is absent, the baseline is measured under the committed policy while the snapshot stores the working file (reviewer's observation on slice 2). A: refuse a dirty `clo/policy.yaml` at start. B: measure under the working file. Recommended: B, so what is recorded is what was measured; fold into the loop slices that touch the same code.

- **Slice 3 behaviors for the lead to confirm** (all conform to the spec text): the new loop never records `revise`, so a non-comparable run abandons with `repair_burnout` and uses a `max_abandoned` slot; the only credential source is one API-key environment variable, so Bedrock, Vertex and token-authenticated users cannot run `clo optimize` yet; the audit unit is a conversation turn, not each model call (R9 says "every model call").
- **Standards reassessment.** `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` describe only the old stack's test convention. Slice 3 added the stub-gateway convention. A proposal via `poc:standards-compilation` comes with the feature PR; editing the standards needs the engineer's authorization.

The value spike is a decision point after acceptance and needs the lead's separate authorization for its live run.
