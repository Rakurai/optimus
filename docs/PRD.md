# Optimus product requirements

Optimus improves executable artifacts through a bounded loop of proposing, building, running and independently evaluating changes. An operator can also request one change, or simply run a revision and inspect its outputs. A domain plugin supplies the expertise to do this for a particular kind of artifact. The same product must work for a workflow, a program or an agent pipeline.

The caller commissions the work and decides what to adopt. The proposer explores, the builder implements, the plugin executes and measures, and the evaluator interprets. Optimus governs the process and records an ordered sequence of tries. It neither ranks candidates nor recommends one for adoption.

This document is the authority for intended product behavior, contracts and terminology. It describes where the product is going. [Architecture](architecture.md) describes how the code works today and lists the gaps. **Essential** requirements protect the product’s purpose or the integrity of its results. A cleanup or simplification may not remove one. **Contract** identifies externally observable agreements that callers, plugins and history readers can depend on. A contract can change by explicit agreement with its consumers. Where an open question qualifies a requirement, test the recommended behavior provisionally. These labels apply throughout each numbered requirement. The tables under a requirement form part of its acceptance criteria. The `optimize/<id>` branch name is part of the contract.

Earlier adapter and record formats carry no compatibility obligation. These replace existing behavior:

- `clo run` replaces `clo evaluate`.
- Integration is an optimization (O6) followed by an apply (O9). It replaces `clo integrate`, which squashes a branch and deletes it.
- An optimization lives on its own `optimize/<id>` branch with start and end commits. It replaces tries committed in place on the caller’s branch under a goal hash.
- Independent roles replace the single experimenter conversation, and rubric summaries and target conditions replace the primary metric, constraints and eligibility.

## Users and jobs

| User | Job | Evidence of success |
|---|---|---|
| Operator | Branch from existing work, direct a change, compare the outputs and decide whether to keep it | Can trace each output to the exact revision and understand the result without a transcript |
| Operator delegating a search | Set a goal and limits, let Optimus choose changes, review the result or stop safely | Can inspect the candidates, consumed budget and reason work ended, even when the target was never met |
| Plugin author | Apply domain knowledge throughout the loop | Can change how the domain is understood, built, executed and measured without replacing the optimizer |
| Caller author | Provide drafts, live progress, history, comparison and additional samples | Can do so from published contracts without importing Optimus, reading temporary worktrees or duplicating judgment |
| Reviewer | Establish whether a result is supported | Can reconstruct the executed change, evidence available at decision time and disposition of each try from Git |

## Scope and non-goals

The unit of autonomy is a sequential line of work within one delegated goal. Choosing a research program, coordinating independent branches, synthesizing knowledge across projects and deciding which broader questions to investigate belong to the operator or a higher-level system. Parallel search, unattended reconciliation of divergent targets, general artifact deployment and scoring previously saved outputs without rerunning them are outside scope.

Optimus runs in **one trust domain**. Operators must consider all configured models, tools, plugins and clients authorized for project content. There is no mixed-trust operation, automatic redaction, confidential-value substitution, endpoint tiering or guarantee of network isolation. Requests, rubric text and lessons can be visible to everyone with repository access. Role independence protects the integrity of the work.

## Product vocabulary

| Term | Meaning |
|---|---|
| Artifact and surface | The executable under study and the declared subset of files the builder may change. The effective surface is limited by both plugin declarations and operator policy. |
| Branch and target | A named local line of work and the branch designated to receive a result. The target tip is pinned to a commit when work starts. |
| Try | One requested intervention, including its build, bounded retries, execution, observation and evaluation. An explicitly unchanged execution can be requested as a recorded try. |
| Change | A standalone try directed by the operator. |
| Optimization | A bounded sequence of tries under one goal, formerly called an experiment. Membership follows the optimization record. |
| Goal and target condition | The desired outcome and an optional criterion for declaring it met. A goal can be qualitative. |
| Proposal | A prescription for the builder, the proposer’s hypothesis about the expected effect and the observations needed to investigate it. |
| Rubric | The branch document defining which questions to ask about execution or outputs and which summaries to compute. |
| Observation and availability | A typed answer to one question for one identified subject, or the reason it could not be answered. Availability records whether the answer exists. |
| Sample and output | One realization of the candidate and one artifact produced by it. A sample may yield several outputs. |
| Attempt | One real execution of a candidate. Each attempt has its own identity and evidence location. |
| Check stage | Pre-execution inspection of the candidate for surface compliance, syntax and domain validity. A Check retry addresses objections. A repair turn addresses an execution that produced no usable output. The Check stage is not the plugin-scaffold validation. A permission denial of a tool call is in-turn feedback and does not count as a Check objection. |
| Unscored | A completed try whose output exists but for which no requested measurement succeeded. It keeps the edit and its evidence. It is distinct from a deliberately empty rubric. |
| Lesson | The evaluator’s account of what happened and what the evidence supports. |
| Selection | The revision supplied by the caller for adoption, either a completed member or the starting artifact. |
| Finished and applied | An end commit marks a finished search. A later merge into the target marks an applied selection. |
| Abandon | End one try without usable output because the candidate or bounded builder process failed. |
| Halt | Stop the operation because the system cannot safely proceed. A halt writes no accounting record and is distinct from abandonment and from caller interruption. Continuation counts only completed and abandoned members, so a try in flight at a halt is not counted (S1). |
| Card | A caller’s view of a recorded change, optimization or member try. Live progress is provisional. |
| Evidence reference | A pointer from a record to locally retained evidence with enough identity to verify the association. |

