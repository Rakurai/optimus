# How Optimus runs an exploration

[Contract 4](contracts/optimus-caller.md) defines the commands, evidence and stop rules. Optimus owns decisions and private reports. It uses the [Loam service](../../loam/docs/contracts/loam-service.md) to commission work and the [Loam reader](../../loam/docs/contracts/loam-project-and-inspection.md) to inspect shared evidence. Trellis manages branch placement and operator choices.

## Worker lifetime

`start` validates the mandate, saves the accepted report and launches a detached worker. The worker inherits a lock, releases the caller’s pipes and writes the report by atomic replacement. A stop request creates a marker for that exploration. The worker checks it and the overall deadline while waiting and before new commissions. It signals only the Loam operation in its current scope.

Reports live under `.optimus/explorations/<id>/`. An unfinished report without a live worker is shown as interrupted. This can also happen if worker launch fails after the report is saved. The last saved facts remain available. Optimus cannot resume the worker or reconstruct an unrecorded result. An unreadable report gets a placeholder in the list so other reports remain accessible.

## Decision and evidence flow

The proposer sees the goal, scope, permitted bases and previous results. Only the current intervention, operator context, references, inputs, controls and applicable limits go to construction. Future steps stay with the proposer. An empty recorded diff is flagged for both roles. A completed render alone cannot confirm that a requested edit occurred.

The proposer also gets a compact orientation assembled by code from recorded facts: the chosen basis and the intervention that produced it, the independent lesson about that basis, tries left and what remains unknown. Earlier tries keep their prescriptions and outcomes, with the interpreter's lesson distinct from the proposer's own reason. Optimus does not parse graphs. Node identities come from the recorded diff and artifact, so the proposer names a node only when the basis shows it and otherwise describes the effect for construction. A strategic stop separates quality from coverage. When the goal explicitly requests comparing or trying several approaches, a result that cannot improve does not by itself end the search. The proposer stops early only when it says which requested comparisons remain infeasible or unnecessary. The hard stop and attainment rules are unchanged.

The interpreter's briefing lists the labels it may cite and what cannot be established, such as no citable file, an uninspectable movie or an empty recorded diff. It reports such judgments as inconclusive and never names files outside the listed labels.

Each reasoning attempt uses a fresh view of the evidence. Optimus gives the agents short labels for files and records, then resolves selections and citations before submitting requests or recording conclusions. The interpreter sees the requested intervention and actual result independently of the proposal rationale. It supplies judgments only for interpretive conditions. Mechanical comparisons use the recorded answers and Loam reductions.

The proposer receives read-only [adapter guidance](../../loam/docs/contracts/loam-adapter.md) and a typed tool derived from the catalog. Each call stages one output and its summaries. Calls for the same earlier subjects share an independent Observe. Omitting subjects stages additions for the upcoming and subsequent tries. Only a completed proposal to try something retains those selections. A reasoning retry starts with fresh staging.

Only the proposer can consult the project's read-only `comfyui` server. Optimus grants permission for recognized lookups advertised in `COMFY_OPT_RESOURCE_TOOLS` and describes those same choices in the assignment. Without them, the proposer can still use recorded evidence. A guide or template can suggest an experiment. Live checks establish which resources the project can see. Lookups share the reasoning turn budget and exploration deadline.

Reassessment combines the affected try’s rubric with independent observations commissioned for it. The report keeps the cited answers and definitions. The next proposer sees the latest relevant lesson, values and coverage. Consult the [assessment rules](contracts/optimus-caller.md#4-assessments) before changing how evidence is selected.

## Local limits and diagnostics

The reasoning SDK accepts frames up to 8 MiB. The file tool checks recorded output types and uses Loam’s still and text probes before reading files up to 5 MiB. Assessment applies the same eligibility check to the current try’s file citations. File labels alone confer no inspection capability. The project’s private `.optimus/agents/` directory contains reasoning transcripts and their label maps when available. Internal failures can include a diagnostic ID for a sanitized record in `.optimus/diagnostics/`.

The [MVP documents and fixtures](history/) are historical. Use the [current requirements](PRD.md) for product behavior.
