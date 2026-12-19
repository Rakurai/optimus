# CONTEXT

Glossary of canonical terms used across `clo` (the Closed-Loop Plugin Optimizer). Use these terms exactly; prefer them over synonyms in code, comments, ADRs, and PRDs.

## Named-branch runs

**Branch.** An existing local branch the operator names with `--branch`. Optimus adds commits to it and never switches one. Only `clo start` creates a branch, and only `clo integrate` deletes one.

**Try.** One pass through build, check, render, repair, evaluate and commit, in one experimenter conversation on a worktree at the branch tip. A try ends in a commit (measured, unscored or abandoned) or in nothing.

**Change.** A single try made with an instruction. It commits one child of the tip, or ends `change_abandoned` with no commit.

**Experiment.** The tries made without an instruction under one goal. Its history is the unbroken run of try commits at the branch tip whose `CLO-Goal` equals the current one, so it continues after a restart. A changed goal or policy, or a change in between, starts a new experiment. With `--experiment` its first try follows an instruction: a `clo-change:` commit that also carries `CLO-Goal`, so it belongs to the history; the instruction applies until the history holds a try that was not abandoned.

**Goal.** What an experiment optimizes: the policy and every file supplied with `--file`. `CLO-Goal` is a short hash over their bytes.

**Card.** The recorded try on the branch: one commit with its trailers. The conversation sees the latest 10 cards, whatever made them.

**Integrate.** `clo integrate` squashes an approved branch into a target as one `clo-integrate:` commit, then deletes the branch. The commit has the target's tip as its only parent and the branch tip's tree, and carries the record of the branch's latest result card with output, so it reads as a card. The operator's message is its `Hypothesis:`.

**Start.** `clo start` creates the repository of an empty project with one setup commit on `main` that holds only the platform's manifest. The setup commit is not a card.

## The iteration

The terms below describe the loop that makes a try.

**Experimenter conversation.** The one model conversation an iteration opens. It proposes a hypothesis, edits the candidate with built-in file tools, receives the loop's feedback as follow-up turns, and returns a lesson once the result is evaluated. The loop drives it and alone decides what is recorded, retried, abandoned or halted. The transcript is not kept.