## Operations

The operation table is a **contract**. Names denote CLI operations. Inputs describe required information and optional controls, independent of argument spelling unless shown explicitly. Each operation also returns the common result in C2.

| ID and operation | Inputs and behavior | Acceptance for the operator or caller | Rationale |
|---|---|---|---|
| O1 · `clo start` | Project name, platform and empty destination. Initialize the project on `main` with the platform manifest. | Returns project, branch and setup commit. No try appears. Refuses to overwrite existing work. | A client can create a usable project without hand-authoring framework files. |
| O2 · `clo change` | Existing branch, instruction, optional caller-provided context, declared input files, rubric edits and sampling controls. The operator’s instruction is the builder’s prescription and the change’s only statement of intent. The rubric alone holds how the result is judged, and the builder never sees it. | One completed try adds one child of the pinned tip, including supplied inputs. With an empty rubric, the operator sees outputs and any lesson, and no rank, aggregate, eligibility or goal verdict appears. An explicit unchanged request can have an empty diff. | Directed work is independently useful. |
| O3 · `clo optimize` | Existing target, goal, scope and finite budget. Accept optional target condition, initial instruction, context, rubric additions and sample count. | Returns the optimization ID, end commit, stop reason, target status and candidate revisions with their evidence. The target branch stays unchanged. Apply separately under O9. An initial instruction applies until the first completed member, including after an abandonment or restart. It does not apply twice to completed members. An autonomous first try requires no synthetic instruction to render unchanged. | A caller can delegate search without controlling the loop. |
| O4 · `clo run [--at <commit>] [--count N]` | Execute and observe the current project artifact or the specified revision using its rubric. Count is a positive sample request. A caller may also name earlier batches at that revision for a combined summary view (C4). | Returns execution identity, actual samples, outputs, observations and local references, plus the combined view when requested. Creates no branch or commit and requires neither a lesson nor an optimizer model. An analyst may be needed for requested observations. The specified revision works from another checkout. This replaces `clo evaluate`. | Inspecting or resampling an artifact must not manufacture a change. |
| O5 · History and inspection | Named branch, optimization ID or commit. Read recorded results through `clo history` and `clo show` without model calls or a working plugin. | A caller can list top-level cards, expand one optimization in order, inspect a try’s diff and evidence availability, and locate unfinished work. No double counting merged tries. | Reopening work must survive loss of the original process. |
| O6 · Integration | The caller supplies a source revision, target and optimization request with the desired goal, conditions, context and rubric additions. | Optimus runs O3 on the target. Adoption requires a separate O9 request. The target retains its history and the source is identifiable. Conflicting rubric edits require explicit resolution. The source branch is retained and its revision pinned. The caller supplies any relevant context. This replaces `clo integrate`. | Applying intent to a different artifact can require new work and new evidence. |
| O9 · Apply | Finished optimization ID and caller-selected commit SHA. Same operation for integration. | Validate membership under S2 and the target under G3. Write a selection commit only if needed, merge with `--no-ff` and return the selected SHA and merge SHA. No model call, execution or new try. | A caller can adopt a result later without repeating the search. |
| O10 · `clo continue` | Optimization ID of an unfinished optimization. | Applies F3: verify the target and recorded inputs, then resume from the last durable artifact with the remaining limits. Refuses a finished or applied optimization. Returns the O3 result. | A halt or interrupt does not strand the search. |
| O11 · `clo status` | A project. Read-only, with no model call and no private lock probing. | Reports whether an operation is active on the project and, if so, its kind, run identity, branch and where its progress is written. Reports nothing active when a run died, and the caller reconciles with O5. | A caller that did not start an operation, or lost its process, can find and follow it. |

**O7 · Essential · Request integrity.** Pin the branch revision and freeze the request at submission so later draft edits cannot change the task. A caller can verify the revision used. Request overrides cannot widen permissions. The builder cannot edit supplied files.

**O8 · Contract · Reference example.** A request may carry a source commit as a reference example. The operator can identify that commit from the recorded request and distinguish it from the revision being changed. In an optimization the proposer receives the reference under R1 and the builder sees it only through the prescription. A change has no proposer, so the caller includes anything the builder should see under R3.

## Independent work

**R1 · Essential · Role boundaries.** Optimus uses the Claude Agent SDK as its sole agent runtime. Each responsibility has independent conversation history. This division is settled. E1 measures its quality and cost and does not decide whether to adopt it. The same model may serve all three. The reviewer must be able to demonstrate the following information limits during initial calls, follow-ups, repairs and continuation. They apply to prompts, tools, file reads, search results, Git access, attachments and plugin-supplied context. An instruction can reveal its own purpose. That does not authorize unrelated context.

