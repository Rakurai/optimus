# Conversations, edits and permissions: feature specification

_Historical: this research feature's completion PR (#6) was closed as superseded on 2026-12-16, and its findings were carried into `plans/roadmap.html`. Not current rules; the current workflow is in `docs/agents/workflow.md` and `AGENTS.md`._

Feature kind: research. The feature delivers findings, not product behavior. No `story.md` is kept; the project roadmap entry `k-conversation` in `plans/roadmap.html` is the source, taken from `main` at `24ecf9d` on 2026-12-15 and approved by the lead in feature planning the same day. Background: `docs/research/claude-agent-sdk-overhaul.md` (untracked in the primary checkout at the time of writing; the research handoff of 2026-12-15).

## Branch and context

- Feature branch: `feature/conversation/main`, from `main` at `24ecf9d`. Worktree: `.claude/worktrees/feature-conversation`, created by the workflow.
- Planning directory: `plans/conversation/`. Slice plan: `plans/conversation/plan.html`. The proposed archive at `docs/stories/conversation/` was contingent on completion. The proposal was superseded, and its research remains here.
- Findings and the harness live in `plans/conversation/spike-results/`. Nothing is written under `src/` or `tests/`, and Optimus `pyproject.toml` and lockfile are untouched. The sibling `../comfy-opt` checkout at `cfe3c8d` is read, never edited.

## Questions

1. Can one conversation carry a rejected edit through correction, platform execution, local evaluation and repair without Optimus assembling a repair history?
2. (Tentative, after 1.) What can the agent actually see and do under the pinned CLI?

## Why it is next

Conversation lifetime shapes the number of agents, the adapter interface and what crosses a trust boundary. The permissions spike reuses the real CLI and stub gateway the conversation spike builds.

## Route

1. **Spike A, conversation trace (published first).** Settles `d-conversation`: one long conversation versus fresh conversations seeded with selected evidence, which process owns the client, and whether Optimus needs its own options wrapper or session API.
2. **Spike B, effective permissions and data visibility (tentative).** Published after spike A's findings arrive. Settles hook versus permission mode versus tool exposure for the optimization surface, and history tools versus a searchable projection of history.

## Spike A scope

An isolated `uv` project in `plans/conversation/spike-results/` pins the Claude Agent SDK (installed version `0.1.48` at planning time) and records it and its bundled CLI version. It runs the real CLI against a scripted stub gateway and a fake platform.

Workload: the imported sampler workflow. Baseline 20 steps. A first edit is rejected, a corrected edit follows, then a platform run, local evaluation and repair or completion.

Both conversation designs run on the same workload, varying only the conversation choice:

- **(a)** one long conversation carries the whole experiment;
- **(b)** fresh conversations seeded with selected evidence.

For each turn it captures: the evidence received, which process owns the client, the actual file edit, and what Git retains. It reports the code, prompts, tools, hooks, configuration and fixtures the team would own across both repositories, reading `../comfy-opt` for the adapter side.

## Acceptance criteria

- A runnable harness that executes the workload for (a) and (b) offline with one command, and its trace of each turn.
- A written findings note: capability gained by each design, evidence that the next edit addresses the objection (or not), restart outcome, what the team would own across both repositories, and which proposed abstractions (options wrapper, session API) the prototype showed necessary or unnecessary.
- A recommendation for `d-conversation`, with limitations of the evidence named. The spike does not choose.

## Constraints

- No LLM calls and no live endpoint. Live runs need the lead's explicit authorization naming the endpoint and observation; none is granted here. `k-gateway` owns model measurement.
- Git commits remain the only durable experiment state. The sequential single-branch loop, the optimization-surface boundary and halt versus abandon semantics are fixed boundaries.
- A change to what the engineer observes is raised as a decision, not folded into a finding.
