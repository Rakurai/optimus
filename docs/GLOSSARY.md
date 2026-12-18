# CONTEXT

Glossary of canonical terms used across `clo` (the Closed-Loop Plugin Optimizer). Use these terms exactly; prefer them over synonyms in code, comments, ADRs, and PRDs.

## MVP2 domain terms

**Main.** The accepted line of project revisions. Its current head, a viewed revision and an editable draft may all differ.

**Workflow version.** A reproducible definition, including structure, exposed controls and binding definitions. An empty project has no starting version.

**Candidate.** A specific prepared version with its actual changes and input requirements. Editing a draft or preparing a candidate spends no execution.

**Iteration.** One intentional use of a workflow, identified independently of its content and any run. Its durable record ties the requested change and origin to the starting version, resulting version, actual differences, resolved inputs and settings, execution outcome, outputs, optional measurements and ancestry. A card is a view of that record. A deliberate repeat gets a new identity even with identical bytes.

**Operation and attempt.** An operation identifies a request across disconnects. An attempt identifies one actual execution within the iteration. A bounded repair can add an attempt to an experiment. Replaying an operation identifier or checking status creates neither an attempt nor an iteration.

**Measurement.** An assessment of a particular retained execution under specified criteria. An iteration may carry several assessments. Zero is a score. Skipped, unavailable and failed assessment each have a distinct meaning.

**Exploration.** A run grouping iterations with a goal, limits, decision history and stopping rules. The comparison parent is the revision actually used, which can differ from the previous chronological result.

**Integration.** A fresh session adapting a selected idea to current Main. The source explains the idea. The starting Main revision is the base for the actual change.

## The iteration

The terms below describe the released search loop. Its experiment outcomes apply to search records, not to every directed execution.

**Experimenter conversation.** The one model conversation an iteration opens. It proposes a hypothesis, edits the candidate with built-in file tools, receives the loop's feedback as follow-up turns, and returns a lesson once the result is evaluated. The loop drives it and alone decides what is recorded, retried, abandoned or halted. The transcript is not kept.

**Opening turn.** The first message of a conversation. It carries the goal, the surface, the measured parent's released result, and a released projection of prior experiments (hypothesis, outcome, metrics, constraint statuses, lesson), plus the adapter's `prompt_fragment`. The conversation has no history tool.

**Proposal.** The structured reply that ends the first turn: a hypothesis, or a stop decision. A stop decision ends the iteration before any edit is evaluated and stops the run with `stop_reason: agent_stop`.

**Lesson.** The structured reply to the final turn, written after the loop sends the released evaluation result. It is committed with the experiment.

**Release.** The one function every piece of feedback a conversation receives passes through: Check objections, the runner failure description, the evaluation result and the history projection. It decides what the conversation may see. The adapter's `details` never pass it.

**Audit.** The one hook every model call passes through. It records run, experiment, endpoint name, outcome and duration, and never content. It is written to the run's log and is never committed.

**Endpoint.** The one function that chooses a conversation's base URL, model and credential from the policy's `optimizer` settings.

**Check stage.** The loop's inspection of the candidate diff after each turn that edits the candidate. It runs the framework floor (surface compliance and syntax; non-suppressible) and then the adapter's `check`. For a platform with domain preparation it also compares the prepared candidate's actual targets and work with the policy's optional `grant`, which never overrides the floor. It returns acceptance or a list of objections. A rejection goes back through the release function as a follow-up turn in the same conversation. It is distinct from `clo scaffold-check`, the adapter's static plugin-scaffold check.

**Check retry.** A follow-up turn after the Check stage rejected the candidate, carrying the objections. Budget: `policy.stop_conditions.check_retry_cap`. Exhaustion abandons the iteration with reason `check_burnout`. A permission-rule denial of a tool call is in-turn feedback and does not count against the cap.

**Repair turn.** A follow-up turn after `adapter.run` produced no comparable output, carrying the adapter's runner-failure description. Budget: `repair_attempts_cap`. Exhaustion abandons the iteration with reason `repair_burnout`.

**Turn bound.** Each turn has a wall-clock deadline (`turn_deadline_seconds`) and an SDK turn limit (`turn_max_turns`), both from policy.