| Responsibility | May receive | Must produce or decide | Must be unavailable |
|---|---|---|---|
| Proposer | Goal, scope, artifact and history, prior hypotheses, diffs, observations, summaries, lessons, failures, rubric, remaining budget, domain guidance and the request’s reference example (O8: the source commit’s diff and recorded evidence) | Before building, a prescription, hypothesis and neutral evidence questions. After evaluation, reconcile the hypothesis with the lesson to guide the next proposal or explain a strategic stop. | Private reasoning and transcripts of other roles, authority to edit the artifact, change limits, judge target attainment or select a result |
| Builder | Prescription, necessary artifact and input context, effective surface, domain building guidance, Check objections, mechanical failure details and context supplied by the caller for directed changes | Candidate changes within scope and bounded mechanical corrections | Goal, search strategy, prediction, performance history, rubric, target thresholds, evaluation feedback and private notes, except content the caller deliberately includes under R3 |
| Evaluator | Neutral intervention description, executed diff, observations, summaries, rubric, domain guidance, applicable interpretive conditions and required reference evidence. For abandonment, available diagnostics. | Explain what happened, whether the requested intervention occurred and what remains uncertain. Judge only interpretive target conditions. | Proposer’s predicted effect, builder rationale, private histories, authority to edit, stop or select |
| Domain observer, when used | The subject being measured, applicable questions and necessary measurement instructions | Typed observations and optional supporting commentary | Search goals, strategy, role discussions and desired answers. An image analyst sees only the individual image and its questions. |

**Acceptance.** Give each role a distinct private fact, put the rubric in the branch and expose prior results through ordinary Git history. A reviewer inspects actual inputs and tool results for a delegated try. The builder cannot retrieve the rubric or browse Git history through reads or searches. The evaluator can identify a different edit from the one prescribed without receiving the builder’s explanation. A requested change needs no invented hypothesis. Independence prevents the author of an edit from grading its own work.

**R2 · Essential · One line of learning.** The proposer compares each result with earlier observations and reconciles its prediction with the evaluator’s independent lesson. The next proposal or strategic stop explains what informed it. This allows comparison for planning without designating a preferred revision.

**Acceptance.** After a regression the proposer can request a reversal from the current artifact. The builder receives the task without the earlier results. A proposer may ask the evaluator to examine hand anatomy. Its expectation that increasing denoising will improve anatomy stays out of the evaluator’s context. The lesson cannot overwrite observations.

**R3 · Contract · Directed context.** For `clo change`, the caller controls the instruction and any deliberate context, including a prior lesson. Optimus passes both to the builder unchanged. R1 limits what Optimus adds and what the builder can retrieve through tools and files. It does not restrict what the caller chooses to say. Optimus neither retrieves history for the builder nor calls a proposer to rewrite the request. This exception gives no other role access to the raw request.

**Acceptance.** Submit the same instruction at the same revision with and without a caller-supplied implementation lesson. Only the first builder receives the note. Both receive the original instruction and neither receives automatically retrieved branch history.

## Domain plugins

**P1 · Essential · Domain expertise.** A plugin can contribute expertise to each role, execute the artifact and report observations without replacing the loop. Verify these capabilities against the [plugin contract](plugin-contract.md), which also spells the Python interface a plugin implements.

## Rubric and observations

**M1 · Contract · Rubric.** Each branch carries a rubric document. An absent initial rubric means zero questions. A draft starts from the branch rubric. The operator may edit it before submission. Freeze the effective rubric for each try. During optimization the proposer may add questions and summaries between tries within the mandate, without removing or changing existing ones. Git history identifies which rubric applied. Neither rubrics nor goals have separate version numbers. The caller fixes the target and the question and summary definitions it uses at submission. Proposer additions inform exploration only. Planning guidance should favor neutral questions about observable properties over questions suggesting a result. This is advice for authors, outside the Check stage.

Each output retains its own observations. A measurement about the execution applies once, regardless of output count.

**Acceptance.** A caller can distinguish an empty rubric, a newly added question, an unavailable answer, an available empty string, false and numeric zero. A failed analyst leaves each affected requested answer unavailable. Earlier answers remain unchanged. A submitted rubric cannot be edited by the builder.

**M2 · Essential and contract · Summaries.** The rubric declares each requested summary by question ID, subject scope, grouping and operation. Optimus computes only those summaries from stored answers for any try, including a directed change. Support counts of available answers, fractions meeting a supplied predicate, medians of numeric values and ranges (maximum minus minimum) of numeric values. A fraction uses available answers as its denominator. For an even count the median averages the two middle values. Report total, available and missing counts alongside the result. Zero available gives count zero and no fraction, median or range. A plugin measures anything richer, such as variation across samples, as a question of its own.

**Acceptance.** For values 0, 4 and unavailable, a directed try with a rubric requesting the median and fraction above zero shows 2 and 1/2 with coverage 2/3. The original answers stay intact. The card shows no preference, rank or goal verdict. During optimization a direction such as minimize informs planning and any declared condition. It confers no adoption preference. A rubric without summaries produces none. This keeps measurement independent of the purpose for which it is used.

## Search decisions

**S1 · Essential · Stopping.** Optimus ends the search when the target is met or the caller’s finite try budget is exhausted. The proposer may end the search earlier for a stated strategic reason, including lack of promising directions. That decision makes no claim of success. The caller can interrupt work under F3.

