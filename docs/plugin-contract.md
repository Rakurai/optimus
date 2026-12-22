# Optimus domain plugin contract

This contract defines the capabilities and data exchanged by a domain plugin and Optimus, and the Python interface a plugin implements. The [product requirements](PRD.md) own the roles, information limits and failure semantics it relies on. [Adapter interface](adapter-interface.md) describes the adapter API as implemented today, which this contract replaces. The earlier API carries no obligation to be preserved. The interface tables and signatures below name the members of the Python types a plugin exchanges with Optimus. The measurement data tables further down give meaning, and the spelling tables name the keys the fixtures use. How a caller sees these shapes in its schema is outside this document.

## P1 · Capabilities

Required capabilities apply to every plugin. Optional capabilities apply when advertised. Verify each applicable row against a real artifact and inspect the information delivered to each role.

| Capability | Level | Plugin supplies | Optimus guarantees | Acceptance |
|---|---|---|---|---|
| Describe the domain | Required | Artifact identity, editable surface, required inputs, configuration, measurements and execution controls | Publishes the effective configuration and restricts edits to the intersection of plugin and operator permissions | A caller can validate a request before starting work. |
| Advise the proposer | Required | Feasible interventions, constraints and observable effects | Makes planning guidance available to the proposer. The caller’s target remains fixed. | The proposer can describe a feasible change and relevant evidence without domain rules in Optimus. |
| Support the builder | Required | Artifact conventions, permitted operations and implementation guidance | Delivers the prescription and relevant guidance within the effective surface | The builder can implement a prescribed edit without access to the proposer’s reasoning. |
| Validate the candidate | Required | Domain validity rules and actionable objections | Enforces surface and syntax rules before domain validation. Owns Check retries. | An invalid artifact produces a specific objection. Poor measured performance never becomes a Check objection. |
| Execute | Required under `hook` | Candidate execution, usable outputs, failure facts, sample and output identities | Assigns each execution a distinct attempt and evidence location. Decides repair, abandonment or halt. | A repair that executes again cannot overwrite earlier evidence. |
| Observe | Required under `hook` | Typed answers to supported questions, or reasons for missing answers, with subject identity and provenance | Preserves observations and computes only rubric-declared summaries | Missing values and zero survive independently. An empty rubric still produces output records. |
| Advise the evaluator | Required | Meaning and limitations of measurements, diagnostic context for failures | Provides the executed diff and relevant evidence independently of builder rationale and predicted effect | The evaluator can distinguish an intervention that never ran from one that ran and disappointed. |
| Retain local evidence | Required | Native evidence layout, references and integrity information for retained outputs | Associates references with the originating try or execution. Keeps generated outputs outside Git. | A reader can verify an output or report unavailable evidence without changing a recorded answer. |
| Declare execution mode | Required | `hook` or `agent` execution in the description (P3) | Commissions an executor and observer only under `agent` (O4, R1) | A caller can read the mode and its runtime requirement before work. |
| Equip agent roles | Optional, `agent` only | Skills, tool connections with pinned references and permitted actions, environment names and instructions for the executor and observer (P2) | Applies a declaration only as P2 and R1 allow. Enforcement is pending E2. | A declaration alone launches no server. |
| Verify agent execution | Required under `agent` | A deterministic check of the host call record against the assignment and retained evidence (P3, A11) | Writes the host call record. Reports usage by role (N2). | A capture that was altered or is incomplete is not reported as verified. |
| Discover resources | Optional | Native import, catalogs, runtime discovery, defaults and examples | Exposes declared choices without embedding domain-specific discovery rules | A caller can distinguish supported settings from unavailable resources. |
| Extend role guidance | Optional | Reversal strategies, typical failure patterns, variation across samples, detailed diagnostics | Routes guidance to the applicable role under the same information limits | Advice cannot change a target, authorize a retry or end the search. |
| Control sampling | Optional | Seed controls, realized seeds, sampling mode and continuation behavior | Passes requested sample count independently of goal identity | A caller can reconcile requested and actual sample counts, including a single possible realization. |
| Report incremental results | Optional | Sample, output and observation progress as available | Correlates provisional events with final execution identities | A caller can match an early output to its final record. |
| Analyze an image | Optional | Independent answers from one image and applicable questions, with optional commentary | Withholds search strategy, predictions and desired answers from the observer | Analysis failure leaves affected answers unavailable without discarding the image. |
| Reuse measurements | Optional | Equivalent subject content, question and measurement context | Preserves individual output identities and multiplicity | Identical images can share analysis while remaining two outputs. Changed questions invalidate reuse of affected answers. |

