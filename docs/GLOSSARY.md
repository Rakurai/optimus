# CONTEXT

Glossary of canonical terms used across `clo` (the Closed-Loop Plugin Optimizer). Use these terms exactly; prefer them over synonyms in code, comments, ADRs, and PRDs.

## The iteration

**Experimenter conversation.** The one model conversation an iteration opens. It proposes a hypothesis, edits the candidate with built-in file tools, receives the loop's feedback as follow-up turns, and returns a lesson once the result is evaluated. The loop drives it and alone decides what is recorded, retried, abandoned or halted. The transcript is not kept.

**Role (retired).** The term named an LLM-mediated workflow stage with a typed output, in the planner, proposer, success evaluator and failure evaluator arrangement. The loop has no Roles: the experimenter conversation proposes and writes the lesson, and no other model stage exists. Do not use "Role" for the conversation or for any adapter hook. A job gets a stage of its own only where evidence shows the one conversation cannot do it. Routing and enrichment sub-categories, the per-Role burnout policy, and the planner's research context are retired with it; the planner's cross-iteration recall is replaced by the released projection of prior experiments in the opening turn.

**Role runner (retired).** The seam that produced a parsed value from instructions, a dynamic prompt and a skill set. It no longer exists. The endpoint seam chooses where a conversation goes; the loop calls the Claude Agent SDK directly. Adapters no longer supply a runner.

**Opening turn.** The first message of a conversation. It carries the goal, the surface, the measured parent's released result, and a released projection of prior experiments (hypothesis, outcome, metrics, constraint statuses, lesson), plus the adapter's `prompt_fragment`. The conversation has no history tool.

**Proposal.** The structured reply that ends the first turn: a hypothesis, or a stop decision. A stop decision ends the iteration before any edit is evaluated and stops the run with `stop_reason: agent_stop`.

**Lesson.** The structured reply to the final turn, written after the loop sends the released evaluation result. It is committed with the experiment.

**Release.** The one function every piece of feedback a conversation receives passes through: Check objections, the runner failure description, the evaluation result and the history projection. It decides what the conversation may see. The adapter's `details` never pass it.

**Audit.** The one hook every model call passes through. It records run, experiment, conversation role, endpoint name, outcome and duration, and never content. It is written to the run's log and is never committed.

**Endpoint.** The one function that chooses a conversation's base URL, model, credentials source and configuration directory from the conversation's role and configuration.

**Check stage.** The loop's inspection of the candidate diff after each turn that edits the candidate. It runs the framework floor (surface compliance and syntax; non-suppressible) and then the adapter's `check`. It returns acceptance or a list of objections. A rejection goes back through the release function as a follow-up turn in the same conversation. It is distinct from `clo scaffold-check`, the adapter's static plugin-scaffold check.

**Check retry.** A follow-up turn after the Check stage rejected the candidate, carrying the objections. Budget: `policy.stop_conditions.proposer_check_retry_cap`. Exhaustion abandons the iteration with reason `proposer_check_burnout`. A permission-rule denial of a tool call is in-turn feedback and does not count against the cap.

**Repair turn.** A follow-up turn after `adapter.run` produced no comparable output, carrying the adapter's runner-failure description. Budget: `repair_attempts_cap`. Exhaustion abandons the iteration with reason `repair_burnout`.

**Turn bound.** Each turn has a wall-clock deadline (`turn_deadline_seconds`) and an SDK turn limit (`turn_max_turns`), both from policy.

**Terminal.** An iteration ends in exactly one of three terminal message types: `SuccessEvalOutput`, `FailureEvalOutput` (with `repair_target == "revise"`, which the loop no longer produces and history may still contain) or `AbandonSignal`. The run loop pattern-matches on the terminal to build the `ExperimentRecord` and commit.

**Halt.** A classified ending that stops the run: exit 2 with a structured stderr payload on `RunResult.halt`, nothing recorded for the attempt, and no abandoned slot consumed. A halt carries a halt kind. A raising iteration observer also halts the run (observer halt). Halt is distinct from abandon and from interrupt.