Each started try uses one slot. Check retries, repairs, samples and a strategic stop before another try use no additional slot. On continuation, count only completed and abandoned members. A halt, an interrupt or a crash leaves the in-flight try uncounted and writes no accounting commit. This keeps partial candidates out of Git.

**Acceptance.** A limit of two permits one abandonment and one completion, then no third try. The end commit distinguishes budget exhaustion, target attainment and strategic stop. It reports target status independently, including when the last allowed try meets the target. An interrupt leaves no end commit.

**S2 · Contract · Applying a selection.** For any finished, unapplied optimization, including integration, expose the starting revision and completed member revisions with their evidence. How a revision is chosen and who chooses it are outside Optimus’s scope. Optimus leaves the target unchanged until the caller supplies a selection. It verifies membership and applies the specified revision under G1 and G3. Selection alone is no evidence of improvement.

**Acceptance.** Refuse an unfinished or already applied optimization. A caller can supply an earlier completed member, an unscored completed member or the starting revision. An abandoned try or unrelated revision is refused without changing the target. If every try was abandoned, only the starting revision is available. No selection is inferred from the latest try, scores or stop reason.

**S3 · Essential and contract · Target evidence.** Only a caller-supplied target authorizes a judgment of attainment. A qualitative goal alone guides exploration. Freeze the conditions before search so later discoveries cannot redefine success.

| Condition | Authority and evidence | Acceptance |
|---|---|---|
| Mechanical | Optimus evaluates the caller’s predicate against the named rubric summaries. | A median below ten seconds is reproducible from the recorded values. An unavailable required summary cannot satisfy the predicate. |
| Interpretive | The evaluator answers the stated condition from this try’s evidence and any explicitly required reference. It cites the observations or explains why it cannot judge. | A qualitative condition such as a sense of isolation can be inconclusive. The evaluator sees no predicted effect or unrelated search history. |
| Combined | Optimus combines condition results from the same completed try. | All required conditions must be met on that try. A failed condition means unmet. Otherwise missing required evidence means inconclusive. |

**Acceptance.** Store the condition results and evidence with each applicable completed try. With no conditions report no target. With a target but no assessable try report inconclusive. Abandoned tries have no verdict. The end record cites the last completed assessment, if any. A failed interpretive evaluation leaves its condition inconclusive without invalidating available mechanical results. Later sampling or applying a different revision cannot change it.

**S4 · Contract · Relative targets.** When a condition requires comparison with the starting artifact, Optimus runs that pinned revision once before the first try with the applicable rubric, inputs and execution settings used for comparison. Store its observations, settings and evidence references in the optimization start. This reference execution uses no try slot and is reused on continuation. No caller-supplied baseline observations are accepted. Absolute targets and searches without a target incur no reference execution.

**Acceptance.** For a requested 20% time reduction from a measured ten seconds, eight seconds satisfies the condition. Refuse to start if a required reference is missing or the requested comparison is undefined. Report the reason before spending a try. A relative condition cannot silently become an absolute one.

## Git and evidence contract

**G1 · Essential and contract · Durable history.** Git commits are the sole durable state of the optimization. The operator can clone the repository and reconstruct the following records from retained branches or merged ancestry without logs, local outputs or a conversation. Record kinds and identities are machine-readable. Each record identifies its kind, from a closed set. Records and envelopes carry no schema version: nothing older is ever read, and a repository in an older format is recreated. Commit identity, parents, time and tree may come from Git itself. The table specifies product content, independent of its encoding.

| Record | Tree and ancestry | Required recorded content |
|---|---|---|
| Project setup | Initial commit on `main` | Project and platform manifest. No try. A project is recognized by the manifest at its fixed path on any branch tip, so no branch name is special. |
| Change or completed optimization try | One child of the pinned tip or preceding member. Exact executed artifact, declared supplied files and effective rubric, including additions and deletions | Try ID, parent, optimization ID and ordinal if applicable, request, supplied input identities, hypothesis when supplied, intervention and criteria, execution identity and attempt counts, effective sample settings and actual counts, plugin and measurement provenance, output identities, typed observations with availability, evidence references, measurement failures, lesson or reason absent, any reference commit and applicable condition results with supporting evidence. Diff is derived from the parent. |
| Optimization start | Empty commit on `optimize/<id>` from the recorded target tip | Optimization ID, target branch and starting SHA, goal, conditions, scope, budget and effective controls, initial instruction if present, input and reference identities, pending rubric additions and context needed to continue. For relative targets include S4’s reference measurements and provenance |
| Abandoned member | Empty child retaining its parent’s tree | Optimization ID, try ID and ordinal, request, hypothesis if available, applicable criteria and proposed rubric additions, failed stage, reason, bounded diagnostic, attempt counts and evaluator lesson when available. No rejected edit or output. |
| Optimization end | One empty commit on the optimization branch after the last member, or directly after start if none ran | Optimization ID, stop reason, strategic explanation when applicable, try counts, target status and supporting evidence or references to the assessed member and conditions. Explain insufficient evidence. |
| Selection, when needed | Child of the end commit restoring the chosen artifact including its required versioned inputs while retaining the latest accepted rubric | Optimization ID and chosen SHA. No new evaluation or sample. |
| Adoption | `--no-ff` merge onto the recorded target. First parent is the pinned target and second is the end or selection commit. | Optimization ID, end SHA, caller-selected SHA and integration source if applicable. The end commit retains the original search assessment. |