## P2 · Authority at the interface

| Party | Owns | Boundary |
|---|---|---|
| Caller | Draft editing, display, attachments, request context, reference selection and adoption policy | Different callers can adopt different revisions from the same recorded tries without changing the target assessment. |
| Plugin | Domain expertise, native import and runtime discovery where supported, validation, execution, measurement and local evidence format | Guidance is advisory. Domain facts cannot grant wider access, impose a ranking or decide when to stop. |
| Optimus | Role isolation, sequencing, bounds, records, declared summaries, mechanical conditions and termination | Reports candidates, observations, summaries, stop reason and target status. The evaluator interprets qualitative conditions. The caller chooses what to adopt. |

## Plugin interface

A plugin is one Python class that implements `DomainPlugin` and, according to the `execution` it declares, either `HookExecution` or `AgentVerification`. Each other required capability in P1 is a method of one of them. An optional capability is a method of `OptionalHooks` that the class may also define, and its presence declares the capability. Where a capability needs no method, the table says which field carries it.

All hooks are synchronous. Optimus calls each from a worker thread under the deadline in N1 and treats a call that outlives it as an infrastructure failure. Synchronous hooks keep a plugin free of an event loop. Optimus cancels by abandoning the thread, so a plugin tolerates a call that is abandoned while its own work continues. A plugin that can stop that work defines `cancel`. A later call can start while an abandoned call is still stopping, because Optimus does not wait for `cancel` or for the thread. A plugin therefore tolerates two calls in flight, or serializes them itself. The deadline covers the whole call, including every sample in an `execute` call, and the plugin budgets within it. A hook never receives the operator's checkout, credentials meant for other roles or search context beyond its table row (R1).

```python
from collections.abc import Callable, Mapping, Sequence
from typing import Literal, Protocol

Role = Literal["proposer", "builder", "evaluator"]


class DomainPlugin(Protocol):
    def describe(self) -> DomainDescription: ...
    def guidance(self, role: Role, context: GuidanceContext) -> str: ...
    def check(self, diff: str, context: CheckContext) -> Sequence[Objection]: ...

class HookExecution(Protocol):
    def execute(self, request: ExecutionRequest) -> ExecutionResult: ...
    def observe(self, request: ObservationRequest) -> Sequence[Observation]: ...


class AgentVerification(Protocol):
    def verify(self, request: VerificationRequest) -> Sequence[Verification]: ...


class OptionalHooks(Protocol):
    def discover(self, topic: str, environment: Mapping[str, str]) -> ResourceCatalog: ...
    def extend_guidance(self, role: Role, context: GuidanceContext) -> str: ...
    def execute_incrementally(
        self, request: ExecutionRequest, on_event: Callable[[ProgressEvent], None]
    ) -> ExecutionResult: ...
    def analyze(self, request: AnalysisRequest) -> AnalysisResult: ...
    def cancel(self, execution_id: str, environment: Mapping[str, str]) -> None: ...
```

### Hooks

