> Historical MVP document. Superseded by the [current PRD](../PRD.md) and [Contract 4](../contracts/optimus-caller.md).

# Optimus domain plugin contract

The [PRD](mvp-PRD.md) owns product behavior. The Python interface is clo.models.plugin (see pre-loam). Use the [schema export](caller-contract.md#schemas) with the plugin type name for the JSON representation. The same report drives deterministic observation whether a plugin function or an equipped executor ran the artifact.

## Plugin interface

A plugin registers on the `clo.plugins` entry-point group, named by its plugin ID. Optimus finds installed plugins there.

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

DomainDescription identifies the installed plugin and revision. The artifact path and editable patterns are relative to the working directory. The plugin declares the complete executable file or directory. The editable surface may cover only part of it. The plugin determines the source format and derives any runtime representation from a disposable copy. Declare required environment names once and read the process environment. List only variables the plugin cannot work without. A plugin that has a default for a variable reads it itself and does not list it. Configuration and execution controls are JSON Schemas for setup and request forms. Include applicable bounds, choices, defaults and incompatible combinations. Omit sampling when neither supported mode applies.

For a start from existing work, the supplied file or directory becomes `artifact` without conversion. For directory imports, `import_paths` selects relative files and subdirectories to copy recursively, preserving their paths. Omit it to take the whole directory. For example, selecting `src` and `run.py` leaves a sibling virtual environment behind. This selection applies only at import. Later snapshots include the complete artifact, including new files.

Each `InputDeclaration` describes a named file or directory and its accepted media types. Optimus exposes these declarations to callers in `Form.inputs`. The operator keeps the content at the supplied paths stable under PRD O7.

- For a single file or directory, a relative `destination` names the copy itself in each working directory. Optimus makes that disposable copy. For example, a program may read `data/invoices.csv`. Staged inputs stay outside the recorded artifact and its diff.
- Without a destination, the builder and executor receive the supplied paths directly. The plugin handles service-specific transfers and names. Report substitutions with the realized settings.
- A `file` declaration with `multiple: true` takes an ordered list of paths and omits `destination`. Keep the list intact even for one file. For example, `images` can accept two separately attached pictures without requiring a directory.

Equipment is keyed by role. Each connection identifies a logical server, its pinned reference and its settings. The settings are the MCP server configuration the Claude Agent SDK accepts, such as `command`, `args` and `env`. Optimus passes them through unchanged under the name in `server`, and `reference` identifies the server in records. Each entry in `skills` is the absolute path of a skill directory that the plugin supplies. For example, a builder may receive conversion skills and catalog tools while the executor receives the connection configured for execution.

For builder and executor guidance, `GuidanceContext.inputs` holds absolute original paths in supplied order, including for inputs that also receive staged copies. GuidanceContext contains `project_dir`, effective domain `settings` and `operation` (change, optimize or run). For a CheckContext, `project_dir` holds the current candidate and `parent_dir` its actual basis, including the imported copy when applicable. An empty directory represents no basis. Use `settings` to apply domain constraints such as frozen regions. An objection has an actionable `message` and optional `path`. Poor measured quality belongs to evaluation.

## Execution and observation

1. For a change or try, guide the relevant roles and check the candidate. Repeat Check for a changed repair. A standalone or starting reference run begins with the recorded artifact.
2. Optimus assigns an ExecutionRequest. In agent mode the equipped executor reports samples as it works. Optimus assembles ExecutionResult solely from those calls. In hook mode the plugin returns the same type. This report is the record of the run.
3. Optimus passes the original request, the report and the deterministic subset of questions to `observe` in both modes. The [ObservationRequest](fixtures/plugin/observation-request.json) shows all three fields, `request`, `result` and `questions`. The plugin can read files under the assigned output directory to produce measurements.
4. For each applicable output, the observer answers the judgment questions in agent mode. In hook mode `analyze` receives the output record, readable `path`, applicable `questions` and remaining `deadline_seconds`. AnalysisResult contains `observations` and optional `commentary`.
5. Optimus records the answers and computes the requested summaries. An empty question list still produces the run report. Empty measurement or judgment subsets require no corresponding measurement work.

### Agent sample reporting

Optimus equips the executor with one reporting tool, `mcp__optimus__report_sample`.
Call it once per sample, immediately on success or failure. Supply the assigned integer
`index`, `files` as a list of relative output paths and `settings` as an object of realized values.
For failure, include `error` with the real message and `responsibility` of `candidate` or
`infrastructure`. Include `limitation` of `single_realization` when applicable, or report
the limitation alone. Optimus assigns sample and output identities, publishes progress
and counts successful realizations. The executor sends no final report.

### Assignment and report

In ExecutionRequest, `project_dir` holds a disposable working copy of the complete checked artifact. The recorded copy remains independent of caches, runtime writes and exported edits. The `inputs` map gives each name’s staged path when a destination is declared and its supplied path or list of paths otherwise. Name missing paths in failures.

Each attempt has its own `output_dir` inside the project. The executor or hook puts the reported files there, retrieving them from remote services when necessary so the operator can inspect them offline. Settings combine domain configuration and effective controls. Start sample numbering at the assigned index and continue the sequence across additional runs where supported. The deadline gives remaining seconds.

Report the number of realizations separately from the requested count. Include identified failed samples and their causes, and record realized settings such as seeds or substitutions. Each output belongs to a sample and has a path relative to the output directory. Report files even with no questions.

In the [worked iteration](fixtures/caller/iteration-more.json), the first run shows how the caller receives the execution ID as run ID, sample index as number and output paths as file names. The first sample produced an image and mask. The second failed.

Use FailureFact to distinguish a candidate problem from an unavailable service. Supply the actual message and scope it to the affected subject where possible. Optimus chooses repair, another try or termination under PRD F1–F2.

ProgressEvent carries provisional sample, output or observation data using the same identities as the final report.

## Questions and answers

A RowKind is a form template. Parameters supply values for composing the question text. Retain the kind ID and its applicable units, inclusive bounds and choices on the question. Question IDs identify the same question across tries. A `run` question names a declared measurement, including deterministic file measurements. A `vlm` question asks for judgment about one output.

Return one Observation per question and applicable subject. A Subject names `execution_id`, adds `sample_id` for a sample and both `sample_id` and `output_id` for an output. Each observation carries `subject`, `question_id`, `source` and `provenance` (plugin, revision, settings and measurement when applicable). Set `availability` to `available` with a typed `value`, including zero, false or empty text, or `unavailable` with a `reason`. A missing measurement leaves other answers and outputs intact.
