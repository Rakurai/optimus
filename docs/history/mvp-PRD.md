> Historical MVP document. Superseded by the [current PRD](../PRD.md) and [Contract 4](../contracts/optimus-caller.md).

# Optimus product requirements

Optimus improves executable artifacts. The operator can direct a change, delegate a bounded exploration toward a goal, or run a recorded artifact again. A plugin supplies domain knowledge, equipment and measurements. Optimus coordinates the work and owns the search. The operator decides what to adopt.

This is the intended product. [Architecture](architecture.md) describes the implementation. **Essential** requirements protect the purpose of the product. **Contract** requirements describe behavior callers and plugins rely on. The [caller contract](caller-contract.md) and [plugin contract](plugin-contract.md) own their respective exchanges.

## Users and scope

The operator starts project operations, inspects experiments, compares results and chooses what to keep. A caller can prepare drafts, ask for project state and present the available actions. Conversations, unsent drafts, their attachments and presentation belong to the caller. Optimus owns the state of branches, artifacts, runs and explorations. Callers learn that state through Optimus and read the files it names directly.

The unit of autonomy is one sequential line of work toward one goal. The operator or a higher-level system chooses research questions and coordinates independent explorations. Parallel search, general deployment and rescoring old outputs without rerunning the artifact are outside scope. Optimus and its plugins and callers trust their contracts.

## Product vocabulary

| Term | Meaning |
|---|---|
| Artifact and surface | The artifact is the complete file or directory the plugin declares. The surface is the subset the builder may edit under plugin and operator policy. |
| Branch | A named line of work. Its current artifact is the basis for the next change. A project can start empty or from existing work (O15). |
| Iteration | One attempted change, shown as one card from acceptance onward. A directed iteration is a change. An exploration member is a try. |
| Exploration | An ordered sequence of tries with a goal, scope and finite budget. Integration is an exploration informed by a source iteration. |
| Proposal | A prescription, why it might help and questions that could distinguish the expected effect. |
| Check and repair | Check inspects a candidate before execution. A Check retry addresses an objection. A repair addresses an execution problem and returns the edited candidate to Check. |
| Run | One execution. An iteration includes its original execution and can receive additional runs. |
| Sample and output | A sample is one realization. It can produce several output files or none. |
| Rubric | Questions about runs, samples or outputs and the summaries to compute from the answers. An observation is a typed answer or the reason it is unavailable. |
| Objective and conditions | An optional direction for exploration and optional criteria for determining whether the goal was met. |
| Lesson | The evaluator’s interpretation of the intervention, results and limitations. |

## Operations

| ID | Operator action | Result |
|---|---|---|
| O1 | Start a project in an empty destination with a name, plugin and optional starting artifact (O15) | Create the default branch `main` with no iteration. Preserve existing work. |
| O2 | Change a branch with an instruction, optional context, inputs, rubric and execution settings | Build and run one iteration. It has no goal or target verdict. An empty rubric still yields outputs and any lesson. |
| O3 | Explore a non-default branch with a goal, scope and finite try budget | Run a separate sequence under S1. Accept optional context, first idea, objective, conditions, inputs, rubric and sampling controls. Use the initial instruction until the first successful try. An autonomous start needs no invented instruction. |
| O4 | Generate more samples for an iteration | Run its recorded artifact with its input references and rubric. Append a run without a new change, proposer, builder, repair or evaluator. |
| O5 | Inspect branch history or open an item | Return ordered iterations and explorations, including work in progress, and their results without a model call. |
| O6 | Integrate a finding from a source iteration into a target branch, including the default branch | Explore on the target with a goal describing what to bring across. Retain the source and identify it in the exploration. Adoption is separate. |
| O9 | Apply a choice from an ended exploration | Adopt the chosen artifact, inputs and controls with the latest exploration questions and summaries. Preserve every try and the original assessment. Applying requires no new execution or model call. |
| O11 | Inspect project status | Identify branches, current artifacts, running work, how to follow it and available actions, including whether work can be stopped. |
| O12 | Branch from an iteration | Start a named branch at that iteration with its questions, inputs and controls. Creating the branch requires no agent or new iteration. |
| O13 | Stop work | Stop the active operation even from a reopened caller. Keep results under F3. |
| O14 | Discard a branch or an unapplied exploration | Release the line of work while preserving cards, artifacts and outputs that retained work builds on. |