| Hook | P1 capability | Level | Optimus calls it | Inputs | Returns |
|---|---|---|---|---|---|
| `describe` | Describe the domain, Declare execution mode, Equip agent roles | Required | Once per operation, before any other hook, so a request can be validated first (C1) | None | `DomainDescription` |
| `guidance` | Advise the proposer, Support the builder, Advise the evaluator | Required | Once per role per operation. Optimus may cache the text for that operation (R1, R2). | A role and `GuidanceContext` | Plain text for that role. Empty text is valid. |
| `extend_guidance` | Extend role guidance | Optional | At the same cadence as `guidance`. Optimus appends the text after the `guidance` text for that role. | As `guidance` | Plain text |
| `check` | Validate the candidate | Required | After Optimus's surface and syntax rules pass, once per Check round (F1) | Diff of the candidate against its parent and `CheckContext` | Zero or more `Objection`. An empty sequence passes. |
| `execute` | Execute, Retain local evidence, Control sampling, Reuse measurements | Required under `hook` | Once per attempt (F1). Not called under `agent`. | `ExecutionRequest` | `ExecutionResult` |
| `execute_incrementally` | Report incremental results | Optional | In place of `execute` when present | `ExecutionRequest` and a callback that takes `ProgressEvent` | `ExecutionResult` |
| `observe` | Observe | Required under `hook` | Once per execution, after `execute`, for the `run`-source questions. Not called under `agent`. | `ObservationRequest` | One `Observation` per requested subject and question. An empty rubric still reaches the hook with no questions. |
| `verify` | Verify agent execution | Required under `agent` | Once per execution, after the observer, with the host call record (P3) | `VerificationRequest` | One `Verification` per subject it can scope, in the states below |
| `analyze` | Analyze an image | Optional, `hook` | Once per output that has `vlm`-source questions, after `observe`. Under `agent` an observer commissioned by Optimus answers those questions and `analyze` is not called. | `AnalysisRequest` | `AnalysisResult` |
| `discover` | Discover resources | Optional | On caller demand outside a try | A topic name and `environment` | `ResourceCatalog` |
| `cancel` | Execute | Optional, `hook` | Best effort, after an N1 deadline lapses or on interruption (F3), for the `execution_id` of the abandoned call. Optimus does not await it, applies no N1 deadline of its own to it, and ignores its outcome and any exception it raises. Under `agent` the executor is not a plugin call, so F3 cancellation of an agent job is not a `cancel` call and its spelling is pending E2. | An `execution_id` and `environment`, the variables declared for `execute` | Nothing |
| No method | Retain local evidence | Required | Under `hook`, carried by `ExecutionResult`: each `OutputRecord` holds an evidence reference and the plugin writes the files under the attempt's evidence directory (G2). Under `agent`, the executor writes the files and `Verification.evidence` references them. | | |
| No method | Control sampling | Optional | Declared by `sampling` in `DomainDescription`, reported by `SampleRecord` | | |
| No method | Reuse measurements | Optional | Declared by `reuse` in `DomainDescription`. A plugin that declares it sets `content_digest` and `measurement_context` on every `OutputRecord` and reports `reused_from` on an observation. | | |
| No hook | Native import | | Not part of the interface. A plugin's own import command serves callers. | | |

A hook raises an exception only for a fault it cannot express as a failure fact. Optimus records the exception type, never its text, and treats it as an infrastructure failure.

### Per-try call order

| Step | Hook | Condition | Repeats |
|---|---|---|---|
| 1 | `describe` | Always | Once per operation |
| 2 | `guidance`, then `extend_guidance` | A try with role calls. `clo run` has none (O4). | Once per role per operation |
| 3 | `check` | Before each execution of a candidate | Each Check round (F1) |
| 4 | `execute` or `execute_incrementally` | After Check passes | Each attempt, including a repair that changes the candidate (F1) |
| 5 | `observe` | After step 4 completes or fails | Once per execution |
| 6 | `analyze` | The rubric has `vlm` questions for an output | Each output, after `observe` |

### Execution modes and roles

| Aspect | `hook` | `agent` |
|---|---|---|
| Declared by | `execution: "hook"`, the default | `execution: "agent"` |
| Plugin protocols | `DomainPlugin` and `HookExecution` | `DomainPlugin` and `AgentVerification` |
| Executes the artifact | `execute` | An executor Optimus commissions after Check, through its equipment (P3, R1) |
| Answers `run`-source questions | `observe` | Not a plugin call. `verify` checks the facts the host call record and retained evidence support. |
| Answers `vlm`-source questions | `analyze`, when defined | An isolated observer Optimus commissions, through its equipment (R1) |
| Cancellation | `cancel`, when defined | F3. The spelling is pending E2. |
| Deterministic in both modes | `describe`, `check` and factual observation (P3). `guidance` and `extend_guidance` supply text and no judgment. | |
| Model required | No (P3) | Yes, for the executor and any observer (O4) |

The `measurement_context` string stays opaque in both modes. Under `agent`, a plugin that declares `reuse` includes in it the equipment `instructions` and every other setting that changes an observer's answer (N3).

### Per-try and per-run order, `agent`

| Step | Hook or role | Per try | Per run (O4) |
|---|---|---|---|
| 1 | `describe` | Once per operation | Once per operation |
| 2 | `guidance`, then `extend_guidance` | Once per role per operation | Not called, a run has no role calls |
| 3 | `check` | Each Check round (F1) | Not called, a run has no candidate |
| 4 | Executor | After Check passes, each attempt (F1) | Once per run |
| 5 | Observer | For questions that need one, with only the subject and its questions (R1) | The same |
| 6 | `verify` | After steps 4 and 5, once per execution (P3) | The same |