**Halt kind.** What ended a conversation turn without a valid structured reply, when the ending is not a malformed reply: `api_error` (a failed API call after the CLI's own retries), `authentication_failed`, `deadline_exceeded`, `interrupted_stream` (the stream ended in error without an application cancel) and `unclassified`. Classification reads the result's `subtype`, `is_error`, the application's own cancel state and the tree, never `subtype` alone. Optimus adds no retry on top of the CLI's.

**Abandon.** The iteration is recorded as `CLO-Outcome: abandoned`, its marker commit is written, the chain continues and the slot counts against `max_abandoned_iterations`. The loop abandons when the iteration cannot produce a comparable experiment by its own caps or replies, never for an infrastructure failure.

**Abandon reason.** Why an iteration was abandoned. Current reasons: `proposer_malformed` and `lesson_malformed` (a missing or malformed structured reply, including a turn that reaches its turn limit or the CLI's structured-output retry limit without one), `proposer_check_burnout` and `repair_burnout`. Markers committed by earlier releases may carry `planner_malformed`, `success_evaluator_malformed` or `failure_evaluator_malformed`; they keep parsing.

**Interrupt.** The engineer stops a running `clo optimize` (Ctrl-C). It is neither a halt nor an abandon: exit 130, no `RunResult` is produced, nothing is committed for the attempt, and the slot is not consumed. The attempt's worktree and output are discarded and a restart with the same run id continues from the last completed experiment. On every exit the conversation's child process is ended and the worktree removed.

## Experiment record

**Evaluated tree.** The declared-surface snapshot the adapter scored, taken right after `adapter.evaluate`. A success experiment's commit holds exactly this surface.

**Measured parent.** The most recent feasible `success` experiment, or the baseline when none exists. Its tree is the next iteration's starting tree and its score is the next `primary_before`. A comparable regression and a `0.0` score are both carried forward; an infeasible result is not.

**Constraint.** A named required condition an adapter reports with an evaluation, as a status of `passed`, `failed` or `unverified`. The adapter defines what a name means and how it is judged; `clo` carries and honors the status and never interprets the condition. A name is a non-empty token of letters, digits, `_`, `.` and `-`. This is distinct from the deprecated policy `constraints` field and from `SurfaceConstraints`, which restrict what the proposer may edit and say nothing about evaluation results.

**Feasible.** A result, experiment or baseline is feasible when every constraint is `passed`, and when it has no constraints. `failed` and `unverified` are both infeasible. Constraints decide eligibility before score: an infeasible experiment is still a completed, comparable experiment that is committed with its metrics, but it is never a measured parent, a candidate for best or for `clo apply`, or progress toward a stop condition, whatever its score.

**Evidence reference.** `evidence_ref`: an opaque, adapter-owned, single-line pointer to fuller evidence for an evaluation. `clo` records and shows it and never reads behind it.

**Baseline record.** The first commit on a run branch, carrying `CLO-Baseline: measured`, the baseline's primary score and its metrics block. It is not an experiment and is never a candidate for best among experiments. A run branch without one is legacy.

**Marker commit.** The empty commit for a revise or abandoned iteration. It has its parent's tree, so the starting surface and score are unchanged.

**Abandon stage.** Where an abandoned iteration stopped: `plan`, `propose`, `check` (the Check stage), `evaluate_success`, `evaluate_failure` or `repair`. It is determined by the abandon reason, so it is derived, not stored. Under the experimenter conversation only `propose`, `check`, `evaluate_success` (the lesson turn) and `repair` occur; `plan` and `evaluate_failure` appear only on markers from earlier releases.

**Released diagnostic.** What an abandoned marker records and the CLI shows: the experiment, the abandon stage, the reason, the measured parent (commit and score) and counts. It holds no rejected edit, objection text, model output or diagnosis. The payload that exists in memory during the iteration is reduced to it before it reaches a commit, an `ExperimentRecord` or CLI output.

## Retired terms

These terms described the Microsoft Agent Framework arrangement and no longer name anything in the loop. They are listed so they are not reintroduced.

- **Skill spec, Harness alias, Optimus-executed and Harness-executed skill, Framework Shape-2 trust posture.** The loop exposes no skills. The conversation uses the SDK's built-in file tools under path-scoped permission rules: read and search inside the worktree, write only inside the surface, no shell, no network tools. The diff check in the Check stage is the second line of enforcement; the per-iteration worktree bounds the blast radius.
- **Instructions vs dynamic prompt, Chain-start lifecycle, Runner context.** Concepts of the Role runner seam.
- **Role loop, Role-internal vs workflow-external burnout, Schema retry, Transient halt, Role halt.** The state machine and failure categories of the Role arrangement. The exits are the halt kinds and abandon reasons above.
- **Planner research context, `prior_terminal`.** Recall now arrives as the released projection of prior experiments in the opening turn. `IterationInput.prior_terminal` carries the previous iteration's terminal into the observer's `IterationContext` only; the conversation does not read it.

## Reserved terminology (meta-layer)

These terms are reserved for the planned meta-layer (multi-branch exploration, Knowledge Graph, causal evidence model) that will sit above optimus. v1 does not use them; they are documented here so optimus vocabulary does not drift onto them and force a rename when the meta-layer lands (issue #55). Prefer the established optimus term in the left column's "distinct from" note.

- **`memory` / `knowledge`** — the future Knowledge Graph. Optimus has no "memory": the conversation learns of prior experiments only from the released projection in its opening turn, and the framework keeps no cross-iteration side-channel (ADR-0013). Do not reintroduce "memory" as an optimus concept.
- **`verdict`** — the KG's scientific judgment about a finding. Distinct from optimus **`outcome`** (`success` / `revise` / `abandoned`), which is a per-iteration commit fact, not a judgment.
- **`observation`** — an immutable finding recorded in the KG. Distinct from optimus's per-iteration `ExperimentRecord`.
- **`exploration vector` / `hypothesis family` / `research program`** — meta-layer branch concepts spanning multiple optimus runs. Optimus reasons about a single branch (a single `run_id`).
- **`promotion`** — the meta-layer's decision-value "best" across branches. Distinct from optimus's `derive_best_experiment`, which is a read-time query over one branch's history (there is no mutable promotion state in optimus — see Non-Goals).
- **`delegated`** — KG write-authority. Distinct from optimus's data-confidentiality `trusted` posture, which is unaffected by this reservation.
