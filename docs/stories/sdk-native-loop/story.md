# SDK-native experiment loop

## Outcome

An engineer, or a program driving `clo`, runs `clo optimize` on a plugin and the loop runs on the Claude Agent SDK, with every exit bounded and accounted for. The loop drives the agent and the agent does not drive the loop. Each iteration gives one experimenter conversation the goal, the surface and the feedback the loop chooses to release. The conversation edits the candidate with built-in file tools, the loop runs the deterministic Checks and the adapter's evaluation, and the loop alone decides what is recorded, retried, abandoned or halted. Turns are bounded by deadline and turn limit. The Role runner, `typed_call`, `clo.llm`, the Microsoft Agent Framework workflow and the direct Azure client are retired with their last callers.

The run refuses to start on a surface with uncommitted edits. A run can start from any recorded revision of the surface with the criteria the caller gives, not only from the current head. A run's experiment records can be read through `clo` while it continues, and each completed experiment is visible once recorded. Turns are structured so a later feature can interrupt them. New code adds no reliance on the shared checkout's HEAD or on one run per repository.

## Behavior

**Evaluation result.** An adapter's evaluation result carries `constraints`, a mapping from constraint name to `passed`, `failed` or `unverified` that defaults to empty, and `evidence_ref`, an opaque adapter-owned pointer to fuller evidence that defaults to `None`. Numbers, statuses and identifiers only, so no added field holds prose. The adapter's private `details` is never forwarded to a conversation or printed beyond existing output. The change is additive, so an adapter that returns neither behaves exactly as before.

**Constraints decide eligibility before score.** A result is feasible when every constraint is `passed`. `failed` and `unverified` both make it infeasible. An infeasible result is still a completed, comparable experiment and is committed with its metrics and statuses, but it is never carried forward as the starting tree. The measured parent is the most recent feasible comparable result, else the baseline. Only feasible experiments are candidates for best and for `clo apply`, and a feasible experiment beats an infeasible baseline whatever its score. Between feasible results the strict-improvement rule applies. Stop conditions count only feasible results. The commit records each constraint and the evidence reference, and `clo history`, `clo show` and JSON output show them.

**Run start.** `clo optimize` refuses to start with `DIRTY_SURFACE` when the declared surface has uncommitted edits. `--from <rev>` starts a new run from the caller's `HEAD` tree with the declared surface replaced by the surface at `<rev>`, any commit including an experiment on another run branch. `--policy <path>` takes the new run's objective and stop conditions from that file. The baseline is measured in the run's own worktree at the starting tree and never in the shared checkout. `--from` and `--policy` apply only to a new run, and continuing an existing run id with either is refused.

**Reading a run in progress.** `clo history --run <run-id>` and `clo show <exp> --run <run-id>` read a named run, local or remote-tracking, and read the latest run without `--run`. Each completed experiment appears once its commit is on the run ref and never as a partial record.

**The iteration.** The loop opens one experimenter conversation on a candidate worktree. The opening turn carries the goal, the surface, the measured parent's released result and a released projection of prior experiments, and the conversation has no history tool. The conversation edits files under path-scoped permission rules that allow reads inside the worktree and writes only inside the surface, with no shell and no network tools, and returns a structured proposal. The loop runs the Check stage, which is the framework floor and then the adapter's checks, and sends a rejection back as a follow-up turn counted against the Check retry cap. The loop runs the adapter and sends non-comparable output back as a repair turn counted against the repair cap. It evaluates, snapshots the evaluated tree and sends the released result as a final turn, and the conversation returns a structured lesson. The loop commits the experiment and closes the conversation without keeping the transcript. A stop decision ends the iteration before any edit is evaluated and stops the run with `stop_reason: agent_stop`.

**Bounds and exits.** Each turn is bounded by a wall-clock deadline and an SDK turn limit, both from policy. A failed API call after the CLI's own retries, an authentication failure, an exceeded deadline, an interrupted stream and any unclassified ending halt the run with exit 2 and no slot consumed. A missing or malformed structured reply, including a turn that reaches its limit without one, abandons the iteration and consumes a slot. An exhausted Check or repair cap abandons the iteration and consumes a slot. An application cancel exits 130, records nothing and consumes no slot. Classification reads the result's `subtype`, `is_error`, the application's own cancel state and the tree, never `subtype` alone. On every exit the child process is ended, the worktree is removed and the caller's branch and HEAD are untouched.

## Integration boundary

The feature publishes optimus's local adapter contract, which optimus owns and which any platform adapter builds on without optimus knowing its consumers. The contract covers execution, evaluation, Checks and the run's outcome, with one endpoint. It also publishes the CLI's run outcome and exit status. The shape of the evaluation result is fixed early in feature planning and published before the loop is finished, so adapter work can proceed against it in parallel. Three seams stay open so the hosted feature extends the contract instead of replacing it.

- Endpoint choice is per conversation and made in one place.
- Feedback to a conversation passes through one point where an approved-facts release rule can later sit, and no free-text evaluator prose is forwarded that could not later be restricted.
- Every model call passes one audit hook that records role or conversation, endpoint and outcome, and no content.

## Acceptance criteria

1. An adapter returning constraints gets them committed, shown by `clo history`, `clo show` and JSON output, and honored by the measured parent, stop conditions and `clo apply`. That includes a feasible lower score beating an infeasible higher one and `unverified` treated as infeasible. An adapter returning no constraints behaves exactly as before.
2. `clo optimize` on a dirty surface exits 1 with `DIRTY_SURFACE` and records nothing. `--from` an experiment commit on another run starts a new run whose baseline tree has that surface. `--policy` changes the objective of the new run. The baseline is measured in the run's worktree.
3. `clo history --run <id>` read between two iterations of a scripted run shows exactly the completed experiments.
4. Offline, against a loopback stub gateway with synthetic credentials and external traffic denied, a scripted invoice iteration proposes, edits a surface file, receives a Check objection, corrects it, gets evaluation feedback and returns a lesson. The commit holds the evaluated tree and the hypothesis and lesson of that attempt.
5. A write outside the surface is denied by permission rules, and the diff check rejects an out-of-surface change that gets through. No shell tool is available to the conversation.
6. Each ending under Bounds and exits is exercised with the stub for exit status, slot, observer delivery, worktree removed, caller HEAD unchanged and child process gone. Check caps 0 and 1 give exactly 1 and 2 attempts.
7. The stub counts forwarded requests, and a model that never returns structured output is stopped by the turn limit.
8. The release and audit functions are each the only path for their data, so a test fails if feedback or a model call bypasses them, and the audit record contains no content.
9. No module imports `agent_framework`, `azure`, `openai`, `clo.llm` or `clo.role_runner`. `make check` passes, and `clo --help` and `clo optimize` start from a clean `uv sync`.
10. The adapter contract and CLI outcomes are documented, and the consumer's planner has the link through the cross-repository coordinator.

The value spike on the roadmap is a decision point after acceptance and not an acceptance gate. Its live run needs the lead's separate authorization.

## Constraints

- Optimus names no consumer in code, contracts or docs.
- New code does not rely on the shared checkout's HEAD or on one run per repository.
- Tests make no LLM calls. SDK tests use a loopback stub gateway and the real CLI where the offline suite can run it, otherwise a fake client at the SDK boundary.
- Live runs, including the value spike, need the lead's per-run authorization.
- Python is 3.12 or 3.13 (`requires-python = ">=3.12,<3.14"`).

## Not in this feature

Cancellation and signal handling (the run cancellation feature), concurrent runs, pause and resume, hosted reasoning and its release rule, and any planner, critic, lesson writer or scrubber that the evidence has not shown a job for.