An empty rubric under `agent` still commissions the executor and calls `verify` (O4).

### Verification

| Type | Field | Meaning |
|---|---|---|
| `VerificationRequest` | `request` | The assignment: the `ExecutionRequest` without its `environment` |
| | `result` | The `ExecutionResult` with the outputs the executor retained |
| | `calls` | The host call record: every `HostCall` Optimus recorded for the execution (P2) |
| | `environment` | Name and value of each variable declared for `verify` |
| `HostCall` | `call_id`, `at` | Identity and time Optimus assigned |
| | `server`, `tool` | The logical server name and the tool called |
| | `arguments`, `response` | What was submitted and what returned, as recorded by Optimus and never by the agent. |
| | `sample_id` | The sample the call served, when known |
| `Verification` | `subject` | A `Subject` scoping the record by sample or output |
| | `state` | `verified`, `incomplete` or `contradicted` |
| | `reason_code` | Set when the state is not `verified`. The vocabulary belongs to the plugin. |
| | `message` | A bounded statement of the reason, never quoting a rubric question (F1, R1) |
| | `evidence` | `EvidenceReference` entries for the retained files compared |
| | `calls` | The `call_id` values of the `HostCall` entries relied on |
| `RoleUsage` | `role` | `proposer`, `builder`, `evaluator`, `executor`, `observer` or `readiness` |
| | `model`, `elapsed_seconds` | Model name and elapsed time |
| | `input_tokens`, `output_tokens`, `cost` | Each `None` when the data is missing, so a gap is explicit (N2) |

| State | Condition |
|---|---|
| `verified` | The host call record and the retained file digests agree with the assignment |
| `incomplete` | A link between an acknowledged job or retrieval and a retained file is missing. The plugin reports the gap and does not infer it. |
| `contradicted` | The record and the retained files disagree, such as an altered capture. Optimus excludes the subject and reports the reason (M2, F1). |

A verification state is a property of a `Verification` record only. It is separate from the execution outcome (`FailureFact`), from measurement availability (`Observation.availability`) and from file-evidence status (Missing, Unreadable, Unsupported, Mismatched). None of those types carries a state, and none implies one. Optimus writes `HostCall` and `RoleUsage`. A plugin only reads `HostCall` and never writes `RoleUsage`.

### Equipment

| Field | Presence | Meaning |
|---|---|---|
| `execution` | Always declared | `hook` or `agent`. A description that omits it is read as `hook`. `equipment` is present only when it is `agent`. |
| `equipment` | When `agent` | A mapping from an equipped responsibility, `executor` or `observer`, to an `Equipment`. The proposer, builder and evaluator are not equipped by this contract. |

| `Equipment` field | Presence | Meaning |
|---|---|---|
| `skills` | When any | Skill names the responsibility receives |
| `connections` | When any | `ToolConnection` entries |
| `environment` | When any | Variable names only. Values come from the operator and never appear in a description (R1, N2). |
| `instructions` | When any | Role-specific text. It carries no persona and no search context (R1). |

| `ToolConnection` field | Meaning |
|---|---|
| `server` | Logical server name |
| `reference` | Pinned reference of the server |
| `permitted_actions` | Opaque strings. Their values are pending E2. |
| `settings` | Server-specific restriction settings within operator approval (P2). Enforcement is pending E2. |

A declaration launches nothing, and a grant only narrows (P2).

| Pending E2 | Status |
|---|---|
| Grant vocabulary, the values of `permitted_actions` | Pending E2. Not spelled. |
| Capability-refusal spelling | Pending E2. Not spelled. |
| N1 submission caps | Pending E2. Not spelled. The F1 re-execution cap is settled in the caller contract. |
| Enforcement of a grant before dispatch, including parallel calls | Pending E2 and Q3. A plugin cannot rely on it. |
| Size bounds on `HostCall` arguments and responses, and handling of a secret that a tool argument carries | Pending E2. Not spelled. |

### Domain description