**Terminal.** An iteration ends in exactly one of two terminal types: `SuccessEvalOutput` or `AbandonSignal`. (A conversation's stop decision ends the run and is not a terminal.) The run loop builds the `ExperimentRecord` and commits from the terminal.

**Halt.** A classified ending that stops the run: the loop returns a typed `RunResult.halt`, and the CLI reports it as an error on stderr at exit 2 without printing the `RunResult`. Nothing is recorded for the attempt, and no abandoned slot consumed. An execution whose outcome is not known (a platform with domain preparation reporting unclear or excess receipts, a malformed report or a raised exception) is also a halt, and nothing is resubmitted. A halt carries a halt kind. Halt is distinct from abandon and from interrupt.

**Halt kind.** What ended a conversation turn without a valid structured reply, when the ending is not a malformed reply: `api_error` (a failed API call after the CLI's own retries), `authentication_failed`, `deadline_exceeded`, `interrupted_stream` (the stream ended in error without an application cancel) and `unclassified`. Classification reads the result's `subtype`, `is_error`, the application's own cancel state and the tree, never `subtype` alone. Optimus adds no retry on top of the CLI's.

**Abandon.** The iteration is recorded as `CLO-Outcome: abandoned`, its marker commit is written, the chain continues and the slot counts against `max_abandoned_iterations`. The loop abandons when the iteration cannot produce a measured experiment by its own caps, replies or an evaluation with no usable primary score, never for an infrastructure failure or an interrupt.

**Abandon reason.** Why an iteration was abandoned. Current reasons: `proposal_malformed` and `lesson_malformed` (a missing or malformed structured reply, including a turn that reaches its turn limit or the CLI's structured-output retry limit without one), `check_burnout`, `repair_burnout`, and `primary_missing`, `primary_malformed` and `primary_nonfinite` (the evaluation has no usable primary score). A marker with any other reason is read as recorded, with no stage.

**Interrupt.** The engineer stops a running `clo optimize` with Ctrl-C. The command exits 130 without a `RunResult`, a commit for the interrupted iteration or a consumed slot. It ends the conversation’s child process and removes the worktree. It discards only the interrupted experiment’s current unsettled claims. Earlier halted attempts, settled prepared-domain attempts and claimed baseline output stay intact. A restart with the same run ID continues from the last committed measurement or abandonment.

## Experiment record

**Measured tree.** The declared-surface snapshot taken after the Check stage passes, immediately before each `adapter.run`. A measured experiment's commit holds exactly this surface. The run loop snapshots the worktree again before committing and halts if the two differ, so a change made during run, evaluation or the lesson turn is never recorded.

**Measured parent.** The most recent eligible measured experiment, or the baseline when none exists. Its tree is the next iteration's starting tree, and its score and metric vector are the next `primary_before` and `metrics_before`. Each experiment records its full commit id, independent of Git ancestry. A regression and a `0.0` score are both carried forward; an ineligible result is not.

**Constraint.** A named required condition an adapter reports with an evaluation, as a status of `passed`, `failed` or `unverified`. The adapter defines what a name means and how it is judged; `clo` carries and honors the status and never interprets the condition. A name is a non-empty token of letters, digits, `_`, `.` and `-`. This is distinct from `SurfaceConstraints`, which restrict what the conversation may edit and say nothing about evaluation results.

**Measured.** The outcome of an iteration whose evaluation had a usable primary score, whether the score improved, stayed the same, regressed or is zero, and whether or not the result is eligible. The baseline is recorded separately and is never an experiment.

**Eligible.** A result, experiment or baseline is eligible when every constraint is `passed`, and when it has no constraints. `failed` and `unverified` are both ineligible (infeasible). Eligibility is separate from comparison (score and direction), `clo apply` and the engineer's own choice of a commit. Constraints decide eligibility before score: an ineligible experiment is still a measured experiment that is committed with its metrics and shown by `clo history`, `clo show` and `clo runs`, but it is never a measured parent, a candidate for best or for `clo apply`, or progress toward a stop condition, whatever its score.

**Evidence reference.** `evidence_ref`: an opaque, adapter-owned, single-line pointer to fuller evidence for an evaluation. `clo` records and shows it and never reads behind it; it only reports whether a relative reference exists in the checkout (evidence availability), which never changes a score.

**Baseline record.** The first commit on a run branch, carrying `CLO-Baseline: measured`, the baseline's primary score, its metrics block, constraints and evidence reference. It is not an experiment and is never a candidate for best among experiments. `clo runs` shows it for each run, or says the run has no baseline record and shows no values for it.

**Marker commit.** The empty commit for an abandoned iteration. It has its parent's tree, so the starting surface and score are unchanged.

**Abandon stage.** Where an abandoned iteration stopped: `propose`, `check` (the Check stage), `evaluate` (the lesson turn or an unusable primary score) or `repair`. It is determined by the abandon reason, so it is derived, not stored.

**Abandoned marker.** What an abandoned iteration records and the CLI shows: the experiment, the abandon reason and stage, the number of attempts that ran out, and the measured parent (commit and score). It holds no rejected edit, objection text, model output or diagnosis.