**Opening turn.** The first message of a conversation. It carries the task (an instruction, or the objective), the surface, and a released projection of the latest 10 cards (idea, outcome, failure reason and stage, metrics, constraint statuses, lesson, a bounded diff and, for a try made in this process, the evaluator's feedback), plus the adapter's `prompt_fragment`. The conversation has no history tool.

**Proposal.** The structured reply that ends the first turn: a hypothesis, or a stop decision. A stop decision ends the iteration before any edit is evaluated and stops the run with `stop_reason: agent_stop`.

**Lesson.** The structured reply to the final turn, written after the loop sends the released evaluation result. It is committed with the try. A failed or missing evaluation turn commits the try with no lesson.

**Release.** The one function every piece of feedback a conversation receives passes through: Check objections, the runner failure description, the evaluation result and the history projection. It decides what the conversation may see. The adapter's `details` never pass it.

**Audit.** The one hook every model call passes through. It records run, experiment, endpoint name, outcome and duration, and never content. It is written to the run's log and is never committed.

**Endpoint.** The one function that chooses a conversation's base URL, model and credential from the policy's `optimizer` settings.

**Check stage.** The loop's inspection of the candidate diff after each turn that edits the candidate. It runs the framework floor (surface compliance and syntax; non-suppressible) and then the adapter's `check`. It returns acceptance or a list of objections. A rejection goes back through the release function as a follow-up turn in the same conversation. It is distinct from `clo scaffold-check`, the adapter's static plugin-scaffold check.

**Check retry.** A follow-up turn after the Check stage rejected the candidate, carrying the objections. Budget: `policy.stop_conditions.check_retry_cap`. Exhaustion abandons the iteration with reason `check_burnout`. A permission-rule denial of a tool call is in-turn feedback and does not count against the cap.

**Repair turn.** A follow-up turn after `adapter.run` produced no comparable output, carrying the adapter's runner-failure description. Budget: `repair_attempts_cap`. Exhaustion abandons the iteration with reason `repair_burnout`.

**Turn bound.** Each turn has a wall-clock deadline (`turn_deadline_seconds`) and an SDK turn limit (`turn_max_turns`), both from policy.

**Terminal.** An iteration ends in exactly one of two terminal types: `SuccessEvalOutput` or `AbandonSignal`. (A conversation's stop decision ends the run and is not a terminal.) The run loop builds the `ExperimentRecord` and commits from the terminal. A result with no usable primary is still a `SuccessEvalOutput`, committed as `unscored`.

**Halt.** A classified ending that stops the run: the loop returns a typed `RunResult.halt`, and the CLI reports it as an error on stderr at exit 2 without printing the `RunResult`. Nothing is committed for an attempt without usable output; once output exists the try is committed first (a broken evaluator or a failed disconnect still leaves its try as a commit). No abandoned slot is consumed. A halt carries a halt kind. Halt is distinct from abandon and from interrupt.

**Halt kind.** What ended a conversation turn without a valid structured reply, when the ending is not a malformed reply: `api_error` (a failed API call after the CLI's own retries), `authentication_failed`, `deadline_exceeded`, `interrupted_stream` (the stream ended in error without an application cancel) and `unclassified`. Classification reads the result's `subtype`, `is_error`, the application's own cancel state and the tree, never `subtype` alone. Optimus adds no retry on top of the CLI's.

**Abandon.** In an experiment the try is recorded as `CLO-Outcome: abandoned`, its marker commit is written, the loop continues and the slot counts against `max_abandoned_iterations`. In a change there is no marker: the command ends `change_abandoned` with no commit. The loop abandons when the try cannot produce output by its own caps or replies, never for an infrastructure failure, an interrupt or a missing score.

**Abandon reason.** Why an iteration was abandoned. Current reasons: `proposal_malformed` (a missing or malformed structured reply, including a turn that reaches its turn limit or the CLI's structured-output retry limit without one), `check_burnout` and `repair_burnout`. A marker with any other reason is read as recorded.

**Interrupt.** The engineer stops a running `clo optimize` with Ctrl-C. The command exits 130 without a `RunResult`, a commit for the interrupted try or a consumed slot. It ends the conversation's child process, removes the worktree and deletes the try's output. The same command can be run again.

## Try records

**Surface tree.** The snapshot of the declared surface and the supplied files taken after the Check stage passes, immediately before each `adapter.run`. A try's commit holds exactly this tree on top of the tip, so a change made during run, evaluation or the lesson turn is never recorded.

**Constraint.** A named required condition an adapter reports with an evaluation, as a status of `passed`, `failed` or `unverified`. The adapter defines what a name means and how it is judged; `clo` carries and honors the status and never interprets the condition. A name is a non-empty token of letters, digits, `_`, `.` and `-`. This is distinct from `SurfaceConstraints`, which restrict what the conversation may edit and say nothing about evaluation results.

**Measured.** The outcome of a try whose evaluation had a usable primary score, whether the score improved, stayed the same, regressed or is zero, and whether or not the result is eligible.

**Unscored.** The outcome of a try whose output exists but has no usable primary score (missing, malformed, nonfinite or unjudged). It keeps the edit, `CLO-Output-Dir` and any evidence, is never eligible and never best, and counts as an iteration and as a stall.

**Eligible.** A result or try is eligible when every constraint is `passed`, and when it has no constraints. `failed` and `unverified` are both ineligible (infeasible). Constraints decide eligibility before score: an ineligible try is still a measured try that is committed with its metrics and shown by `clo history` and `clo show`, but it is never a candidate for best or progress toward a stop condition, whatever its score.

**Evidence reference.** `evidence_ref`: an opaque, adapter-owned, single-line pointer to fuller evidence for an evaluation. `clo` records and shows it and never reads behind it; it only reports whether a relative reference exists in the checkout (evidence availability), which never changes a score.

**Evaluator feedback.** `EvaluationResult.feedback`: the evaluator's written note for the conversation. It reaches the conversation only, bounded to 4000 characters, and no commit holds it.

**Marker commit.** The empty commit for an abandoned try in an experiment. It has its parent's tree, so the branch's surface is unchanged.

**Abandon stage.** Where an abandoned try stopped: `propose`, `check` (the Check stage) or `repair`. It is recorded in `CLO-Stage`.

**Abandoned marker.** What an abandoned try records and the CLI shows: the hypothesis, the abandon reason and stage, and the number of attempts that ran out. It holds no rejected edit, objection text, model output or diagnosis.