| Field | Presence | Meaning |
|---|---|---|
| `identity` | Required | Package name and source commit or installed revision (N3) |
| `surface` | Required | Paths the builder may change, before operator limits |
| `inputs` | When any | Each accepted input: name, `kind` (`file` or `directory`), destination path in the tree, allowed media types and whether it is required. A `directory` input accepts any number of files directly under its destination (O2). Each supplied file keeps its base name and no subdirectory is created. Two supplied files with the same base name are refused with a field-level error (O2). |
| `environment` | When the plugin reads any | Each variable: name, whether it is required, the hooks that receive it, and whether its value is a secret. Optimus passes a hook only the variables declared for it, in the `environment` mapping of that hook's input (R1). Under `agent`, a variable an equipped role needs is named in that role's `Equipment.environment` and `verify` receives the variables declared for it. Hooks share one process, so Optimus sets no process variable. A `secret` value is never recorded or logged (R1, N2). `cancel` receives the variables declared for `execute`, so it can reach the runtime it stops. `describe` receives none. |
| `configuration` | When any | Domain configuration declarations for the published schema, including any analyst endpoint (C1) |
| `row_kinds` | Required | Row kind declarations, below |
| `measurements` | When any `run` row kind | Each measurement: `measurement_id` and a human label |
| `execution_controls` | When any | Each control: name, type, default, bounds and units. Its limits stay within the N1 deadlines. |
| `sampling` | When the plugin controls sampling | `seeded` or `single_realization` |
| `reuse` | When the plugin reuses measurements | `true` |
| `execution` | Always declared | `hook` or `agent`. A description that omits it is read as `hook`. See Execution modes and roles. |
| `equipment` | When `agent` | `executor` and `observer` equipment. See Equipment. |

### Row kinds

| Field | Presence | Meaning |
|---|---|---|
| `kind_id` | Required | Unique within the plugin |
| `label` | Required | Human label a caller can show |
| `answer_type` | Required | `boolean`, `integer`, `float` or `text` |
| `source` | Required | `run` or `vlm` |
| `subject_scope` | Required | `execution`, `sample` or `output` |
| `measurement` | Required when source is `run` | A `measurement_id` from the description (M1) |
| `parameters` | When any | Each parameter: name, type, bounds, allowed values and units |
| `bounds`, `allowed_values`, `units` | When declared | As in the Question fields table |

### Request and result

| Type | Field | Meaning |
|---|---|---|
| `ExecutionRequest` | `project_dir` | Detached, read-only tree of the revision under execution. Optimus materializes it. The operator's checkout path is never supplied (O4). |
| | `evidence_dir` | Writable directory unique to the attempt (F1) |
| | `execution_id`, `attempt_id` | Identities Optimus assigned |
| | `rubric` | The parsed rubric for the revision as a sequence of questions |
| | `inputs` | Declared input name mapped to the frozen file's or directory's path |
| | `environment` | Name and value of each variable declared for `execute` or `execute_incrementally` |
| | `first_sample_index`, `count` | The requested samples are those from `first_sample_index` for `count` more (C4) |
| | `earlier_answers` | Each `EarlierAnswer`: `content_digest`, `question_id`, `measurement_context`, the answer and its source identity (N3) |
| | `settings` | Effective domain configuration and execution controls |
| | `deadline_seconds` | The remaining N1 deadline for this call |
| `ExecutionResult` | `samples` | One `SampleRecord` per realized sample: `sample_id`, `index` and `realized_inputs` such as a seed |
| | `outputs` | `OutputRecord` entries, as in Output record fields |
| | `sampling_limitation` | `single_realization` when only one realization was possible, else absent |
| | `failures` | `FailureFact` entries |
| `ProgressEvent` | `kind` | `sample`, `output` or `observation` |
| | `execution_id`, `sample_id`, `output_id` | The same values the final result carries, so Optimus matches an event to its record |
| | `output`, `observation` | The `OutputRecord` or `Observation` available so far, as provisional |
| `ObservationRequest` | `request`, `result` | The `ExecutionRequest` without its `environment`, and the `ExecutionResult`, being observed |
| | `questions` | The `run`-source questions |
| | `environment` | Name and value of each variable declared for `observe` |
| `AnalysisRequest` | `output`, `path` | One `OutputRecord` and the readable path of that image |
| | `questions`, `earlier_answers` | Its `vlm` questions and the `EarlierAnswer` entries for the same digest |
| | `deadline_seconds` | The remaining N1 deadline for this call |
| | `environment` | Name and value of each variable declared for `analyze` |
| `AnalysisResult` | `observations`, `commentary` | One `Observation` per question, and optional text. A question the plugin cannot answer is unavailable with a reason (R1). |

### Small types

