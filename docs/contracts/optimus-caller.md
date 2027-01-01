# Optimus caller contract

**Contract 4**

A caller delegates one bounded exploration, follows the work and can stop it. Optimus explains its choices and conclusions. The operator decides what to use. The worker runs the sequence independently.

This contract implements [Optimus O1–O5](../PRD.md) and [Trellis T6–T7](../../../trellis/docs/PRD.md). Optimus commissions ordinary [Loam service](../../../loam/docs/contracts/loam-service.md) operations and reads evidence through the [project reader](../../../loam/docs/contracts/loam-project-and-inspection.md). It can use [adapter equipment](../../../loam/docs/contracts/loam-adapter.md) for domain guidance. Loam knows nothing about explorations.

## 1. Caller surface

Each call names the current local project directory. Exploration IDs are opaque and project-scoped, separate from Loam IDs. A caller can exit after acceptance. Closing Studio leaves the exploration running. Trellis invokes the same `clo` command used by standalone callers. Run `clo <call>` with the call name from the table. Read one UTF-8 JSON object from stdin with the named arguments, including `project` as an absolute directory. Write one JSON result to stdout and reserve stderr for diagnostics. Exit zero on success. On refusal return `{errors: [{field, message}]}` and exit nonzero. A missing command or unusable response leaves ordinary Studio operations available.

For example, `clo read` accepts `{"project":"/work/example","id":"exp1"}`. `clo start` accepts `project` and `mandate`, launches an independent worker process and returns `{"id":"exp1"}` after acceptance. The worker must release the caller’s pipes and survive the CLI and Studio exiting. Integration uses the same start call with a donor.

| Call | Result |
| --- | --- |
| `describe(project)` | Returns `defaults` for max_tries, samples, seconds and work_limits, `limits` for max_tries and seconds, and `conditions` with the supported comparators, relative modes and types. Use Loam for domain choices. |
| `start(project, mandate)` | An exploration ID after recording the accepted mandate, or field errors without starting work. |
| `list(project)` | Newest accepted first. Each readable entry has `id`, `goal`, `start`, `donor`, `progress` (tries spent, max_tries and phase), and `stop_reason` when ended. Include work started elsewhere. A report that cannot be listed appears last with its ID, a placeholder goal and an error. Other reports remain readable. |
| `read(project, id)` | The complete report below, including partial results. Usable offline. |
| `activity(project)` | Live exploration IDs with running or stopping state, display phase, current try number if any and active Loam IDs. |
| `stop(project, id)` | Acknowledge a stop request for this exploration. Repeating it or targeting an ended exploration has no further effect. |

Use Contract 3’s field and message error shape, including dotted paths such as `conditions.0.summary_id`. Exit 1 for refusals and 2 for unexpected failures, with sanitized diagnostics on stderr. Poll activity and refresh reports by ID. Read a report without contacting a model or running Loam. If live status is unavailable, show it as unknown. An unfinished report alone cannot establish whether work is active. An interrupted worker leaves the last recorded work visible with phase `interrupted` and an explanation in `interruptions`. No automatic recovery or replay is promised.

## 2. Mandate

To reuse settings, copy the recorded mandate into an editable request. Review inputs, controls and inherited criteria against the selected basis, then submit a new `start` request. The original exploration and assessments remain unchanged.

Use Contract 1 types for project references, inputs and rubrics. The shape below shows a resolved mandate. `?` marks nullable values. Requests must supply `start` (possibly null), `goal` and `scope`. Omit other fields to use the defaults from `describe`, empty collections, empty context or null as appropriate. Optimus resolves the defaults before recording the mandate.

~~~text
Mandate = {start: ChangeID?, donor: ChangeID?, references: [ChangeID],
           goal: string, scope: string, context: string, first_idea: string?,
           max_tries: positive integer, seconds: positive number?,
           inputs: Inputs, execution_inputs: Inputs, controls: Object,
           samples: positive integer, work_limits: Object,
           rubric: Rubric, objective: Objective?, conditions: [Condition]}