**Acceptance.** A directed change has no optimization ID or search verdict. Each optimization candidate starts from the latest retained artifact, including a regression. An abandonment leaves the artifact unchanged. Carry accepted rubric additions from abandoned members in their records until the next completed member or selection materializes them.

A clone with the optimization branch can identify a finished search before adoption. Apply writes a selection commit only if the artifact, inputs or latest rubric require a tree change. Even choosing the starting revision produces a merge. After adoption the first-parent target history shows one optimization card. Following the second parent to the start reveals all members even after branch cleanup. Only completed and abandoned members count as tries.

**G2 · Contract · Content and evidence.** Before submission, callers can identify the request, configured project inputs, proposed rubric and other text destined for Git. Git records the content specified in G1. It never stores generated execution outputs, credentials, agent transcripts, private reasoning, raw SDK replies or operational logs. Declared project inputs are distinct from generated evidence. The measured diff is the change description when no narrative exists. Never fabricate missing text.

**Acceptance.** A reference identifies the originating revision or try, execution, local evidence location and applicable sample and output IDs. Local evidence carries integrity information. Readers report missing, unreadable, unsupported and mismatched evidence distinctly. Reject paths escaping the evidence location. A fresh clone still displays recorded observations and lessons if every local output is absent. Losing a file cannot change the measured answer. This prevents accidental substitution of evidence.

**G3 · Contract · Branch safety.** Pin the target before work. Never switch the operator’s checkout, overwrite unrelated changes or silently update another checkout. Refuse a missing target, unsafe dirty checkout, target in use by another worktree or competing project operation with a distinct reason. Only one active operation that writes project or evidence state may own the project at a time, and `clo run` counts as a writer because it writes evidence. Read-only inspection remains available. An apply, or a change that adds a try to a target, onto a target checked out in the project’s own checkout updates that checkout only when it is clean and says so in its result. A dirty checkout is refused with a distinct reason. An existing unmerged optimization branch reserves its target even after search ends. Apply releases the reservation. To discard work the caller deletes the inactive, unmerged optimization branch. This releases the target and relinquishes the unmerged history. Optimus creates no discard record or archive.

**Acceptance.** A caller racing a second writer receives a busy result. If an external writer moves the target, refuse publication with `TARGET_MOVED`, identify expected and actual tips and preserve the optimization history. Never reconcile automatically. Only a directed change or a caller-selected result can update its named target. An inactive branch without an end commit can be continued. A finished branch can be applied. Deleting a fully merged optimization branch leaves the adoption history intact. These guarantees protect user work even when another Git client ignores Optimus.

## Failures, bounds and continuation

**F1 · Essential · Candidate integrity.** Optimus decides whether to retry, repair, abandon or halt from plugin-reported facts and configured limits. The builder performs only authorized corrections. Before each candidate execution the Check stage enforces surface and syntax rules followed by applicable domain validation. No plugin may waive the framework rules. Inspect new files, deletions and modifications. A rejected candidate returns actionable objections to the builder. A mechanically unusable execution may return failure details for repair. A low score alone cannot trigger repair. Each changed repair passes the Check stage again. An unchanged repair consumes a repair turn without another execution.

**Acceptance.** At most the configured number of Check retries follows initial inspection of a candidate. Repairs have their own cap and each repaired candidate starts a new Check allowance. Each real execution gets a distinct attempt identity and output location. A reviewer modifying the worktree after execution begins cannot change the revision subsequently recorded. An empty edit requires an explicit unchanged request. The operator pays for bounded work and retains the candidate actually evaluated.

**F2 · Contract · Failure classification.** The operator and caller observe the following outcomes. Classification depends on which work succeeded and whether retrying the same intervention makes sense. A failed interpretation must not erase usable evidence.

| Condition | Observable outcome and acceptance |
|---|---|
| Invalid input or unsafe project state | Refuse before work, identify field or conflict and correction. Leave refs and outputs untouched. |
| Builder cannot supply a valid candidate within bounds, or Check or repair allowance exhausted | Abandon. A change returns `change_abandoned` without a commit. Optimus writes G1’s abandoned member and may continue within limits. Discard rejected work and temporary outputs. |
| No valid proposal after bounded attempts, unavailable infrastructure, authentication failure, broken stream or deadline before usable output | Halt with stage, classified cause and recovery guidance. Do not turn infrastructure failure into a bad experimental result. |
| Usable output with missing measurements, partial observation failure or failed lesson | Commit the completed try with available evidence and explicit gaps. Report unscored when no requested measurement succeeded, and distinguish a deliberately empty rubric. Halt before further work if infrastructure remains unavailable. |
| Failure to persist a completed result or finish a merge | Halt or report the target conflict. Identify the last durable commit and any retained evidence. Never announce a commit that did not land. |
| Operator interrupt | Stop further work, discard the uncommitted candidate and its temporary outputs, keep completed records and report interruption. No abandonment marker or automatic completion merge. |

