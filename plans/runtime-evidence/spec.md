# Structured output bounds and the working gateway: feature specification

Feature kind: research. The feature delivers findings, not product behavior. No `story.md` is kept; the project roadmap entry `k-runtime-evidence` in `plans/roadmap.html` is the source, taken from `main` at `7f8fa55` on 2026-12-15 and approved by the lead in feature planning the same day.

## Branch and context

- Feature branch: `feature/runtime-evidence/main`, from `main` at `7f8fa55`. Worktree: `.claude/worktrees/feature-runtime-evidence`, created by the workflow.
- Planning directory: `plans/runtime-evidence/`. Slice plan: `plans/runtime-evidence/plan.html`. At feature completion the plan is archived to `docs/stories/runtime-evidence/` and the planning directory removed.
- Findings and the harness live in `plans/runtime-evidence/spike-results/`. Nothing is written under `src/` or `tests/`, and Optimus `pyproject.toml` and lockfile are untouched.
- The spike harness is an isolated `uv` project pinning `claude-agent-sdk==0.1.48` (bundled CLI 2.1.71, as in the earlier research features). It reuses the stub gateway, script policy, fault injection and real-CLI runner from `plans/conversation/spike-results/` and `plans/research/` (trust-failure) on `main`.

## Questions

1. What bounds a turn that must return a typed result, and does a turn whose edit already leaves a diff need structured output at all?
2. (Tentative, after 1.) Starting from one ongoing conversation for work that shares an endpoint and a confidentiality boundary, can the intended model retain a standing constraint, use approved evaluation feedback to repair the actual file, and write a useful lesson from the evidence it received?

## Why it is next

A model that never called the structured-output tool made the pinned CLI send 2,331 requests in 21 seconds with no bound observed, because the earlier harness stopped it. The bound is learned offline before any live run. The second question is the first evidence about real models, since every finding so far rests on scripted stubs.

## Findings rule

Findings state what was observed and the limits of the evidence. They make no recommendation and choose nothing among options; choices belong to planning (roadmap ground rule). A finding says what was observed, which options the evidence rules out and which it leaves open.

## Route

1. **Spike A, bound the structured-output loop (published first).** Offline. Informs which Role turns use structured output, the request and budget ceilings and `d-halt-abandon`.
2. **Spike B, measure the working gateway (tentative).** Not published until spike A's findings arrive and the lead supplies both the release rule for what a hosted conversation may be told (`d-endpoint`) and authorization for each live run, naming the endpoint and the observation. The roadmap's starting answer for the feedback contract is not a decision. Its scope is the roadmap entry's observation, recorded in `plans/runtime-evidence/plan.html` and refined when it is published.

## Spike A scope

Three scripted cases against the real CLI and the stub gateway: a valid structured result, a model that omits the structured-output tool, and malformed output after a permitted edit.

- A hard request ceiling on the stub itself, so the run shows whether the CLI has a bound of its own. The earlier run was stopped by the harness before any bound appeared.
- The smallest SDK controls that could bound each case, such as a turn limit and a budget limit, each tried per case.
- Per case and control: request count, terminal result with `subtype`, `is_error` and the `error` field, the final worktree, and whether the CLI child exits. Interrupted turns and failed API calls are kept in separate rows, because the trust-failure findings showed they differ.
- For each Role turn that returns a typed result, what the tree and tool results show in the scripted case and what only a typed result could supply. Whether the turn then needs structured output is a design choice, not a finding. The Role turns are listed from `src/` and `docs/architecture.md`.
- For each bounded failure, what the current Optimus halt versus abandon mapping would do, marked as read from source (`docs/architecture.md`, `src/`). No mapping is proposed; `d-halt-abandon` is open.
- SDK and bundled CLI versions recorded in the findings.

## Acceptance criteria

- A runnable harness that executes the three cases offline with one command, with its per-case trace.
- A findings note with the per-case, per-control measurements above, the Role-turn table, and the current-mapping table marked as read from source. It names the limits of the evidence (scripted stub, one CLI version, one machine) and does not recommend.
- The note states whether the CLI has a bound of its own under the stub ceiling, with the observed request count and elapsed time.

## Constraints

- No LLM calls and no live endpoint in spike A. Live runs need the lead's explicit authorization naming the endpoint and observation; none is granted here.
- Git commits remain the only durable experiment state. The sequential single-branch loop, the optimization-surface boundary and halt versus abandon semantics are fixed boundaries.
- A change to what the engineer observes is raised as a decision, not folded into a finding.
- The worktree and the stub ceiling must prevent a runaway CLI child from outliving the harness; the harness stops only processes it started.

## Deferred

- Spike B scope and live authorization, until spike A's findings arrive. Consequence: the feature cannot complete without them. Revisit when spike A is merged.