Objective = {summary_id: string, sense: "minimize" | "maximize"}
Condition = {type: "mechanical", summary_id: string,
             comparator: "lt" | "le" | "eq" | "ne" | "ge" | "gt",
             threshold: number, relative: Relative?}
          | {type: "interpretive", text: string, reference: ChangeID?}
Relative = "difference" | "fractional_reduction" | "fractional_increase"
~~~

- Require a goal, scope, finite try budget and an explicit basis choice. `start: null` means construction from scratch. A named start, donor or reference must be an ended change with a retained artifact. Relative targets require a completed, executable start. Resolve all IDs within the named project.
- Supply the full approved rubric. For a continuation, Trellis includes the basis change’s construction rubric and operator-approved extensions, preserving inherited definitions and IDs. Trellis resolves these before approval. Optimus uses the supplied rubric for baseline scoring and as the starting rubric for tries. It never infers extra criteria from observations.
- A donor requests integration into a distinct starting change. Trellis presents both sets of criteria for resolution. The approved rubric and conditions govern. Reject ambiguous names or dangling references. Preserve separately named criteria when both are kept. Record the donor as a Loam reference on changes incorporating its idea. The chosen basis supplies the parent.
- Validate summary references, comparators, bounds, inputs, sample count and applicable limits before spending a try. Keep goal, scope, objective, conditions and their underlying definitions fixed. Preserve the supplied instruction and explicit control choices. New questions and summaries within scope may be added under distinct names.
- `inputs` supplies construction material. `execution_inputs` binds declared data inputs. `controls` constrains construction. A baseline always executes the starting artifact with its own fixed controls. Explain any incompatibility that prevents a valid comparison.
- `work_limits` uses Contract 3 request keys, forwarded only where applicable. Optimus owns its reasoning models, credentials and reasoning limits. Optional `seconds` bounds the whole exploration from acceptance, including waiting. Loam measures its own active work separately.

The proposer receives the project adapter’s read-only guidance and typed choices based on the [discovered methods](../../../loam/docs/contracts/loam-adapter.md). Optimus supplies local IDs and resolves labelled reference files to actual material before submission. Reference material does not select subjects. These choices produce ordinary flat questions and summaries. The proposer may add criteria within scope but cannot replace the caller’s definitions or change the target.

A required judgment that explicitly uses a movie as a visual reference is unsupported. Refuse it at the reference field before starting. Keep ordinary workflow bindings independent. Do not infer media requirements from free text.

## 3. Following one try

1. For any relative condition, commission one fresh Execute of the starting change before spending a slot. Use the requested count, the same execution input references and the required questions. Wait for the relevant scoring. Preserve the run, observations and selected baseline evidence. If a required comparison is unavailable or undefined, explain it and halt before try one. Absolute conditions alone need no baseline.
2. Choose a basis and prescription within scope. Record why, expected effect and relevant prior evidence. Keep pursuing a supplied first idea through failed attempts until a try produces a completed change with a completed sample or the exploration ends. Success here permits a new idea even when the target remains unmet.
3. Start a numbered try when committing its prescription to a Loam Change request. Charge one slot then, including a failed construction. Planning, a strategic stop before commissioning, builder corrections, samples, observations and the baseline consume no extra slots. Record a refusal without inventing a change ID. Each subsequent try names its actual basis, which may be an earlier result.
4. Request execution and the effective scoring rubric. Follow the returned change ID to its construction run and attached observation. A completed change can still be collecting samples or answers. Wait for the requested evidence or a terminal explanation. Keep independent executions and Trellis retries out of the try. A newly authorized question about earlier evidence requires an explicit Observe.
5. Interpret the actual diff, results, variation, limitations and alternate explanations independently of the proposal. Record the lesson and how it changes the next decision. Give a reason for stopping or returning to a prior basis. The next try may begin after this decision.

A candidate failure can inform another try. Out of memory is an infrastructure failure. A lighter intervention may still be worth a try within scope and budget. Halt when the failure prevents useful progress, explaining why. An unusable baseline, lost service or exhausted allowance must never trigger an unbounded retry.

## 4. Assessments