**Abandonment lesson.** Once Optimus has decided to abandon, the evaluator interprets any meaningful diagnostic evidence. Without diagnostics there is no evaluation call. A missing or failed lesson never blocks the abandonment record. The evaluator cannot grant another repair or change the outcome. For a directed change, return any lesson in the structured error without making a commit.

**F3 · Essential · Continuation.** The caller can interrupt a running operation with SIGINT. An orderly stop reports its cause. After abrupt process loss, identify an unfinished operation without inventing a cause. A caller can identify an unfinished optimization by ID, inspect its original inputs and completed members, and explicitly continue it after resolving a halt or interrupt. Verify target and recorded inputs first. Resume from the last durable artifact, using recorded evidence and remaining limits. Never resume a partial edit or require the original conversation. A finished optimization cannot resume search. If apply fails after the end commit, preserve that commit and retry adoption without repeating tries or writing another end.

**Acceptance.** Interrupt after a completed member while the next is running. Reopen from Git, locate the same optimization, preserve the completed member and calculate the remaining slots from recorded members under S1. A changed target blocks continuation. Missing required external inputs block continuation until the caller supplies matching inputs. An interrupted search retains its target reservation until application or discard under G3. A change interrupted before commit can be submitted again independently. This makes restarting safe without treating process memory as durable state.

## Caller contracts

The [caller contract](caller-contract.md) spells the requests, results, records, events and closed sets these requirements describe, and the [plugin contract](plugin-contract.md) spells the plugin side. Neither states behavior that this document does not own.

**C1 · Contract · Discover and validate.** A caller can request JSON Schema without importing Optimus or invoking a model. Include the manifest, policy, rubric, operation inputs, effective controls and the active plugin’s declarations. Expose valid reductions and incompatible combinations so callers can build forms and validate requests before submission.

**Acceptance.** A client renders a boolean question, a bounded number, categorical text and a minimize objective from the published schemas. Validation returns field paths, codes and corrections for invalid combinations before submission. The same input cannot validate against the active configuration and then fail because the CLI applied a different default. Callers need no hand-maintained copy of domain models.

**C2 · Contract · Results.** In JSON mode (`--output json` or `-o json`) emit one final success document on stdout. For errors provide a final structured error on stderr with no success document. Progress uses separately identifiable event envelopes and never interleaves with the stdout document. All envelopes include operation, request or run identity where assigned and disposition. Record kinds, stop reasons, target statuses and error codes are closed sets published in the schemas, and error codes share one letter case. Include branch and pinned revision, optimization and try IDs, resulting commit or merge SHA, counts, warnings, evidence references, stop reason, target status and selection as applicable. Errors include a stable code, stage, message, retry or continuation guidance and last durable identity when available. The error of an abandoned change also carries its lesson when one exists.

**Acceptance.** Exit 0 means the requested operation succeeded. Distinguish a finished search without a supplied selection from a merged result, even when the caller adopts the starting artifact. Exit 1 denotes refusal or directed abandonment, 2 a halt and 130 operator interruption. A caller can distinguish `RUN_IN_PROGRESS`, `TARGET_MOVED`, invalid input, missing branch and unsafe checkout without parsing prose. A missing final result after process loss requires reconciliation against Git. This protects automation from ambiguous success.

**C3 · Contract · Progress.** Publish an ordered machine-readable stream separate from the final result. Every event identifies its kind, run, sequence and time, plus optimization, try, attempt, sample and output IDs when applicable. The following are required event meanings. Wire spelling is negotiable.

| Event family | Required payload and timing |
|---|---|
| Operation started, try started, proposal ready | Target and budget, try ordinal, then request and available hypothesis before building |
| Build, Check objection, repair | Phase, affected paths when known, the in-flight candidate diff as a transient payload that is never committed, objection or failure category, round and remaining allowance |
| Execution started, sample or output available, observation available | Attempt, requested and actual progress, subject and provisional evidence reference or answer as available from the plugin |
| Evaluation completed, try committed, try abandoned | Lesson or gap, durable SHA after publication, or failure stage and reason with marker SHA when applicable |
| Search ended, selection applied, halt, interrupt | End SHA, stop reason, target status and evidence on finish. Selected SHA and merge SHA on apply. Last durable reference and continuation status on halt or interrupt. |

**Acceptance.** A caller can query project activity without probing a private lock file, show a live try, distinguish repairs from new tries and reconcile tentative progress with the commit. A late subscriber can reconstruct durable outcomes without event replay or a private filesystem layout. Per-output events precede the final batch result when the plugin declares incremental delivery. Operation status remains active until cleanup finishes. This allows safe cancellation and accurate progress.

**C4 · Contract · Additional samples.** A caller can request N more samples at a recorded commit using O4. Resolve the artifact and rubric at that revision. Return a distinct batch ID, requested and actual counts, sampling inputs, per-output results and references discoverable locally by revision. Retain earlier batches. Continue the sample sequence where supported, reporting limitations such as a single realization when no seed input exists.

**Combined view.** A caller may ask O4 for a combined view: the rubric’s declared summaries, computed under M2 over the try’s recorded answers plus the answers of the batches it names at that revision. The view is read-only. Optimus computes it on request, never stores it and never lets it replace a recorded aggregate. For each summary it reports every contributing source with its total, available and missing counts. Answers combine only where question and measurement context are equivalent (N3). A named batch whose local evidence is missing, unreadable, unsupported or mismatched is reported distinctly and left out, never counted as zero.