**O7 · Essential · Request integrity.** At acceptance, freeze the request, source, starting artifact and selected input paths. Later draft edits leave that assignment intact. For every supplied input, including files and directories, the operator keeps the referenced content stable for as long as the work depends on it. Optimus records the reference. Replacing content at the same path can change results without detection. Report a missing dependency by path when needed. The builder edits only the permitted surface and leaves the originals intact. An empty edit requires an explicit instruction to run unchanged.

**O8 · Contract · Reference example.** The operator may identify a reference iteration separately from the artifact being changed. Record the reference. Include its change and results in planning an integration. For a directed change the operator may include relevant material in the instruction or context.

**O15 · Contract · Starting from existing work.** The operator may supply a file or point to the directory that constitutes an existing artifact. Optimus copies it unchanged as the project’s initial basis without calling a model. For a directory the plugin declares which files belong, including required files outside the editable surface. The copy belongs to the project. It creates no iteration. Use it as the basis until an iteration becomes current. A file that needs conversion can instead be supplied as an input to a change.

**Acceptance.** Start from a single file or a program directory containing source, a read-only entry point and a local development environment. For the program, the plugin includes the source and entry point and omits the environment. Move the original away. The operator can inspect the copied artifact and base the first change on it.

## Independent work

**R1 · Essential · Distinct assignments.** Optimus uses the Claude Agent SDK for separate role conversations. The same model may serve several roles. Choose context to reduce bias on a best-effort basis. Adjust the guidance and level of feedback to the task. The table gives typical inputs and the responsibility for each decision.

| Role | Typical context | Assignment |
|---|---|---|
| Proposer | Goal, scope, artifact, history, rubric, references and remaining budget | Choose an intervention, explain the expected effect, identify useful observations and decide what to try next or why to stop. |
| Builder | Prescription, artifact, inputs, surface, domain guidance and useful diagnostics | Implement the change and make bounded corrections. |
| Executor | Artifact, inputs, neutral controls, requested samples, deadline and output destination | Run the artifact and report samples, settings, files and failures. |
| Observer | One output and applicable judgment questions | Return typed observations and optional commentary. |
| Evaluator | Prescription, actual change, measurements, references, conditions and diagnostics | Interpret what happened, explain limitations and judge interpretive conditions. |

**R2 · Essential · One line of learning.** The proposer relates each result and independent lesson to the hypothesis. Explain how earlier observations informed the next proposal or strategic stop. A regression can motivate reversal. Optimus reports candidates without ranking or recommending adoption.

**R3 · Contract · Directed context.** Pass the operator’s instruction and deliberate context, including any supplied lesson, to the builder unchanged. A directed change needs no proposal or invented hypothesis.

## Domain plugins

**P1 · Essential · Domain expertise.** The plugin describes the artifact, editable surface, accepted inputs, domain settings, execution controls, sampling capabilities and available measurements. It supplies role guidance, local Check and deterministic observation. It can offer resource discovery and incremental results. Optimus owns runtime configuration, models, credentials, role assignments, limits and records.

**P2 · Essential · Equipment.** A plugin can equip any role with skills, configured tools and instructions. Installing and configuring the plugin approves its servers. The plugin chooses the appropriate settings. A builder can use domain tools to convert a supplied input or look up an unfamiliar component.

**P3 · Contract · Execution.** In agent mode Optimus commissions an executor. In hook mode the plugin executes directly. The executor’s report, or the equivalent report from the hook, is the record of the run. Files produced at the assigned output destination are its outputs. In both modes the plugin measures deterministic questions from that report. For questions requiring judgment, commission an observer in agent mode or use the plugin’s analysis capability in hook mode. An empty rubric still runs the artifact. A deterministic plugin can run without a model.

## Rubric and observations

**M1 · Contract · Questions.** Start forms from the latest branch questions and summaries, initially empty, and the inputs and controls of its current artifact. An integration form brings together both branches’ questions, keeping differing definitions available for editing. Submit the complete list. Keep each accepted change’s questions for the next form even if its edit produces no output. Exploration edits stay within the exploration until applied.

Freeze the rubric per iteration. Between tries the proposer may add questions and summaries within scope. The operator’s conditions and the definitions they depend on stay fixed. Preserve historical answers as asked. A new question does not create an answer for an earlier try. Record an execution fact once per run and each output’s observations separately.

**M2 · Essential · Summaries.** Compute only declared summaries over stored answers. Support available counts, fractions satisfying a predicate, medians and ranges. A fraction uses the available answers as denominator. Average the two middle numbers for an even median. Range is maximum minus minimum. Report total, available and missing counts. With no available answers the count is zero and other reductions are unavailable. Preserve false, zero and empty text. A plugin can supply richer measurements as questions.

