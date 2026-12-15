# Confidentiality and failure behavior: feature specification

Feature kind: research. The feature delivers findings, not product behavior. No `story.md` is kept; the project roadmap entry `k-trust-failure` in `plans/roadmap.html` is the source, taken from `main` at `8922195` on 2026-12-15 and approved by the lead in feature planning the same day.

## Branch and context

- Feature branch: `feature/trust-failure/main`, from `main` at `8922195`. Worktree: `.claude/worktrees/feature-trust-failure`, created by the workflow.
- Planning directory: `plans/trust-failure/`. Slice plan: `plans/trust-failure/plan.html`. At feature completion the plan is archived to `docs/stories/trust-failure/` and the planning directory removed.
- Findings and the harness live in `plans/trust-failure/spike-results/`. Nothing is written under `src/` or `tests/`, and Optimus `pyproject.toml` and lockfile are untouched. The sibling `../comfy-opt` checkout is read, never edited.
- Reused harness: the stub gateway, egress trap and real-CLI harness in `plans/conversation/spike-results/`. PR #6 archives that directory to `docs/stories/conversation/`; re-point the references once it merges. Read the harness there, and copy or import what the new spikes need rather than editing it.

## Questions

1. (Spike A) When evaluation happens locally, who constructs the feedback a hosted conversation may receive, and where can a confidential value travel on the way?
2. (Spike B, tentative, after 1.) For each SDK failure kind, does native SDK recovery suffice, and does the iteration abandon or the chain halt? Does the intended deployment complete the workload with only the gateway reachable?

## Why it is next

It runs offline on the conversation research harness and supplies the trust-boundary evidence `s-design` needs. The permissions findings already raise confidentiality questions: the CLI contacts an external host at every start, and extra environment reaches the agent's shell. Spike B's egress-limited run is the only evidence for `d-egress`, so the feature is not complete until B has run.

## Route

1. **Spike A, confidentiality trace (published first).** Informs `d-endpoint`, `d-transcripts`, `d-egress`, `d-lesson` and the local-analyst boundary.
2. **Spike B, failure outcomes (tentative).** Published after spike A's findings arrive. Informs `d-halt-abandon`, `d-hook-denial` and `d-egress`.

## Spike A scope

Put a unique synthetic value in the local sidecar. Script these cases: a successful evaluation, a repair direction containing the value, a lesson written from that evidence, a malformed result and a transform failure. For each, record which party built the text sent to the hosted conversation.

Inspect the actual requests at both stub endpoints, Git history, history-tool results, audit records and transcript destinations. Expected: the local consumer receives its input; the hosted endpoint and Git stay free of the value; a transform failure halts before forwarding. Include concurrent calls with different endpoint profiles, and a resumed conversation if the design uses one. Include what the agent's shell can read from its environment and config directory, and what the CLI sends to hosts other than the gateway.

For the "successful request to another host" payload: try a loopback stub host with a test certificate authority, using the existing proxy trap. Whether the CLI trusts such a certificate authority is itself a finding. Only if that fails, record the question as unanswerable offline and leave it to a separately authorized run.

## Spike B scope (tentative)

Drive a scripted gateway through rate limiting, service unavailability, authentication failure, a stalled or interrupted stream, malformed output after an edit, cancellation and a decision to stop before editing. Run the whole workload once with network egress limited to the gateway and record whether it completes, and what the CLI attempts. At Check retry caps 0 and 1, count edit attempts and Checks, and inspect the final tree. Record the CLI result, whether an iteration slot was consumed, whether an observer fired, and what happened to the client, worktree and branch. Spike B's scope is finalized when it is published.

## Acceptance criteria

Per spike:

- A runnable harness that executes its scripted cases offline with one command, and a trace of each case.
- A written findings note that states what was observed and the limits of the evidence, which options of the informed decisions the evidence rules out and which it leaves open, and, for spike A, which party built the hosted text in each scripted case.
- The note makes no recommendation. Choices among options belong to planning.

## Constraints

- No LLM calls and no live endpoint. Live runs need the lead's explicit authorization naming the endpoint and observation; none is granted here. `k-gateway` owns model measurement.
- Git commits remain the only durable experiment state. The sequential single-branch loop, the optimization-surface boundary and halt versus abandon semantics are fixed boundaries.
- The reference point is the native SDK client, a plain options function and one conversation for work that shares an endpoint and evidence. A finding that justifies splitting a conversation or adding application-owned machinery names the first concrete reason.
- A change to what the engineer observes is raised as a decision, not folded into a finding.