**Acceptance.** Request two more samples from an earlier try after a later merge. The caller can distinguish original and additional evidence, identify any reused observation and display partial failures. No historical aggregate, selection, budget, goal identity or Git ref changes. A combined view over the original and the new batch shows each declared summary over both with each source’s counts, while the recorded aggregate and the earlier batches stay as they were. This separates additional evidence from the original decision.

## Operational quality

**N1 · Essential · Bounded work.** Show effective try, Check retry, repair, model-turn and time limits before work. Apply deadlines to agent, execution and observation work, including retries. Each limit must have an observable outcome when exhausted.

**Acceptance.** A reviewer simulates a model repeatedly omitting a structured response, a stalled execution and an analyst that never responds. Each phase ends within its declared bound, reports the limiting condition and follows F2. No runaway internal retry loop may keep a run active indefinitely. Bounds protect operators from silent cost and latency escalation.

**N2 · Contract · Observability.** Report model, elapsed time and token usage by role. Show cost when the SDK supplies it. Identify missing usage data explicitly. Keep credentials, full prompts, raw replies and project contents out of operational logs.

**Acceptance.** For a run with a repair and an analyst call, the operator can see how much time and how many tokens each role used, including retries. Missing cost does not appear as zero. This makes the cost of repeated work visible.

**N3 · Essential · Reproducibility.** Given the same recorded inputs and observations, the same requested mechanical reductions and budget accounting must produce the same results. Identify artifact and rubric revision, relevant model and execution settings, supplied input identities and realized sampling inputs when available. Identify unavailable or external dependencies explicitly. Record each decision against the evidence available then. Identify the plugin and each measurement by package name plus source commit or installed revision. A version number is never recorded. Do not promise identical stochastic outputs, model judgments or a replayable environment when external assets have changed.

**Acceptance.** A reviewer recomputes M2 from a clone, identifies the exact artifact used for an earlier selection and can tell whether a rerun uses the same inputs. Two outputs with identical bytes can share measurement work only when question and measurement context are equivalent. Preserve both identities and sample multiplicity. This makes the limits of reproducibility visible.

**N4 · Essential · Portability.** A second plugin must be able to optimize a non-image artifact with the same operations, responsibility boundaries, failure semantics, history and caller contracts. No image files, node vocabulary, visual analyst, seed controls or specialized UI are prerequisites.

**Acceptance.** With a program plugin’s guidance, the proposer requests a change within a declared source file and the builder implements it. The plugin runs executable tests and reports typed results and duration. The operator can minimize duration subject to required results, inspect a failed execution and select a revision using the same product vocabulary. The framework requires no domain-specific choice of tactic or score. This guards against designing only for the first consumer.

## Product evidence and acceptance

A feature review names the applicable requirement IDs, evidence and any untested guarantee. The following scenarios exercise interactions that isolated requirements cannot establish. Scripted agent responses can establish contracts and control flow. They cannot establish the quality of a proposed change.

| Scenario | Exercise | Required observation |
|---|---|---|
| A1 · Directed work | Submit an edit with four samples, zero rubric questions and a project default objective. | One change card, actual diff, each output and any lesson. No injected objective, automatic aggregate, optimization or eligibility. |
| A2 · Information flow | Place unique markers in a prediction, history, rubric and private builder explanation. Attempt to retrieve them through permitted tools, aliases, attachments and later turns. Make the repair differ from the plan. | Only authorized contexts see each marker. The evaluator uses the executed diff, identifies the discrepancy and can report that the intended intervention was never exercised. The proposer receives the lesson. |
| A3 · Partial evidence | Use a zero, a false answer, a missing output and a later question. Declare a summary in the rubric and request additional samples after selection. | Per-subject records distinguish each case. The historical comparison retains its original denominator, rubric and selection. |
| A4 · Selection and history | Complete a useful try, add a question, abandon another try and regress on the last. Choose the first. Delete the fully merged optimization branch and clone. | One merge card expands to three members. The chosen artifact and latest rubric coexist. The first try has no retroactive answer. Failed edits and local outputs are absent. |
| A5 · Finished before adoption | Exhaust the budget, reopen the project and later apply the starting revision. | The end explains the stop while the target remains unchanged and reserved. The later merge identifies the starting revision without changing target status. |
| A6 · Interruption and contention | Interrupt during repair, attempt a competing run, resume and move the target externally before apply. | No partial candidate is adopted, no completed work is repeated, and the moved target remains untouched. The caller can locate the finished, unapplied optimization. |
| A7 · Integration | Use a source whose conditions conflict with an existing rubric question on the target. Resolve it, supply a selection and inspect both histories. | No silent rewording, source replacement or squash. The operator can identify the reference, new evidence and applied revision. |
| A8 · Portability | Repeat the directed and delegated paths with N4’s executable program. | An independent caller can render the relevant forms and results without assumptions about images or a primary metric. |
| A9 · Discard | Finish a search, attempt another submission on its target, then delete the unmerged optimization branch. | The conflicting submission is refused until deletion. The target is then available without a merge or archive. |
| A10 · Failed intervention | Exhaust repairs with a diagnostic. Repeat with an unavailable evaluator. | Optimus records abandonment in both cases. Only the first record has the diagnostic lesson. Neither grants another repair or a target verdict. |