**Acceptance.** For 0, 4 and unavailable, the median is 2 and the fraction above zero is one half, both with coverage two of three. A change displays these without a goal or preference.

## Search decisions

**S1 · Essential · Stopping.** Each started try consumes one slot, including a failed try. Check retries, repairs, samples and a strategic stop before another try consume no additional slots. End when the target is met, the budget runs out, the proposer explains a strategic stop, the operator stops or a failure halts work. Preserve the goal assessment even when the last slot meets the target. The proposer can build on a regression or return to an earlier usable result. Record the actual basis of each try.

**S2 · Contract · Selection.** The target stays unchanged during exploration. Ended explorations, including those stopped by the operator or halted by failure, offer the starting artifact when present and every finished try, including unscored results. Only the operator chooses. Choosing the starting artifact preserves the experiment. If no choice exists the operator can discard. Branching from a result leaves the exploration available. Applying closes selection.

**S3 · Essential · Target assessment.** A goal guides planning. An objective gives a direction for a named summary. Only explicit conditions authorize a judgment of attainment. Optimus evaluates mechanical conditions against declared summaries. The evaluator interprets qualitative conditions from the try and any requested reference. Record each judgment with its basis. All required conditions must hold on the same finished try. A failed condition means unmet. Otherwise an unavailable required result means inconclusive. Without conditions report no target. With conditions and no assessable try report inconclusive. Keep the last completed assessment when the search ends. Later sampling and adoption leave it unchanged.

**S4 · Contract · Relative targets.** Run the starting artifact once before spending a try when comparison requires it. Use the same supplied input references for the baseline and the tries being compared. Apply O7 throughout the comparison. Retain the reference run, rubric, settings and usage with the exploration. Report a missing or undefined comparison before spending a try. A requested 20% reduction from ten seconds is met at eight. Absolute targets incur no reference run.

## History and branches

**G1 · Essential · Readable history.** Assign a stable identity on acceptance. Record each iteration’s and exploration’s start time (`started_at`) and end time (`ended_at`). Leave the end time null while the work runs. Additional runs preserve both times. An exploration can end before a proposal produces a try. The same card shows progress and the eventual outcome, including a failed or stopped attempt. Keep the request, basis, phase, Check objections, repairs, available edit and diff, rubric, input references, settings, runs, results, lesson and errors. For exploration tries also record the prescription and why it might help. Keep the ordered sequence, stop reason and choice together. Reopening the project recovers this history independently of the caller.

For each edit, record the exact diff from the iteration’s actual basis to the final available edit, including repairs. Use an empty basis only when there is no starting artifact. Show the builder’s short summary alongside the diff when available. The recorded artifact preserves the full contents, including binary files.

A branch created from a card inherits the source history up to and including that card. Earlier cards remain in the new branch’s history after the source branch is discarded. Later work on the source branch belongs to its own history.

**G2 · Contract · Project files.** Keep ordinary records, complete artifact copies and run outputs in one project folder. Project history requires no Git repository. Store project-owned locations relative to that folder. Resolve them for callers against the project’s present location. Report output file names relative to the absolute attempt directory. Preserve external references as supplied. Keep credentials out of recorded project content.

Save an independent copy of the whole declared candidate after Check and before execution. Retain available edits even when Check fails. Run on a disposable copy so runtime writes stay out of history. Give the operator a separate editable export of the recorded source. Opening or editing it leaves recorded work and current unchanged. The plugin determines the source format and any preparation for execution.

Each attempt has its own output directory inside the project. The executor brings remote results into that directory and reports the files, sample associations and realized substitutions such as seeds and uploaded names.

**G3 · Contract · Branches.** Current identifies the selected iteration. Until there is one, O15 supplies the basis if present. A directed change becomes current as soon as running it produces any output, even before scoring. Without output the previous current remains, possibly empty. The operator can still inspect the edit. Additional runs leave branch selection alone. Allow one active writer per project, including additional runs, while keeping inspection and stop available. An unapplied exploration reserves its target until apply or discard. Optimus supplies the operations available on each branch and card. The default branch accepts integration and omits exploration and discard.

## Failures and bounds

**F1 · Essential · Candidate integrity.** Check the edit against the effective surface and syntax, then ask the plugin about domain validity. Include additions, modifications and removals. Return actionable objections for bounded retries. Mechanical execution errors can justify repair. Poor performance alone cannot. A changed repair passes Check again with a fresh Check allowance. Compare a repair with the preceding attempt to decide whether to run again. An unchanged repair uses a repair turn without running again. Record which attempt supplied the result.

