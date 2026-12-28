# Optimus domain plugin contract

The [PRD](PRD.md) owns product behavior. The Python interface is [clo.models.plugin](../src/clo/models/plugin.py). The [examples](fixtures/plugin/) show the equivalent JSON values. The same report drives deterministic observation whether a plugin function or an equipped executor ran the artifact.

## Plugin interface

Implement `DomainPlugin` in both execution modes. Implement `HookExecution` as well when declaring hook execution. The methods are synchronous. Optimus runs calls under the applicable deadline. Return useful domain errors and preserve the cause of a failed call.

| Method | Call and result |
|---|---|
| `describe() -> DomainDescription` | Supply project setup and form declarations and describe the domain for work. |
| `guidance(role: Role, context: GuidanceContext) -> str` | Supply domain guidance for a commissioned role. Empty text is allowed. |
| `check(diff: str, context: CheckContext) -> Sequence[Objection]` | Inspect the candidate each Check round after surface and syntax checks. Empty means accepted. |
| `observe(request: ObservationRequest) -> Sequence[Observation]` | Measure the run questions from the reported execution, including partial results. |
| `execute(request: ExecutionRequest) -> ExecutionResult` | Hook mode only. Execute one attempt and return its report. |

Optional methods are declared individually by their presence. Their signatures are grouped in `OptionalHooks`.

| Method | Use |
|---|---|
| `discover(topic: str) -> ResourceCatalog` | Return resource `choices` with id and label and `unavailable` entries with id and reason for a form. |
| `extend_guidance(role: Role, context: GuidanceContext) -> str` | Additional domain advice for that assignment. |
| `execute_incrementally(request: ExecutionRequest, on_event: Callable[[ProgressEvent], None]) -> ExecutionResult` | Hook mode alternative to execute. Publish provisional samples, outputs or observations with the identities used in the final result. |
| `analyze(request: AnalysisRequest) -> AnalysisResult` | Hook mode judgment for each output with applicable judgment questions. |
| `cancel(execution_id: str) -> None` | Best effort end of the identified hook execution at its deadline. |

## Description and equipment

Compare an [agent plugin](fixtures/plugin/description-agent.json) and a [hook plugin](fixtures/plugin/description-hook.json).

| DomainDescription field | Value |
|---|---|
| `identity` | Installed `plugin` name and `revision` identifying the implementation used. |
| `artifact`, `surface` | Relative path of the editable file or directory and list of editable path patterns relative to the project. |
| `inputs` | Each declaration gives `name`, `kind` (file or directory), relative `destination`, allowed `media_types` and boolean `required`. |
| `environment` | List of required variable names. The plugin reads its process environment. |
| `configuration`, `execution_controls` | JSON Schemas for domain configuration and request controls, with types, descriptions, choices, defaults, bounds and combinations as applicable. Empty objects when unused. |
| `sampling` | Optional `seeded` or `single_realization`. Omit when neither applies. |
| `row_kinds`, `measurements` | Supported question templates and deterministic measurements. |
| `execution` | `agent` or `hook` (default). |
| `equipment` | Map from any equipped role to its Equipment. Roles are `proposer`, `builder`, `executor`, `observer` and `evaluator`. |

An `Equipment` supplies `skills` (names), `connections` and optional `instructions` text. Each ToolConnection names a logical `server`, pinned `reference` and plugin-defined `settings` object. For example, a builder may receive conversion skills and catalog tools. The executor can receive the connection configured for execution. The plugin declares the environment once.

GuidanceContext contains `project_dir`, effective domain `settings` and `operation` (change, optimize or run). For a [CheckContext](fixtures/plugin/check-context.json), `project_dir` holds the current candidate and `parent_dir` its basis. Use `settings` to apply domain constraints such as frozen regions. An [objection](fixtures/plugin/objections.json) has an actionable `message` and optional `path`. Poor measured quality belongs to evaluation.

## Execution and observation

