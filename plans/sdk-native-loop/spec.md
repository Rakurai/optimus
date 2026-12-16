# SDK-native experiment loop: feature specification

_Approved by the lead, 2026-12-16, with one correction: Python is pinned to 3.12 or 3.13 (see Constraints)._

Source: `docs/stories/sdk-native-loop/story.md` (stub from project planning, merged in PR #41 at `ee12097`) and the route entry *SDK-native experiment loop* in `plans/roadmap.html` at the same commit. Planning input: `plans/sdk-integration/plan.html` (loop, failure and cut-over slices; its record slice was delivered as Git-recorded experiments) and the research findings in `plans/research/`. Cross-repository input: the program's boundaries and direction (local `trellis-program`, reconciled 2026-12-16), and the comfy-opt feature 5 planner's request for the evaluation result relayed by the coordinator on 2026-12-16.

## Branch and context

- Feature branch `feature/sdk-native-loop/main`, from `main` at `ee12097`. Worktree `.claude/worktrees/feature-sdk-native-loop`, created by the workflow.
- Planning directory `plans/sdk-native-loop/`. Slice plan `plans/sdk-native-loop/plan.md`; retained at completion in `docs/stories/sdk-native-loop/`. `plans/sdk-integration/` is removed at feature completion once nothing cites it.
- Slice PRs stop for the lead until the adapter contract is published (primer, slice merge policy). The feature PR merges under the primer's delegation, except that it changes a cross-repository contract, so it routes to the lead.

## Outcome

An engineer, or a program driving `clo`, runs `clo optimize` and the loop runs on the Claude Agent SDK. The loop drives the agent: each iteration opens one experimenter conversation, gives it the goal, the surface and the feedback the loop releases, and lets it edit the candidate with built-in file tools. The loop runs the deterministic Checks and the adapter's evaluation, and alone decides what is recorded, retried, abandoned or halted. Every exit is bounded and accounted for. The Role runner, `typed_call`, `clo.llm`, the Microsoft Agent Framework workflow and the direct Azure client are retired with their last callers. The feature ends by publishing optimus's local adapter contract.

## Behavior

### Evaluation result (published first)

The evaluation result an adapter returns carries:

| Field | Type | Meaning |
| --- | --- | --- |
| `aggregate_metrics` | `dict[str, float]` | Unchanged. The objective's primary metric is one key. |
| `constraints` | `dict[str, "passed" \| "failed" \| "unverified"]` | New, default empty. Named required constraints with their status. The adapter defines what each name means and how it is judged; optimus carries and honors the status. |
| `evidence_ref` | `str \| None` | New, default `None`. An opaque adapter-owned pointer to fuller evidence (for comfy-opt, its run id and run directory). Optimus records it and never reads behind it. |
| `evaluator_version` | `str \| None` | Unchanged. |
| `details` | `dict \| None` | Unchanged, adapter-private. Never forwarded to a conversation or printed by `clo` beyond today's output. |

Numbers, statuses and identifiers only: no field added to the result holds prose. The change is additive, so an adapter built against `3e068cc` still loads.

**Constraints decide eligibility before score** (approved by the lead, 2026-12-16; mechanism below is the recommendation). A result is *feasible* when every constraint is `passed`; `failed` and `unverified` both make it infeasible.

- An infeasible result is still a completed, comparable experiment: it is committed with its metrics and constraint statuses, and its outcome is `success` or `revise` as today.
- The measured parent is the most recent feasible comparable result, else the baseline. An infeasible result is not carried forward as the starting tree.
- Best and `clo apply`: only feasible experiments are candidates. A feasible experiment beats an infeasible baseline regardless of score; between two feasible results the strict-improvement rule applies. When nothing feasible improves, `clo apply` reports `no_improvement` and names the reason.
- Stop conditions (`target_score`, `no_improvement_after`) count only feasible results.
- The commit records each constraint as a `CLO-Constraint: <name>=<status>` trailer and `evidence_ref` as `CLO-Evidence`. `clo history`, `clo show` and JSON output show them; records without them parse as having no constraints.

### Run start

- `clo optimize` refuses to start, exit 1 with `CLIError` code `DIRTY_SURFACE` naming the paths, when the declared surface has uncommitted edits (settled 2026-12-16).
- `clo optimize --from <rev>` starts a new run whose starting tree is the caller's `HEAD` tree with the declared surface replaced by the surface at `<rev>`. `<rev>` is any commit, including an experiment on any run branch. Without `--from`, `<rev>` is `HEAD`. The baseline commit records `CLO-From: <sha>`.
- `clo optimize --policy <path>` takes the run's criteria (objective, stop conditions) from that file instead of `clo/policy.yaml`. The policy used is snapshotted in the baseline commit as today. Adapter-owned criteria files outside the surface come from the caller's `HEAD`.
- The baseline is measured in the run's own worktree at the starting tree, never in the shared checkout, so the recorded baseline is exactly what was measured.
- `--from` and `--policy` apply only to a new run; continuing an existing run id with either is refused (`RUN_EXISTS`).

### Reading a run in progress

- `clo history --run <run-id>` and `clo show <exp> --run <run-id>` read a named run, local or remote-tracking; without `--run` they read the latest run as today.
- While a run writes, each completed experiment appears once its commit is on the run ref and not before; a reader never sees a partial record (each record is one compare-and-swap `update-ref`, already true). A test reads the run between iterations of a scripted run.

### The iteration

1. The loop creates the candidate worktree at the run tip and opens one experimenter conversation (endpoint chosen at one point, below).
2. The opening turn carries the goal (objective and constraint names), the surface, the measured parent's released result and a released projection of prior experiments (hypothesis, outcome, metrics, constraint statuses, lesson). The conversation has no history tool.
3. The conversation edits files with built-in file tools under path-scoped permission rules: read and search inside the worktree, write only inside the surface, no shell, no network tools. It returns a structured *proposal* (hypothesis, and a stop decision) through the SDK's structured output.
4. The loop computes the candidate diff (additions and deletions included) and runs the Check stage: the framework floor (surface, syntax) and the adapter's checks. A rejection goes back as a follow-up turn in the same conversation and counts against `proposer_check_retry_cap`.
5. The loop runs `adapter.run`. Non-comparable output goes back as a repair turn, counted against `repair_attempts_cap`; exhaustion abandons (`repair_burnout`).
6. The loop runs `adapter.evaluate`, snapshots the evaluated tree and sends the released result as a final turn. The conversation returns a structured *lesson*. The loop commits the experiment and closes the conversation; the transcript is not kept.

A stop decision in step 3 ends the iteration before any edit is evaluated and stops the run with `stop_reason: agent_stop`.

### Bounds and exits

Each turn is bounded by a wall-clock deadline and an SDK turn limit, both from policy (`turn_deadline_seconds`, `turn_max_turns`, new with defaults). A turn is run so it can be interrupted mid-turn: the loop owns the client and can end it at any await point; this feature does not wire signals to it.

| Ending | Outcome | Slot |
| --- | --- | --- |
| Failed API call after the CLI's own retries (`is_error: true`), authentication failure, deadline exceeded, anything unclassified | Halt, exit 2, `halt_kind` names it | Not consumed |
| Missing or malformed structured output (proposal or lesson), including a turn that hits its turn limit without one | Abandon (`proposer_malformed` or `lesson_malformed`) | Consumed |
| Check retry or repair cap exhausted | Abandon (`proposer_check_burnout`, `repair_burnout`) | Consumed |
| Interrupted stream (`error_during_execution` without an application cancel) | Halt | Not consumed |
| Application cancel (`KeyboardInterrupt`) | Interrupt, exit 130, nothing recorded | Not consumed |

Classification reads the result's `subtype`, `is_error`, the application's own cancel state and the tree, never `subtype` alone. Optimus adds no retry on top of the CLI's. On every exit the child process is ended, the worktree removed and the caller's branch and HEAD untouched.

### Seams kept open

- **Endpoint.** One function chooses the endpoint (base URL, model, credentials source, config directory) for each conversation from the conversation's role and configuration. This release has one endpoint from policy `optimizer` settings; hosted configuration is refused.
- **Release.** Every piece of feedback a conversation receives (Check objections, runner failure description, evaluation result, history projection) passes one `release` function. In this release it forwards numbers, statuses, identifiers, Check objections and the adapter's runner-failure description, and drops `details`. The hosted feature replaces its rule, not its callers.
- **Audit.** Every model call passes one hook that records run, experiment, conversation role, endpoint name, outcome and duration, and no content. This release writes it to the run's log; it is never committed.

### Adapter contract

The published contract is the `PlatformAdapter` protocol after this feature: `scaffold_check`, `run`, `has_comparable_output`, `describe_runner_output`, `evaluate`, `check(diff, context) -> list[objection]`, and `prompt_fragment()` for platform guidance in the opening turn. `context_provider`, `proposer_precheck`/`proposer_check` (merged into `check`), `role_runner` and `post_process` are removed, along with the types they used. The contract document lives in `docs/architecture.md` (Adapters) and lists the CLI run outcome and exit statuses.

### Retirement and packaging

The workflow graph and executors, the Role runner, `typed_call`, `clo.llm`, the agents and skills layers that exist only for them, the `agent-framework-*` and Azure dependencies are removed. `claude-agent-sdk` is added, pinned to the version the research used or a newer one verified by the offline suite. The architecture, glossary (Role, Role runner, Check stage, halt, abandon) and ADRs 0001, 0003–0011 are updated; displaced ADRs are marked superseded, the rest keep their rationale.

## Acceptance criteria

1. An adapter returning constraints gets them committed, shown by `clo history`/`clo show`/JSON, and honored by measured parent, stop conditions and `clo apply` as above, including a feasible lower score beating an infeasible higher one and `unverified` treated as infeasible. An adapter returning no constraints behaves exactly as today.
2. `clo optimize` on a dirty surface exits 1 with `DIRTY_SURFACE` and records nothing. `--from` an experiment commit on another run starts a new run whose baseline tree has that surface; `--policy` changes the objective of the new run; the baseline is measured in the run's worktree.
3. `clo history --run <id>` read between two iterations of a scripted run shows exactly the completed experiments.
4. Offline, against a loopback stub gateway with synthetic credentials and external traffic denied: a scripted invoice iteration proposes, edits a surface file, receives a Check objection, corrects it, gets evaluation feedback and returns a lesson; the commit holds the evaluated tree and the hypothesis and lesson of that attempt.
5. A write outside the surface is denied by permission rules and the diff check rejects an out-of-surface change that gets through; no shell tool is available to the conversation.
6. Each row of the exits table is exercised with the stub: exit status, slot, observer delivery, worktree removed, caller HEAD unchanged, child process gone. Check caps 0 and 1 give exactly 1 and 2 attempts.
7. The stub counts forwarded requests; a model that never returns structured output is stopped by the turn limit.
8. The release and audit functions are each the only path for their data (a test fails if feedback or a model call bypasses them), and the audit record contains no content.
9. No module imports `agent_framework`, `azure`, `openai`, `clo.llm` or `clo.role_runner`; `make check` passes; `clo --help` and `clo optimize` start from a clean `uv sync`.
10. The adapter contract and CLI outcomes are documented, and the comfy-opt planner has the link (through the coordinator).

The value spike (roadmap) is a decision point after acceptance, not an acceptance gate; its live run needs the lead's separate authorization.

## Decisions (recommended; approve or revise each)

| Decision | Recommended | Why |
| --- | --- | --- |
| Conversation shape | One conversation per iteration; feedback as follow-up turns; fresh conversation after interrupt | Held a standing constraint and repaired from feedback in the live trial; no repair history to assemble |
| History access | Released projection in the opening turn, no history tool | Smallest code, and it goes through the release point; a tool can come later |
| Hook denial | Permission-rule denial is in-turn feedback and does not count against the Check cap; the turn limit bounds it | Denial leaves nothing on disk; a cap of 0 would otherwise burn on one denial |
| Surface enforcement | Path-scoped allow/deny rules, no shell, then the diff check; no reliance on a hook | A hook fails open; rules held in the research cases |
| Halt versus abandon | The exits table above | Follows the failure findings; nothing is classified by `subtype` alone |
| Constraint mechanism | Eligibility before score, as above | Implements the lead's approval without optimus interpreting the adapter's checks |
| Run-start criteria | `--from <rev>` replaces only the surface; `--policy` gives the objective; baseline measured in the run's worktree | Generic for any caller; also removes the shared-checkout baseline that blocks concurrent runs |
| Roles | No planner, success or failure evaluator, critic or lesson writer; the one conversation proposes and writes the lesson | Roadmap: add a role only for a job evidence shows |

## Constraints

- Optimus names no consumer in code, contracts or docs.
- No reliance on the shared checkout's HEAD or on one run per repository in new code.
- Tests make no LLM calls; SDK tests use a loopback stub gateway and the real CLI only where the offline suite can run it, otherwise a fake client at the SDK boundary.
- Live runs, including the value spike, need the lead's per-run authorization.
- Python is 3.12 or 3.13 (`requires-python = ">=3.12,<3.14"`, `.python-version` 3.12 to match CI). The research ran on 3.15.2, which `uv` chose under the open-ended bound; pydantic does not build there, so research results are not evidence about the interpreter.

## Not in this feature

Cancellation and signal handling, concurrent runs, pause and resume, hosted reasoning and its release rule, and any role the evidence has not shown a job for.