**F2 · Contract · Outcomes.** Report the useful cause to whoever can act, including the builder for a repair and the operator for a service failure. A rejected request creates no card. An accepted iteration that ends normally with any output finishes even with sample failures, missing measurements or a failed lesson. Without output it fails and retains its diagnostics and any edit. Record a diagnostic lesson when available. A failed candidate can lead to another try within budget. Failure to propose, unavailable infrastructure or exhaustion of the operation deadline ends the search. Distinguish a domain rejection from an unreachable service. Report unavailable measurements individually and retain successful answers and files.

**F3 · Essential · Stop.** On Stop or interrupt, cease commissioning work and retain the current phase, available results and completed history. Report interrupted work as stopped, including after process loss when next inspected. The operator can apply, branch or discard after an exploration stops. Stopping an additional run preserves the original iteration outcome.

## Caller behavior

**C1 · Contract · Forms.** Publish installed plugins before project creation. Describe each action’s fields, choices, defaults, bounds, input kinds, whether each accepts several files, media types, question types and starting configuration. Check operator input once on submission and return field-specific errors before starting work.

**C2 · Contract · Results.** Commands that do work wait for the outcome. Return machine-readable results or useful errors. Identify the affected item on accepted failure. An operator can inspect the full cause even when a display abbreviates it.

**C3 · Contract · Progress.** Expose a project watch path. When visible state changes notify callers so they can refresh status, history and open items. A caller opening during work sees the same state as its initiator.

**C4 · Contract · Additional samples.** A new run resolves the iteration’s recorded input references again under O7. It continues sampling where supported and reports limitations such as a single realization. Preserve each run’s answers and summaries. With multiple runs also summarize all their answers together under M2. Keep the original budget, selection and assessment.

**C5 · Contract · Controls.** The count requests realizations per execution. Report requested samples, realized samples and file count separately. Preserve the selected input references under O7. Frozen artifact parameters take precedence over execution controls, which take precedence over executor discretion. A count alone varies only eligible randomness. Identify conflicting fields and the prevailing constraint. The proposer may choose neutral controls within the mandate.

## Operational quality

**N1 · Essential · Bounded work.** Publish effective try, Check retry, repair, model-turn and time limits. Apply them to work Optimus commissions, including retries, execution and observation. Report the limiting condition. Ten tries with four samples per execution consumes at most ten try slots. If an executor reports five realizations, show four requested and five realized.

**N2 · Contract · Usage.** Report model, elapsed time, input and output tokens and available cost by role, including retries, reference runs and standalone agent executions. Distinguish unknown usage from zero.

**N3 · Essential · Offline inspection.** From the project folder alone, without the execution environment or original external inputs, the operator can read history, inspect edits and outputs, recover the artifacts and recompute summaries and budget consumption. Keep effective questions, plugin identity and revision, measurement definitions, settings, input references and reported sample settings with results. Another execution depends on the required software, services, models and stable inputs under O7. Identify missing dependencies. Stochastic results and judgments can vary.

**N4 · Essential · Portability.** The same operations and history support a non-image artifact. For example, a program plugin can run tests and report duration. The operator can minimize duration subject to required test results, inspect a failed execution and choose a revision.

## Product acceptance

| Scenario | What the operator can establish |
|---|---|
| A1 · Directed work | Request four samples with zero questions. Inspect the actual edit and outputs without a goal. |
| A2 · Learning | A repair changes the intervention. The evaluator recognizes the difference from the prescription and the proposer learns from the lesson. |
| A3 · Partial results | Distinguish a false answer, zero and an unavailable answer. Generate more and see both original and combined summaries. |
| A4 · Selection | Add a question after the first try, then regress. Apply the first try with the latest questions and retain both cards and their original answers. |
| A5 · Adoption | Reopen after budget exhaustion and choose the start. The stop reason and search assessment remain visible. |
| A6 · Stop | Stop during repair from a second caller. Reopen and choose a completed try. |
| A7 · Integration | Review differing questions, bring one finding onto the default branch, apply and inspect both histories. |
| A8 · Portability | Repeat directed and delegated work with the program plugin under N4. |
| A9 · Discard | A and B produce outputs. C fails. D builds on B. Branch from D, add E on the original branch and discard it. The derived history retains A through D with their artifacts and outputs, including the failed card C and any edit it produced. D’s diff starts at B. E stays outside the derived history. |
| A10 · Failure | Stop before output or exhaust repairs. Inspect the edit and cause while current stays unchanged. Repeat with one output and failed scoring. Current advances. |
| A11 · Equipped execution | The builder uses a domain tool. A run produces two files for one sample. An observer failure leaves the files and deterministic measurements available. |
