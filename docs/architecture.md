# How Optimus runs an exploration

[Contract 4](contracts/optimus-caller.md) defines the commands, evidence and stop rules. Optimus owns decisions and private reports. It uses the [Loam service](../../loam/docs/contracts/loam-service.md) to commission work and the [Loam reader](../../loam/docs/contracts/loam-project-and-inspection.md) to inspect shared evidence. Trellis manages branch placement and operator choices.

## Worker lifetime

`start` validates the mandate, saves the accepted report and launches a detached worker. The worker inherits a lock, releases the caller’s pipes and writes the report by atomic replacement. A stop request creates a marker for that exploration. The worker checks it and the overall deadline while waiting and before new commissions. It signals only the Loam operation in its current scope.

Each poll reads one fresh project snapshot off the event loop. After Loam acknowledges Stop, the worker follows the affected IDs for up to ten seconds, retaining late samples and usage. A Change includes its construction run and attached scoring. A baseline stop waits only for the run. If the service cannot confirm settlement, the report records the interruption and preserves the available evidence.

Reports live under `.optimus/explorations/<id>/`. An unfinished report without a live worker is shown as interrupted. This can also happen if worker launch fails after the report is saved. The last saved facts remain available. Optimus cannot resume the worker or reconstruct an unrecorded result. An unreadable report gets a placeholder in the list so other reports remain accessible.

## Decision and evidence flow

The proposer sees the goal, scope, permitted bases and previous results. Only the current intervention, operator context, references, inputs, controls and applicable limits go to construction. The proposal schema requires a construction instruction beyond a bare try label, including labels of failed tries. The proposer can correct it within the same reasoning allowance before submission. Rationale, evaluation choices and future steps stay with Optimus. An empty recorded diff is flagged for both roles but does not prove that nothing changed. A completed render alone cannot confirm that a requested edit occurred.

The proposer also sees how many tries remain. Optimus does not parse graphs. Node identities come from the recorded diff and artifact of the chosen basis, so the proposer names a node only when they show it. When identities are uncertain it may read the basis artifact by its file label before consulting external documents, and it need not when the evidence suffices. A strategic stop separates quality from coverage. When the goal explicitly requests comparing or trying several approaches, a result that cannot improve does not by itself end the search. The proposer stops early only when it says which requested comparisons remain infeasible or unnecessary. The hard stop and attainment rules are unchanged.

The interpreter may cite only the labels listed for it, including in tries that have no interpretive conditions. An empty recorded diff leaves the requested edit unconfirmed and does not show that nothing changed.

Each reasoning attempt uses a fresh view of the evidence. Optimus gives the agents short labels for files and records, then resolves selections and citations before submitting requests or recording conclusions. The interpreter sees the requested intervention and actual result independently of the proposal rationale. It supplies judgments only for interpretive conditions. Mechanical comparisons use the recorded answers and Loam reductions.

The proposer receives read-only [adapter guidance](../../loam/docs/contracts/loam-adapter.md) and a typed tool derived from the catalog. Each call stages one output and its summaries. Calls for the same earlier subjects share an independent Observe. Omitting subjects stages additions for the upcoming and subsequent tries. Only a completed proposal to try something retains those selections. A reasoning retry starts with fresh staging.

Only the proposer can consult the project's read-only `comfyui` server. Optimus grants permission for recognized lookups advertised in `COMFY_OPT_RESOURCE_TOOLS` and describes those same choices in the assignment. Without them, the proposer can still use recorded evidence. A guide or template can suggest an experiment. Live checks establish which resources the project can see. Lookups share the reasoning turn budget and exploration deadline.

When one observation spans tries, each try shows only answers about its own runs, samples and outputs. Reassessment combines the affected try’s rubric with independent observations commissioned for it. The report keeps the cited answers and definitions. The next proposer sees the latest relevant lesson, values and coverage. Consult the [assessment rules](contracts/optimus-caller.md#4-assessments) before changing how evidence is selected.

## Local limits and diagnostics

The reasoning SDK accepts frames up to 8 MiB. The file tool checks recorded output types and uses Loam’s still and text probes before reading files up to 5 MiB. Loam converts WebP stills to PNG for inspection. The same limit applies after conversion. Assessment applies the same eligibility check to the current try’s file citations. File labels alone confer no inspection capability. The project’s private `.optimus/agents/` directory contains reasoning transcripts and their label maps when available. Internal failures can include a diagnostic ID for a sanitized record in `.optimus/diagnostics/`.

The [MVP documents and fixtures](history/) are historical. Use the [current requirements](PRD.md) for product behavior.
