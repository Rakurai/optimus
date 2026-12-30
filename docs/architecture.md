# Optimus redesign

[Contract 4](contracts/optimus-caller.md) defines the JSON command line.
The implementation is transitioning from the MVP preserved at pre-loam.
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
- `describe` returns `{defaults: {max_tries, samples, seconds, work_limits}, limits: {max_tries, seconds, agent_turns}, conditions: {comparators, relative, types}}`. Condition options are arrays.
