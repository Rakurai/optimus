# Optimus redesign

[Contract 4](contracts/optimus-caller.md) defines the JSON command line.
The pre-loam tag preserves the earlier MVP.
Use the [Loam reader](../../loam/docs/contracts/loam-project-and-inspection.md)
for evidence and offline summaries. Commission work through the
[Loam service](../../loam/docs/contracts/loam-service.md). Use
[adapter equipment](../../loam/docs/contracts/loam-adapter.md) for domain guidance.

Each accepted exploration owns an independent worker and report in the project's
`.optimus/` directory. The worker releases the caller's pipes. Stop addresses this
exploration alone and signals its commissioned Loam IDs. Keep private SDK transcripts
under `.optimus/agents/`. Keep credentials out of project data.

Store the exact answer selections, definitions and reductions used by each assessment.
Later observations and independent runs never rewrite that conclusion.
The caller selects a lineage locally. Optimus never applies a choice.

## CLI result conventions

- `start` and `stop` return `{id}`. Read returns the Contract 4 report.
- `list` returns an array of `{id, goal, start, donor, progress: {tries, max_tries, phase}, stop_reason}`. Tries is the number of slots spent.
- `activity` returns an array of `{id, state, phase, try_number, active}`. State is running or stopping. The try number is nullable. Active lists Loam IDs.
- `describe` returns `{defaults: {max_tries, samples, seconds, work_limits}, limits: {max_tries, seconds}, conditions: {comparators, relative, types}}`. Condition options are arrays.

## Evidence and failure boundaries

Each assessment selects answers with Loam's reader within explicit observations.
Required relative comparisons use complete answer coverage on each side. A short
run can still cover every actual subject. Preserve optional gaps as limitations.
After a shared Observe, finish all affected assessments unless stopped or out of
time. Preserve the first attainment alongside the latest assessment. Pass the
latest lesson and compact evidence forward without modifying the original try.
The interpreter receives the intended intervention and actual result independently
of the proposer's rationale. Only citations in scope can support attainment.

A request refusal exits with status 1 and dotted field paths. An internal failure
exits with status 2 and a diagnostic on stderr. Callers can still inspect the
last recorded evidence without replaying work.

## Experiment conversations

Each attempt gets its own labelled view of the evidence, built from the Loam reader.
Only read-only guidance text comes from adapter equipment. A local tool opens
labelled files. The SDK accepts message frames up to 8 MiB. The tool declines
images larger than 5 MiB with a request for smaller material, leaving the
originals untouched. The private transcript keeps the label map for later inspection.
The SDK returns a structured result. Optimus resolves the basis and citations to
the original identifiers before commissioning work or recording an assessment.

A proposer can stop with a reason alone. Its optional question tool uses Loam’s
catalog schema and description. Each call selects one output and its summaries.
Optimus supplies IDs, resolves reference labels and reuses matching questions for
future tries. Calls targeting the same earlier subjects share an independent
Observe. Reassessment uses the original try’s rubric and its independent
observations. The next try inherits only explicit additions. Only an accepted
proposal to try something retains these requests. A retry starts with fresh staging.
An interpreter receives judgment fields only for mandates with interpretive
conditions. Existing coverage and citation rules still apply to its answer.


Only the current intervention, operator context and structured controls and
limits go to construction. Goal and scope can describe future steps and stay
with the reasoning agents. An empty recorded diff is flagged for interpretation
and follow-up proposals. Completion alone cannot confirm the requested edit.
