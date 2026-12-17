# Slice plan: SDK-native experiment loop

_As of 2026-12-16 · story: [story.md](../../docs/stories/sdk-native-loop/story.md) · spec: [spec.md](spec.md) (approved 2026-12-16) · feature branch `feature/sdk-native-loop/main`_

Delivery is a single feature PR, requested by the lead end to end: each slice PR merges into the feature branch after independent review and green checks, without stopping for the lead (the delivery request relaxes the primer's slice merge policy for this feature). Later slices are tentative and each is published only after its predecessor merges.

1. **[Constraints decide eligibility](https://github.com/Rakurai/optimus/issues/42)** · Accepted ([PR #48](https://github.com/Rakurai/optimus/pull/48))
   The evaluation result carries `constraints` and `evidence_ref`, and every consumer of results honors them: commit trailers, `clo history`/`clo show`, measured parent, stop conditions and `clo apply`. It comes first because the spec publishes the result shape first and it runs on the current loop, so a program can build against it before the loop changes. Covers acceptance criterion 1.
2. **[Run start and reading a run in progress](https://github.com/Rakurai/optimus/issues/49)** · In progress
   `DIRTY_SURFACE`, `--from`, `--policy`, the baseline measured in the run's own worktree, and `clo history --run` / `clo show --run`. Also on the current loop. Covers criteria 2 and 3.
3. **One conversation per iteration** · Tentative
   `clo optimize` runs an iteration on the Claude Agent SDK: opening turn, structured proposal, Check stage and repair turns, evaluation feedback, lesson, commit. Includes the endpoint, release and audit functions, adapter `check` and `prompt_fragment`, and the `claude-agent-sdk` dependency. Offline against the loopback stub gateway. Covers criteria 4 and 8.
4. **Edits stay on the surface** · Tentative
   Path-scoped permission rules, no shell, and the diff check as the backstop. Waits on slice 3. Covers criterion 5.
5. **Bounds and exits** · Tentative
   Turn deadline and limit, and every row of the exits table with its slot, worktree and child-process outcome. Waits on slice 3; independent of slice 4. Covers criteria 6 and 7.
6. **Retire the old stack and publish the contract** · Tentative
   Remove the Role runner, `typed_call`, `clo.llm`, the workflow graph, the agents and skills layers and the Agent Framework and Azure dependencies; update the architecture, glossary and ADRs; publish the adapter contract and CLI outcomes. Waits on slices 3–5. Covers criteria 9 and 10; the contract link goes to the coordinator for the comfy-opt planner.

## Open decisions

None. The value spike is a decision point after acceptance and needs the lead's separate authorization for its live run.