**E1 · Essential · Live comparison before full role authoring.** Before completing the domain guidance for all roles, compare a minimally functional independent-role loop with the single-conversation Optimus baseline, tagged `pre-roles-baseline` (commit `f1bfbe4`), or an identified behaviorally equivalent revision. Use an explicitly authorized endpoint and a real workload. First demonstrate separately that an allowed edit can measurably affect the outcome. Keep the calibration edit and exact repair out of both agents’ requests and accessible history.

Use the same starting artifact, domain, goal, model where supported, measurement method, sampling conditions and equal work budgets. Run each arm at least once. Identify revisions and any differences in available context, model settings, evaluation or limits. Where record formats differ, compare outcomes using the same underlying evidence. Keep the original results visible.

**Acceptance.** The reviewer receives the submitted problem, calibration evidence, the full ordered sequence of attempts in each arm including abandonments, results against the starting point, whether each intervention occurred, how feedback affected later tries, observed outcomes, failures, elapsed time and N2 cost accounting for both arms. Mark unavailable cost and uncontrolled differences. Compare whole sequences under equal budgets. Final revisions alone can hide useful intermediate results or subsequent regressions. Report unsuccessful runs. Record whether the evidence supports proceeding, revising the task or guidance, or repeating an inconclusive comparison. The result sets product limits under Q1. It does not reopen R1. A scripted repair, a workload unaffected by permitted edits or a single arm leaves the gate open. One paired run demonstrates feasibility only. No superiority claim or fixed improvement threshold follows from it.

## Design basis

These choices reconcile earlier designs. Historical implementations establish behavior and limitations. They do not establish that one role arrangement performed better, which is what E1 measures. Commits are cited so a reader can retrieve the originals.

| Difference | Basis and disposition |
|---|---|
| Single experimenter versus independent responsibilities | The product keeps the original separation of responsibilities: the architecture and ADRs at `3e068cc` (ADR-0005 Check ownership, ADR-0006 role execution, ADR-0010 explicit outcomes) separate planner, patch proposer and evaluators. Role names map planner to proposer and patch proposer to builder. Later simplification collapsed them into one conversation, recorded in ADR-0013 and implemented at `pre-roles-baseline`. That change also removed two properties R1 restores. The earlier evaluator lacked the diff, and it saw the builder’s rationale. One evaluator now covers success and failure. The current SDK remains the runtime. |
| Historical role prompts versus domain capabilities | The domain design at comfy-opt `52f04ce` (`docs/agent-design.md`) shows the intended contributions: planning strategy, interpretation of whether an intervention occurred, and failure responsibility. Its implementation and effectiveness were incomplete. P1 requires working expertise without mandating a taxonomy or prompt format. |
| Broad file access | At `pre-roles-baseline` read and search cover the whole worktree even where edits are restricted, so the rubric and Git history are reachable. R1 requires demonstrated information limits. The tool-visibility behavior of the SDK is recorded in [architecture](architecture.md) and the permissions research. |
| Try identity, scoring and operations | The operation model replaces the policy hash, weighted blend and unconditional eligibility of the existing products. The rubric declares summaries for both directed and delegated tries. Only optimization judges them. `run` measures only what the rubric requests, so an empty rubric yields outputs and no answers. A request to stop on all required conditions becomes S3’s evidence-based target. |
| Selection and directed context | The caller owns both decisions. R3 and S2 let callers use manual or automated workflows without imposing a selection or context-gathering policy on every caller. |
| Search authority and completion | The proposer does not judge the target, and completion is not coupled to merge. S3 separates mechanical conditions from interpretation. G1 preserves the stop evidence even when the caller never applies a revision. |
| Branch and consumer behavior | Explicit membership, selection, integration and merge history replace squash-and-delete. The caller needs behind this are machine-readable forms, directed first work, evidence discovery, cancellation and live updates. Additional samples are local evidence under O4. They never revise a commit. |
| Failure handling | The executed-tree guarantee and preservation of usable output stay (ADR-0012). Failure to produce a viable plan halts, because without a proposal there is no candidate to blame and retrying unchanged input cannot succeed (ADR-0009 at `3e068cc`). A failure to produce a lesson after execution leaves a recorded result. |
| Purpose and limits | The non-goals follow the operator’s scope decision. Cross-project inquiry belongs to a higher layer, described in [the discussion notes](discussions/VISION.md). It is not required for a bounded optimization. |

## Open questions and risks

Recommendations describe the proposed default where a requirement needs one. They do not authorize implementation work.

| ID | Question or risk | Options and recommendation |
|---|---|---|
| Q1 | Can bounded retries and independent roles meet acceptable cost and latency? | Set limits from estimates or use E1’s measured results. Recommend the comparison first, followed by explicit product limits if justified. Include all role calls and repairs. Do not remove an information boundary to meet an unmeasured target. |
| Q2 | Which project-setup and plugin-validation commands survive `clo start`? `clo init`, `clo scaffold` and `clo scaffold-check` exist today and no operation above covers them. | Open. Decide separately. Until then they stay as they are. |