| Type | Fields | Used by |
|---|---|---|
| `GuidanceContext` | `project_dir`, `settings`, `environment`, `operation` (`change` or `optimize`). `project_dir` is the revision's tree with the rubric document withheld (R1). | `guidance`, `extend_guidance` |
| `CheckContext` | `project_dir`, `parent_dir`, `settings`, `environment`. `project_dir` is the candidate's tree and `parent_dir` its parent's tree, each with the rubric document withheld (R1). | `check` |
| `Objection` | `message` and optional `path` | `check` |
| `ResourceCatalog` | `choices` (id, label) and `unavailable` (id, reason) | `discover` |
| `Role` | `proposer`, `builder`, `evaluator` | `guidance`, `extend_guidance` |

### Guidance

| Aspect | Rule |
|---|---|
| Shape | Plain text per role. No persona or role framing (R1). |
| Cadence | Once per role per operation. Optimus may cache it. |
| Roles | The R1 responsibilities that take domain guidance. Under `hook`, `analyze` receives only an image and its questions. Under `agent` the executor and observer take `Equipment.instructions` and no guidance (R1). |
| Limits | Guidance is advisory and cannot change a target, authorize a retry or end a search (P2). |

### Failure facts

A `FailureFact` holds `responsibility`, `kind`, a bounded `message`, an optional bounded `diagnostic`, an optional `subject` and an optional evidence reference. The plugin reports facts and a classification. Optimus decides retry, repair, abandonment or halt (F1). Failure to observe an answer is not a failure fact. It is an unavailable observation with a reason.

A `message` states the failure and never quotes a rubric question, because failure details can reach the builder (F1, R1).

| Kind | Responsibility | Meaning | F2 row it feeds |
|---|---|---|---|
| `invalid_candidate` | `candidate` | The artifact was refused as malformed or unsupported | Builder cannot supply a valid candidate within bounds |
| `execution_error` | `candidate` | The artifact ran and failed because of its content | Builder cannot supply a valid candidate within bounds |
| `no_usable_output` | `candidate` | Execution finished with no usable output | Builder cannot supply a valid candidate within bounds |
| `partial_output` | `candidate` or `infrastructure` | Some requested samples or outputs are missing and usable output remains | Usable output with missing measurements, partial observation failure or failed lesson |
| `service_unavailable` | `infrastructure` | The runtime or a required service could not be reached | Unavailable infrastructure, authentication failure, broken stream or deadline before usable output |
| `authentication_failed` | `infrastructure` | A required credential was refused | Unavailable infrastructure, authentication failure, broken stream or deadline before usable output |
| `resource_exhausted` | `candidate` or `infrastructure` | The runtime ran out of a resource. The plugin classifies it as `candidate` when the candidate's own settings caused it, such as an oversized output. | Builder cannot supply a valid candidate within bounds, or unavailable infrastructure |
| `limit_exceeded` | `candidate` | Execution passed a limit the plugin itself declared in `execution_controls`. An N1 deadline lapsing is not this kind. Optimus records it as infrastructure. | Builder cannot supply a valid candidate within bounds |

### Evidence references

| Field | Rule |
|---|---|
| `path` | Relative to the attempt's evidence directory, with forward slashes. Never absolute and never containing a segment that escapes the root (G2). |
| `media_type` | Media type of the file |
| `digest` | `<algorithm>:<hex>`, such as `sha256:` followed by the hex digest |
| Identity | The record that holds the reference supplies the revision or try, execution, attempt, sample and output IDs (G2). The reference does not repeat them. |
| Location | A reference's `path` is relative to the attempt's evidence directory. Optimus chooses where that directory lives and the location is not part of this contract. Paths in the fixtures are examples (G2). |

An escaping or absolute path is rejected when recorded. A reader reports exactly one of these outcomes for a reference (G2, C2):

| Outcome | Condition |
|---|---|
| Missing | No file at the path |
| Unreadable | The file exists and cannot be read |
| Unsupported | The reader cannot handle the media type or digest algorithm |
| Mismatched | The file's digest differs from the recorded one |

### Settings ownership

