# Optimus domain plugin contract

This contract defines the capabilities and data exchanged by a domain plugin and Optimus. Field names below describe meaning. They do not prescribe a serialization or programming interface. The [product requirements](PRD.md) own the roles, information limits and failure semantics it relies on. [Adapter interface](adapter-interface.md) describes the adapter API as implemented today, which this contract replaces. The earlier API carries no compatibility obligation.

## P1 · Capabilities

Required capabilities apply to every plugin. Optional capabilities apply when advertised. Verify each applicable row against a real artifact and inspect the information delivered to each role.

| Capability | Level | Plugin supplies | Optimus guarantees | Acceptance |
|---|---|---|---|---|
| Describe the domain | Required | Artifact identity, editable surface, required inputs, configuration, measurements and execution controls | Publishes the effective configuration and restricts edits to the intersection of plugin and operator permissions | A caller can validate a request before starting work. |
| Advise the proposer | Required | Feasible interventions, constraints and observable effects | Makes planning guidance available to the proposer. The caller’s target remains fixed. | The proposer can describe a feasible change and relevant evidence without domain rules in Optimus. |
| Support the builder | Required | Artifact conventions, permitted operations and implementation guidance | Delivers the prescription and relevant guidance within the effective surface | The builder can implement a prescribed edit without access to the proposer’s reasoning. |
| Validate the candidate | Required | Domain validity rules and actionable objections | Enforces surface and syntax rules before domain validation. Owns Check retries. | An invalid artifact produces a specific objection. Poor measured performance never becomes a Check objection. |
| Execute | Required | Candidate execution, usable outputs, failure facts, sample and output identities | Assigns each execution a distinct attempt and evidence location. Decides repair, abandonment or halt. | A repair that executes again cannot overwrite earlier evidence. |
| Observe | Required | Typed answers to supported questions, or reasons for missing answers, with subject identity and provenance | Preserves observations and computes only rubric-declared summaries | Missing values and zero survive independently. An empty rubric still produces output records. |
| Advise the evaluator | Required | Meaning and limitations of measurements, diagnostic context for failures | Provides the executed diff and relevant evidence independently of builder rationale and predicted effect | The evaluator can distinguish an intervention that never ran from one that ran and disappointed. |
| Retain local evidence | Required | Native evidence layout, references and integrity information for retained outputs | Associates references with the originating try or execution. Keeps generated outputs outside Git. | A reader can verify an output or report unavailable evidence without changing a recorded answer. |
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
| Units, bounds, allowed values | When declared | Interpret and validate the answer. Categorical text uses an allowed set. |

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
| Provenance | Required for interpretation and replay | Identify the applicable plugin and measurement by package name plus source commit or installed revision, never a version number, with settings and evidence references. Shared execution facts may be referenced. |

### Conformance cases

| Input | Expected result |
|---|---|
| Two samples, three outputs and one execution-duration question | One duration answer and three output records with their original sample associations |
| An image cannot be decoded in an otherwise usable batch | Affected answers unavailable with reasons. Successful siblings remain available. |
| Valid answers of `false`, `0` and `""` | Three available answers with the original types and values |
| Invalid type, nonfinite number or undecodable answer | No valid value recorded. Affected answer unavailable if unresolved. |
| A question introduced after an earlier try | No earlier answer row. Never asked and unavailable remain distinct. |
| No requested measurements | No implicit score, blend, aggregate or verdict |