Use explicit answer IDs and the reader’s deterministic summaries. For candidate value `x` and fresh baseline `b` compare the threshold to `x` for absolute conditions, `x − b` for difference, `(b − x) / b` for fractional reduction or `(x − b) / b` for fractional increase. A zero baseline makes either fraction undefined. A reduction from 10 to 8 meets `ge 0.20` for fractional reduction. For interpretive conditions, cite the evidence examined, any requested reference and the reason.

All conditions must hold on the same completed try with required execution evidence. Any failed condition makes the verdict `unmet`. Otherwise missing required evidence gives `inconclusive`. Only full satisfaction gives `met`. With conditions and no assessment report `inconclusive`. Without conditions the verdict is null even when an objective improves. Report coverage. Repeated judgments never increase the sample count.

Mechanical conditions require complete candidate coverage. Relative comparisons also require complete baseline coverage. If a required baseline question is incomplete, halt before spending a try. An incomplete required candidate question makes the condition inconclusive. An independently failed condition still gives unmet. Preserve limitations for optional questions and continue. Coverage counts actual subjects separately from the number of requested draws. A cached baseline with no new realization cannot establish a comparison.

Require exactly one judgment per interpretive condition. A missing or duplicate judgment makes that condition inconclusive. Judgments for any other index cannot support attainment and can invalidate an otherwise successful interpretation. Attainment requires a rationale and citations resolving to the evidence for that assessment. Give the interpreter the requested intervention and any required reference. Withhold the proposal rationale. Citation checks establish that evidence is available and in scope. They do not evaluate the interpreter’s reasoning.

Only inspectable stills and text files in scope are eligible file citations. Retain unavailable file labels for identification. A movie cannot be read as text or cited for its contents. A still or workflow description cannot establish motion or sound. Mark a judgment requiring unavailable evidence inconclusive. Apply these rules to new assessments and preserve earlier verdicts.

Append a dated assessment for each reassessment with its reason and evidence selection. Include independently requested questions and summaries in the reassessment of each affected try. Select answers from that try’s subjects and cited observations. Preserve its original rubric and every earlier assessment. An independent request alone adds nothing to future tries. Later runs, new answers and operator choices never silently revise an assessment. Preserve the last completed assessment when a later try fails or stops. Finish reassessing all completed tries touched by one observation before stopping for attainment, subject to the operator’s stop and deadline. Keep each try’s original lesson. The next proposer sees the latest lesson and the supporting definitions, values and coverage. Attainment on the final slot takes precedence over try exhaustion.

## 5. Report and stop

Optimus owns the report under `.optimus/`. Loam remains authoritative for artifacts, samples, answers and operation diagnostics. Return these logical fields to both callers, resolving the cited records through the reader.

~~~text
Report = {id, mandate, accepted_at, started_at?, ended_at?, phase,
          baseline: Baseline?, tries: [Try], last_assessment: Assessment?,
          attainment: {try_number: integer, assessment: Assessment}?, verdict?,
          alternatives: [ChangeID], observations?: [ID], active: [ID],
          usage: {reasoning: [Usage], loam: {ID: [Usage]}},
          limitations: [string], interruptions: [string],
          stop_reason?, explanation?}
Baseline = {run: ID, observations: [ID], evidence: [Evidence]}
Try = {number, started_at, ended_at?, basis?, references, prescription,
       reason, rubric, change: ChangeID?, runs: [ID], observations: [ID],
       outcome: TryOutcome?, diagnostics: [Diagnostic | DiagnosticRef | FieldError],
       lesson?, assessments: [Assessment], usage: {ID: [Usage]}}
TryOutcome = "completed" | "failed" | "stopped" | "refused"
FieldError = {field: string, message: string}
Assessment = {at, reason, lesson?, objective: ObjectiveResult?, conditions: [ConditionResult],
              evidence: [Evidence], verdict?, rationale}
ObjectiveResult = {summary_id: string, sense: "minimize" | "maximize",
                   value: number?, baseline_value: number?}
ConditionResult = {condition: integer, result: "met" | "unmet" | "inconclusive",
                   evidence: Evidence?, rationale: string}