| Setting | Owner | Where it lives | Basis |
|---|---|---|---|
| Default sample count | Optimus | Effective controls | C1 |
| Sampling limits the plugin supports | Plugin | `execution_controls` and `sampling` | C1 |
| Try, Check retry, repair and model-turn limits | Optimus | Effective controls | N1, F1 |
| Domain configuration | Plugin | `configuration` in the description | C1 |
| Credentials | Plugin declares, Optimus supplies | `environment` in the description, never `configuration`. Domain `configuration` is non-secret because it is recorded in provenance. | R1, N2, G2 |
| Analyst endpoint | Plugin | Domain configuration | The PRD is silent. |
| Frozen files or directories | Optimus | The request's supplied inputs (O2, O3), frozen for each try (M1, G1). The plugin declares which inputs it accepts and where they land in `inputs`. | The PRD is silent. |
| Frozen regions inside an editable file | Plugin | Domain configuration, enforced by the plugin in `check` against `parent_dir`. Optimus has no knowledge of a file's internal structure. | The PRD is silent. |
| Per-server restriction settings | Plugin, within operator approval | `settings` of a `ToolConnection`. Enforcement is pending E2. | P2 |
| Time limits: deadlines | Optimus | Effective controls | N1 |
| Time limits: plugin execution controls | Plugin | `execution_controls`, bounded by the N1 deadlines | N1 |

## Fixtures

Each file below is a plain JSON document in `docs/fixtures/plugin/`. It shows one shape from this contract and carries only fields declared above.

| File | Shape shown | PRD |
|---|---|---|
| `row-kinds.json` | Row kind declarations, including one non-image kind (N4) | N4, M1 |
| `run-question.json` | A `run`-source question with its `measurement` | M1 |
| `execution-request.json` | An `ExecutionRequest` with a continuing sample index and earlier answers | C4, N3 |
| `execution-result.json` | An `ExecutionResult` with samples and outputs | C4, G2 |
| `observations.json` | Observations, including an output-scope answer with its output record | M2, N3 |
| `evidence-reference.json` | An evidence reference | G2 |
| `description-hook.json` | A description declaring `hook` execution | P3 |
| `description-agent.json` | A description declaring `agent` execution with executor and observer equipment | P2, P3, R1 |
| `host-calls.json` | The host call record | P2, A11 |
| `verification-verified.json` | A `verified` verification with its calls and evidence | M2, A11 |
| `verification-incomplete.json` | An `incomplete` verification with a reason code | M2, A11 |
| `verification-contradicted.json` | A `contradicted` verification with a reason code | M2, F1, A11 |
| `failure-candidate.json` | A failure fact with responsibility `candidate` | F1 |
| `failure-infrastructure.json` | A failure fact with responsibility `infrastructure` | F1 |

## Configuration and discovery

| Schema contribution | Plugin supplies | Optimus guarantees | Acceptance |
|---|---|---|---|
| Domain configuration | Manifest and policy extensions, required fields, types, descriptions, defaults, bounds, choices and incompatible combinations where applicable | Includes plugin declarations in the JSON Schema available to callers | A form can render domain controls without importing the plugin. Submitted defaults match validated defaults. |
| Measurement capabilities | Supported question sources, subject scopes, answer types, units and restrictions | Exposes supported combinations and identifies unavailable capabilities | A non-image plugin can offer execution measurements without an image analyst. |
| Execution capabilities | Supported controls, accepted inputs and sampling limits | Validates the request against the active plugin and operator limits before work | Invalid combinations identify the field, cause and correction. |

## Measurement data

### Question fields

| Field | Presence | Meaning or allowed values |
|---|---|---|
| Question ID | Required | Unique within the rubric and stable for that question across tries |
| Text | Required | Observable property to report |
| Answer type | Required | `boolean`, `integer`, `float`, `text` |
| Source | Required | `run` for execution facts or plugin-computed measurements, including deterministic image metrics. `vlm` for independent analysis of one image. |
| Subject scope | Required | `execution`, `sample` or `output`. Image analysis uses `output`. |
| Measurement | Required when source is `run`, absent otherwise | The `measurement_id` of one measurement the plugin declared in its description. It names which plugin measurement answers the question (M1). |
| Units, bounds, allowed values | When declared | Interpret and validate the answer. Categorical text uses an allowed set. |
| Row kind | When the question was made from a declared row kind | The `kind_id` of that row kind, so a caller can show the question as its kind |

Keys: `question_id`, `text`, `answer_type`, `source`, `subject_scope`, `measurement`, `units`, `bounds`, `allowed_values`, `kind_id`.

### Subject identity and coverage

| Scope | Identity within an execution | Required coverage |
|---|---|---|
| Execution | Execution ID | Record each requested execution fact once, regardless of sample count. |
| Sample | Execution ID and sample or replica ID | Preserve grouping and realized sampling inputs when supported. |
| Output | Execution ID, applicable sample ID and output ID | One result per output, including outputs with zero requested questions. |

### Observation fields