1. For a change or try, guide the relevant roles and check the candidate. Repeat Check for a changed repair. A standalone or starting reference run begins with the recorded artifact.
2. Optimus assigns an [ExecutionRequest](fixtures/plugin/execution-request.json). In agent mode the equipped executor runs the artifact and returns its own [ExecutionResult](fixtures/plugin/execution-result.json). In hook mode the plugin returns the same type. This report is the record of the run.
3. Optimus passes the original request, the report and the deterministic subset of questions to `observe` in both modes. The [ObservationRequest](fixtures/plugin/observation-request.json) shows all three fields, `request`, `result` and `questions`. The plugin can read files under the assigned output directory to produce [measurements](fixtures/plugin/observations.json).
4. For each applicable output, the observer answers the judgment questions in agent mode. In hook mode `analyze` receives the output record, readable `path`, applicable `questions` and remaining `deadline_seconds`. AnalysisResult contains `observations` and optional `commentary`. See [judgments](fixtures/plugin/judgments.json).
5. Optimus records the answers and computes the requested summaries. An empty question list still produces the run report. Empty measurement or judgment subsets require no corresponding measurement work.

### Assignment

| ExecutionRequest field | Meaning |
|---|---|
| `project_dir`, `output_dir` | Directory holding the assigned artifact and a distinct writable destination for this attempt. |
| `execution_id`, `attempt_id` | Optimus identities for the execution and attempt. |
| `rubric` | Questions applicable to the execution. |
| `inputs` | Supplied input names to local paths. |
| `first_sample_index`, `count` | Starting sample number and requested number of realizations. Continue the sequence on additional runs where supported. |
| `settings` | Effective domain settings and controls under PRD C5. |
| `deadline_seconds` | Remaining time for the call. |

### Report

| ExecutionResult field | Meaning |
|---|---|
| `realized` | Number of realizations the executor reports. |
| `samples` | Each SampleRecord has `sample_id`, numeric `index` and realized `settings`, including seeds or substitutions where available. Include a failed sample when identified. |
| `outputs` | One OutputRecord per produced file, including outputs with no questions. Each has `output_id`, `sample_id`, `media_type` and `path` relative to the output directory. |
| `failures` | Reported problems, scoped where possible, even if other samples succeeded. |
| `sampling_limitation` | Optional `single_realization` when only one realization was possible. |

In the example, two samples were requested. The first yielded an image and a mask. The second failed. The report gives one realized sample and two outputs. The [caller’s iteration](fixtures/caller/iteration-finished.json) uses the execution ID as run ID, sample index as number, and output paths as file names. It shows requested count, reported realizations and number of files separately.

A FailureFact gives `responsibility` (candidate or infrastructure), `kind`, actual `message`, optional `diagnostic` and optional `subject`. Use `invalid_candidate` for domain rejection, `execution_error` for a failed execution, `no_usable_output` or `partial_output` for missing results, and `service_unavailable`, `authentication_failed`, `resource_exhausted` or `limit_exceeded` for the corresponding causes. Distinguish a [candidate problem](fixtures/plugin/failure-candidate.json) from an [unavailable service](fixtures/plugin/failure-infrastructure.json). Optimus chooses repair, another try or termination under PRD F1–F2.

A [ProgressEvent](fixtures/plugin/progress.json) names `kind` (sample, output or observation), `execution_id` and applicable `sample_id` and `output_id`. Include the available `output` or `observation` for those kinds.

## Questions and answers

[Row kinds](fixtures/plugin/row-kinds.json) provide `kind_id`, `label`, answer type, source and scope, plus applicable measurement and constraints. Optional `parameters` are form inputs with `name`, `type` and applicable constraints. A measurement declaration has a `measurement_id` and `label`.

| [Question](fixtures/plugin/run-question.json) field | Meaning |
|---|---|
| `question_id`, `text` | Stable ID within the rubric and the question to answer. Include `kind_id` when made from a template. |
| `answer_type` | `boolean`, `integer`, `float` or `text`. |
| `source` | `run` for deterministic measurement, including file measurements, or `vlm` for judgment of one output. |
| `subject_scope` | `execution`, `sample` or `output`. Judgment uses output scope. |
| `measurement` | Declared measurement ID for a run question. |
| `units`, `bounds`, `allowed_values` | Optional units, inclusive min and max, and enumerated choices. |

Return one Observation per question and applicable subject. A Subject names `execution_id`, adds `sample_id` for a sample and both `sample_id` and `output_id` for an output. Each observation carries `subject`, `question_id`, `source` and `provenance` (plugin, revision, settings and measurement when applicable). Set `availability` to `available` with a typed `value`, including zero, false or empty text, or `unavailable` with a `reason`. A missing measurement leaves other answers and outputs intact.