Evidence = {question: Question?, summary: Summary?, summary_id?, subjects, answer_ids, contributing_ids,
            total, available, missing, value: Scalar | [Scalar] | null,
            baseline_value?, comparison?, files?: [string], reference?: ChangeID}
Scalar = boolean | integer | number | string
~~~

Use the report ID and one-based try number to identify an attempt even before it has a change ID. A refused try consumes a slot, retains the service’s field errors and has no change ID. Its lesson records the refusal without an interpretation. Accepted work can include Loam diagnostics and references to run diagnostics.

Read pending work from `activity`. Each entry has `id`, `state`, `phase`, nullable `try_number` and `active`, an array of Loam operation IDs. An exploration can be reasoning with no active Loam operation. A completed sample can establish a completed try while scoring or interpretation is still pending. The report’s `active` array is a saved snapshot. Use a successful activity lookup to establish current status.

The [synthetic report](examples/report.json) illustrates two completed tries. It can be read independently of the underlying Loam files. Recomputing the values requires the original project records. Each assessment includes all three evidence forms.

| Definition | Value and coverage |
| --- | --- |
| Question and summary | Median width is 128 px across two outputs. A reduction without a value returns null. |
| Question without summary | The answer list is `[false]`. One of two outputs had an available answer. The other counts toward `missing`, with no placeholder in the list. |
| Interpretive citation | Question, summary and value are null. The citation retains the files and any answer IDs and reference. All three coverage counts are zero. |

`last_assessment` records the latest completed assessment in time order. `attainment` records the first assessment that met every condition and its one-based try number. Until then it is null. Once attained, the report verdict remains `met` even if a later reassessment is unmet. Each assessment keeps its lesson. The try’s original lesson and assessments remain intact.

Change, run and observation IDs refer to Loam records in this project. Report-level `observations` lists independent Observe requests. Each affected try cites the observations used for its own assessments. A baseline appears once its Execute is accepted. A condition index is zero-based in the accepted mandate. Until a result is known, the outcome is null. A refused submission has outcome `refused`. Cancellation before completion yields `stopped`, and a construction or execution that produced no usable result yields `failed`. A completed change with a completed sample qualifies as `completed` even while scoring continues. Missing scores can leave a completed try inconclusive.

Keep the effective definition, selection and resulting value for each reduction, including the baseline. Include cited files and records for qualitative evidence. Identify each condition’s result and basis. Use Contract 1 usage entries with unknowns preserved. Key Loam usage by operation ID. Count each Loam operation once, separately from Optimus reasoning. Return the starting artifact when present and every completed try with an artifact, including unscored alternatives, in try order. Failed edits remain inspectable.

End with `target`, `budget`, `strategic`, `operator` or `failure` and explain the cause. Exhausting `max_tries` or reaching the overall `seconds` deadline gives `budget`. On operator stop or deadline prevent further commissions, signal Optimus reasoning and apply these rules only to this exploration’s work.

- Stop each commissioned Change by its ID, even if construction finished and its attached work remains live.
- The baseline is the only standalone Execute. Stop it by run ID and let Loam finish attached scoring on available subjects. Optimus can end without tracking or waiting for those judgments.
- Stop independent Observes by their IDs. Never cancel another caller’s operations on the same basis. Retain partial results and report any cancellation that could not be confirmed.

Trellis records adoption or dismissal locally on the exploration’s branch. The next ordinary draft inherits the effective rubric of the chosen change after adoption or the pre-search basis after dismissal. Exclude additions from later tries and independent observations. Neither action requires an Optimus call, rerun or change to the report.

## Review walks

- Ask a new question about try one using a labelled image reference. Check the resolved reference, observation, answer IDs and summary in the second assessment. The original conclusion and the next try’s rubric remain unchanged.
- A relative baseline is zero. A difference remains possible. A fractional target halts with zero tries spent.
- Try two regresses. Try three returns to try one, adds a question and meets the target on the last slot. Adopting try one leaves the new question out of its draft.
- While Optimus integrates a donor, the operator starts a sibling from the recipient and closes Studio. Reopen, stop the exploration and verify the sibling continues. Both histories remain readable.