| Field | Presence | Constraint |
|---|---|---|
| Subject | Required | Identity appropriate to the question scope |
| Question ID and source | Required | Match the question in the rubric used for that execution |
| Availability | Required | `available` or `unavailable`, independent of the answer |
| Value | Available only | Exactly one value of the declared type satisfying its constraints. Numeric values must be finite. |
| Reason | Unavailable only | Explain the missing answer, such as unreadable output, absent evidence or failed analysis. |
| Provenance | Required for interpretation and replay | Identify the applicable plugin and measurement by package name plus source commit or installed revision, never a version number, with settings and evidence references. The measurement applies for `run` source only. Shared execution facts may be referenced. |
| Output record | Output scope only | The output record fields below, so each output-scope answer is tied to one output |
| Reused from | When reused | The earlier answer the plugin reports as covering this output, by the earlier answer's source identity (N3). Both output identities remain recorded. |

### Observation spelling

| Row above | Key | Shape |
|---|---|---|
| Subject | `subject` | Object with `execution_id`, and `sample_id` and `output_id` as the scope requires |
| Question ID and source | `question_id`, `source` | Strings |
| Availability, Value, Reason | `availability`, `value`, `reason` | `value` only when available, `reason` only when unavailable |
| Provenance | `provenance` | Object with `plugin` (package name), `revision` (source commit or installed revision), `measurement` (the `measurement_id`, `run` source only), `settings` and `evidence` (a list of evidence references) |
| Output record | `output` | An output record, output scope only |
| Reused from | `reused_from` | The earlier answer's source identity |
| Earlier answer | `content_digest`, `question_id`, `measurement_context`, `answer`, `source_identity` | An `EarlierAnswer` entry |
| Bounds | `bounds` | Object with `min` and `max`, either optional |
| Failure fact evidence | `evidence` | An evidence reference |

`project_dir` and `evidence_dir` are absolute paths Optimus supplies at call time. The fixtures show them as short placeholders.

### Output record fields

| Field | Presence | Constraint |
|---|---|---|
| `output_id` | Required | Unique within the execution. The plugin assigns it, and incremental events use the same value. |
| `sample_id` | Required | The sample that produced the output |
| `media_type` | Required | Media type of the retained output, such as `image/png` or `text/plain` |
| `evidence` | Required | An evidence reference (see Evidence references) to the retained output |
| `content_digest` | Required when the plugin declares reuse | Digest of the output bytes, spelled as in an evidence reference. Two outputs with equal digests keep separate IDs (N3). |
| `measurement_context` | Required when the plugin declares reuse | Opaque string covering every setting that changes an answer, such as the analyst endpoint and instruction text. Two contexts are equivalent when the strings are equal (N3). |

### Conformance cases

| Input | Expected result |
|---|---|
| Two samples, three outputs and one execution-duration question | One duration answer and three output records with their original sample associations |
| An image cannot be decoded in an otherwise usable batch | Affected answers unavailable with reasons. Successful siblings remain available. |
| Valid answers of `false`, `0` and `""` | Three available answers with the original types and values |
| Invalid type, nonfinite number or undecodable answer | No valid value recorded. Affected answer unavailable if unresolved. |
| A question introduced after an earlier try | No earlier answer row. Never asked and unavailable remain distinct. |
| No requested measurements | No implicit score, blend, aggregate or verdict |

## Coverage of amended requirements

| PRD | Answered in this document | Left to implementation, with reason |
|---|---|---|
| P1, P3 | Capabilities, hooks, execution modes and order | |
| P2 | Equipment, pending E2 table | Enforcement before dispatch: it is Optimus's and unproven until E2 and Q3 |
| R1 | Equipment, observer and executor rows, guidance roles | Information limits belong to Optimus's role isolation |
| O4 | Per-run order | Run records belong to the caller contract |
| M2 | Verification states and exclusion | Reductions are computed by Optimus from stored answers and carry no plugin shape |
| F1 | `contradicted` state, bounded message | The re-execution cap and the attempt identity belong to the caller contract |
| F3 | `cancel` row | Outstanding-job reporting belongs to the caller contract |
| N1 | Deadlines in the hook table | Hard caps are pending E2 |
| N2 | `RoleUsage` | Reporting belongs to the caller contract |
| N3 | `measurement_context`, identity | |
| S4 | | A reference execution is an O4 execution under the plugin's mode and adds no plugin shape |
| A11 | Verification states and fixtures | The unenforceable grant refusal is pending E2 |
