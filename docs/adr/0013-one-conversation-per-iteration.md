# ADR-0013: One conversation per iteration, driven by the run loop

## Status

Accepted for the implementation at the commit tagged `pre-roles-baseline`. The one-conversation decision is superseded as the target by PRD R1, which requires independent conversations for the proposer, builder and evaluator. It remains the baseline arm of the PRD's E1 comparison. The permission model, the seams, the child kill and the deadline bound are independent of that change and stay in force. They carry into whichever record replaces this one.

This record replaced the earlier workflow-graph design (ADR-0001 to ADR-0011 at commit `3e068cc`). Those records are in Git history.

## Amendment: named-branch runs

One conversation per try still holds. A change is one try with an instruction, and an experiment is the same loop without one, so the conversation, the Check stage and the release and audit seams are unchanged. Output that exists is committed even when scoring or the lesson turn fails afterwards.

## Context

The earlier design ran an iteration as a workflow graph of single-purpose Roles (planner, proposer, critic, evaluators), each a separate model call with its own prompt, skills, retry state machine and schema. The Roles shared nothing but typed messages, so each had to be told what the others had learned, and the machinery for retries, halts and context hand-off outweighed the decisions it carried. The simplification also removed the independence between the author of an edit and its judge, which R1 restores on the SDK.

The Claude Agent SDK provides a conversation that edits files with built-in tools and returns structured output. That makes one conversation per iteration practical, with the loop keeping every decision about what is recorded. The choices below are expensive to reverse because adapters, tests, the audit record and committed history are built on them. The exits, the contract and the seams are specified in `docs/architecture.md`; this record holds only the reasons.

## Decision

**One conversation per iteration.** The opening turn, the `check` and `repair` turns and the `evaluation` turn share one SDK conversation bound to one worktree. The run loop drives it and alone decides to check, run, evaluate, commit, retry, abandon or halt. No Role is added for a job the evidence has not shown to need one.

**The permission model.** The conversation has the five file tools and the structured reply, and no shell or network. It reads anywhere inside the worktree, which cannot satisfy R1's limits on what the builder may retrieve (see `docs/sdk-permissions.md`), and writes only inside the effective surface. The rules are held by the driver alone: the client loads no settings, hooks, servers or instruction files from the plugin, because the plugin is the thing being optimized and must not be able to widen its own permissions. Rules are the first layer and the diff check is the second; nothing relies on a hook, because a hook fails open.

**The release and audit seams.** Every turn the conversation receives is built by one release function from typed input, and every turn passes one audit hook that records durations and outcomes and no content. A different release rule or audit sink replaces one module, not its callers. This is why `EvaluationResult.details` is not a field of any feedback type.

**A stalled CLI child is ended directly.** The SDK's close has no timeout, so a child that hangs would hang the run. On every exit the loop ends the child process itself rather than waiting on the SDK, and removes the scratch configuration it gave it.

**The deadline is the bound for the failure rows under a structured-output schema.** With a schema the CLI re-prompts after a failed call and re-prompts a model that answers only in text, so neither `is_error` nor the turn limit is observable for those endings. The wall-clock turn deadline is the only bound that is, and it ends them as a `deadline_exceeded` halt. A halt never consumes an abandoned slot, so `max_abandoned_iterations` signals reply quality only.

## Consequences

- The workflow graph, executors, skills, planner, critic and the Role runner are removed, along with the model-client and agent-framework dependencies. The adapter contract shrinks to the members in `docs/architecture.md`.
- Tests substitute at the SDK boundary (a stub gateway or a fake client), not at a function inside the loop.
- A deadline-bound halt can be slower than a classified failure would be. Tightening it means changing the deadline in policy, not adding a second bound.
- Recording a transcript or relaxing the release rule changes one seam but reopens this record's permission and audit choices.
- Rejected: a conversation per Role (the cost this record removes); a `PreToolUse` hook for path enforcement (fails open); trusting the SDK's close to end the child (no timeout).
