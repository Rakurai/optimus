# Glossary

Canonical terms used across `clo` (the Closed-Loop Plugin Optimizer). Use these terms exactly and prefer them over synonyms in code, comments, ADRs and plans.

## The iteration

**Experimenter conversation.** The one model conversation an iteration opens. It proposes a hypothesis, edits the candidate with built-in file tools, receives the loop's feedback as follow-up turns and returns a lesson. The loop drives it and alone decides what is recorded, retried, abandoned or halted. The transcript is not kept.

**Opening turn.** The first message of a conversation. It carries the goal, the surface, the measured parent's released result, a released projection of prior experiments and the adapter's `prompt_fragment`. The conversation has no history tool.

**Proposal.** The structured reply that ends the first turn, either a hypothesis or a stop decision. A stop decision ends the iteration before any edit is evaluated and stops the run.

**Lesson.** The structured reply to the final turn, written after the loop sends the released evaluation result. It is committed with the experiment.

**Release.** The one function every piece of feedback a conversation receives passes through. It decides what the conversation may see. Check objections, the runner failure description, the evaluation result and the history projection all pass it. The adapter's `details` never do.

**Audit.** The one hook every conversation turn passes through. It appends a content-free record of the turn's identifiers, outcome and duration. The record belongs to the run's output and is never committed.

**Endpoint.** The one function that chooses a conversation's base URL, model and credential from the conversation's role and the policy's `optimizer` settings.

**Check stage.** The loop's inspection of the candidate diff after each turn that edits the candidate. It runs the framework floor, which the adapter cannot suppress, and then the adapter's `check`. It returns acceptance or a list of objections, and a rejection goes back through release as a follow-up turn in the same conversation. It is distinct from `clo scaffold-check`, the adapter's static plugin-scaffold check.

**Check retry.** A follow-up turn that carries the Check stage's objections. Retries are bounded by `proposer_check_retry_cap`, and a denied tool call is not one.

**Repair turn.** A follow-up turn that carries the adapter's runner-failure description after `adapter.run` produced no comparable output. Repair turns are bounded by `repair_attempts_cap`.

**Turn bound.** The wall-clock deadline (`turn_deadline_seconds`) and the SDK turn limit (`turn_max_turns`) that policy sets for every turn.

**Terminal.** The typed message that ends an iteration. `SuccessEvalOutput` becomes a recorded experiment and `AbandonSignal` becomes an abandoned marker. `FailureEvalOutput` (outcome `revise`) is reader vocabulary for records already in history, and the loop never produces it.

**Halt.** A classified infrastructure ending that stops the run with a structured error and the typed `RunResult.halt`. Nothing is recorded for the attempt. A raising iteration observer also halts the run (observer halt). A halt is distinct from an abandon and from an interrupt.

**Halt kind.** The name of what ended a turn when the ending is neither a valid reply nor a malformed one. Classification reads the result's `subtype`, `is_error`, the assistant message's error and the application's own cancel state, never `subtype` alone.

**Abandon.** An iteration that cannot produce a comparable experiment by its own caps or replies. It is recorded as a marker commit with `CLO-Outcome: abandoned`, and the run continues. Infrastructure failure never abandons.

**Abandon reason.** Why an iteration was abandoned, written as the `CLO-Abandoned` trailer. Reasons from the earlier workflow-graph loop remain readable.

**Abandon stage.** Where an abandoned iteration stopped. It is derived from the reason and never stored.

**Interrupt.** The engineer stops a running `clo optimize` with Ctrl-C. It is neither a halt nor an abandon. The attempt is discarded and a restart with the same run id continues from the last completed experiment.

## Experiment record

**Experiment.** One commit on a run branch with an outcome of `success`, `revise` or `abandoned`. `revise` is reader vocabulary for earlier records.

**Evaluated tree.** The declared-surface snapshot the adapter scored, taken right after `adapter.evaluate`. A success experiment's commit holds exactly this surface.

**Measured parent.** The experiment, or the baseline, whose tree and score the next iteration starts from. It is the most recent feasible `success`, else the baseline.

**Constraint.** A named required condition an adapter reports with an evaluation. The adapter defines what a name means and how it is judged, and `clo` carries the status without interpreting the condition. A constraint is distinct from the deprecated policy `constraints` field and from `SurfaceConstraints`, which restrict what the conversation may edit and say nothing about evaluation results.

**Feasible.** A result, experiment or baseline is feasible when every constraint it reports passed, or when it reports none. An infeasible experiment is still a completed, comparable experiment, but it is ineligible wherever a score decides something, whatever its score.

**Evidence reference.** `evidence_ref`, an opaque, adapter-owned, single-line pointer to fuller evidence for an evaluation. `clo` records and shows it and never reads behind it.

**Baseline record.** The first commit on a run branch. It carries `CLO-Baseline: measured`, the baseline's primary score and its metrics block. It is not an experiment and is never a candidate for best. A run branch without one is legacy.

**Marker commit.** The empty commit written for an abandoned iteration (and for a `revise` experiment in history). It has its parent's tree, so the starting surface and score are unchanged.

**Released diagnostic.** What an abandoned marker records and the CLI shows. It holds the experiment, the abandon stage, the reason, the measured parent (commit and score) and counts. It holds no rejected edit, objection text, model output or diagnosis.

## Retired terms

These terms named the earlier workflow-graph arrangement. They name nothing in the loop and are listed so they are not reintroduced.

- **Role, Role runner, Role loop.** The earlier LLM-mediated stage with a typed output (planner, proposer, success evaluator, failure evaluator), the seam that ran it, and its retry state machine. The experimenter conversation replaces them, and no adapter hook supplies a runner.
- **Skill spec, Harness alias, Optimus-executed and Harness-executed skill.** The loop exposes no skills. The conversation uses the SDK's built-in file tools under path-scoped permission rules.
- **Planner research context.** Recall is the released projection of prior experiments in the opening turn. `IterationInput.prior_terminal` carries the previous terminal to the observer's `IterationContext` only, and the conversation does not read it.
- **Instructions vs dynamic prompt, Chain-start lifecycle, Runner context, Schema retry, Transient halt, Role halt.** Concepts of the Role arrangement. The exits are the halt kinds and abandon reasons above.

## Reserved terminology (meta-layer)

These terms are reserved for the planned meta-layer (multi-branch exploration, Knowledge Graph, causal evidence model) that will sit above optimus. Optimus does not use them, so its vocabulary does not drift onto them.

- **`memory` / `knowledge`.** The future Knowledge Graph. Optimus has no memory. The conversation learns of prior experiments only from the released projection in its opening turn, and the framework keeps no cross-iteration side channel.
- **`verdict`.** The Knowledge Graph's scientific judgment about a finding. Distinct from optimus `outcome` (`success`, `revise`, `abandoned`), a per-iteration commit fact and not a judgment.
- **`observation`.** An immutable finding recorded in the Knowledge Graph. Distinct from optimus's per-iteration `ExperimentRecord`.
- **`exploration vector` / `hypothesis family` / `research program`.** Meta-layer concepts that span multiple optimus runs. Optimus reasons about a single branch (a single `run_id`).
- **`promotion`.** The meta-layer's decision-value "best" across branches. Distinct from `derive_best_experiment`, a read-time query over one branch's history, since optimus keeps no mutable promotion state.
- **`delegated`.** Knowledge Graph write authority. Distinct from optimus's data-confidentiality `trusted` posture.
