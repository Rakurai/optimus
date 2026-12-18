# ADR-0013: One conversation per iteration, driven by the run loop

## Status

Accepted. Supersedes ADR-0001, ADR-0003, ADR-0004, ADR-0005, ADR-0006, ADR-0008 and ADR-0009.

## MVP2 clarification

Keep one Claude Agent SDK conversation for decisions and edits that benefit from shared context. This avoids losing constraints on handoff. In the revised design, conversational continuity does not require edit permission during planning. Establish the chosen change and limits first, then enable scoped edits. A directed request can supply the choice without a planning turn. An exact operation can use the plugin directly without any conversation.

The original opening turn and mandatory assessment sequence below describe the released search loop. For MVP2, search requests assessment and a lesson when needed. Execution must be durable before either. Starting Integration from a different Main opens a fresh session so earlier edit authority cannot follow the idea. Existing Check, feedback restrictions and audit obligations still apply.

## Context

The earlier design ran an iteration as a workflow graph of single-purpose Roles (planner, proposer, critic, evaluators), each a separate model call with its own prompt, skills, retry state machine and schema. The Roles shared nothing but typed messages, so each had to be told what the others had learned, and the machinery for retries, halts and context hand-off outweighed the decisions it carried.

The Claude Agent SDK provides a conversation that edits files with built-in tools and returns structured output. That makes one conversation per iteration practical, with the loop keeping every decision about what is recorded. The choices below are expensive to reverse because adapters, tests, the audit record and committed history are built on them. The exits, the contract and the seams are specified in `docs/architecture.md`; this record holds only the reasons.

## Decision

**One conversation per iteration.** The opening turn, the `check` and `repair` turns and the `evaluation` turn share one SDK conversation bound to one worktree. The run loop drives it and alone decides to check, run, evaluate, commit, retry, abandon or halt. No Role is added for a job the evidence has not shown to need one.

**The permission model.** The conversation has the five file tools and the structured reply, and no shell or network. It reads anywhere inside the worktree and writes only inside the effective surface. The rules are held by the driver alone: the client loads no settings, hooks, servers or instruction files from the plugin, because the plugin is the thing being optimized and must not be able to widen its own permissions. Rules are the first layer and the diff check is the second; nothing relies on a hook, because a hook fails open.

**The release and audit seams.** Every turn the conversation receives is built by one release function from typed input, and every turn passes one audit hook that records durations and outcomes and no content. A different release rule or audit sink replaces one module, not its callers. This is why `EvaluationResult.details` is not a field of any feedback type.

**A stalled CLI child is ended directly.** The SDK's close has no timeout, so a child that hangs would hang the run. On every exit the loop ends the child process itself rather than waiting on the SDK, and removes the scratch configuration it gave it.

**The deadline is the bound for the failure rows under a structured-output schema.** With a schema the CLI re-prompts after a failed call and re-prompts a model that answers only in text, so neither `is_error` nor the turn limit is observable for those endings. The wall-clock turn deadline is the only bound that is, and it ends them as a `deadline_exceeded` halt. A halt never consumes an abandoned slot, so `max_abandoned_iterations` signals reply quality only.

## Consequences

- The workflow graph, executors, skills, planner, critic and the Role runner are removed, along with the model-client and agent-framework dependencies. The adapter contract shrinks to the members in `docs/architecture.md`.
- Tests substitute at the SDK boundary (a stub gateway or a fake client), not at a function inside the loop.
- A deadline-bound halt can be slower than a classified failure would be. Tightening it means changing the deadline in policy, not adding a second bound.
- Recording a transcript or relaxing the release rule changes one seam but reopens this record's permission and audit choices.
- Rejected: a conversation per Role (the cost this record removes); a `PreToolUse` hook for path enforcement (fails open); trusting the SDK's close to end the child (no timeout).
