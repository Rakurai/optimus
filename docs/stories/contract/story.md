# Publish the caller and plugin contracts

## Outcome

Trellis (caller) and comfy-opt (plugin) can build against Optimus from published contracts before the implementation exists. A caller builds forms, submits requests, reads history and follows progress from the contract documents alone. A plugin author implements the plugin interface from a Python interface specification.

## Behavior

The feature publishes, and does not implement. The two contract documents hold only shape and spelling, cite PRD IDs, never restate behavior, and are table-driven.

1. **Plugin interface** (`docs/plugin-contract.md`). A Python interface: hook names, signatures, ordering and sync or async; how a revision's artifact, inputs and rubric reach the plugin for `run --at` without using the operator's checkout; how a sample sequence continues and earlier answers for identical outputs are passed; how a `run` question names a measurement; the failure vocabulary that separates infrastructure from candidate; how role guidance is delivered; what an evidence reference is; and which settings Optimus owns and which the plugin owns (the default sample count is Optimus's). The interface has no import hook: a caller uses the plugin's own import command.
2. **Caller surface** (`docs/caller-contract.md`). Spelling of each operation's inputs (O1–O11), the schema and validate-only commands, the final result and error documents, closed sets for record kinds, stop reasons, target statuses and error codes, the progress transport and event shapes (including the in-flight diff), the status result, the shape of `clo history` and `clo show` for cards and optimization expansion, listing `run` batches by revision (and the combined view of C4), the reference example (O8) and how a caller supplies it to a change, and resolving an evidence reference with its media type and integrity state.
3. **Rubric and observations.** The rubric document path and format; the row kinds a form can offer; the rubric holds questions and the summaries declared over them. A target condition (with relative conditions) and the maximize or minimize direction live in the `optimize` request, never in the rubric. A `change` carries the builder instruction and rubric edits as separate fields.
4. **Progress transport.** Optimus appends one event per line, with a sequence number, to an event file. The file defaults to a gitignored local location unless the caller names one, so `clo status` can follow any run, including one started from a terminal. Status reports the active operation's kind, run, branch and event file.
5. **Fixtures.** A handful of worked examples beside the documents: a commit for each record kind, a result and an error document, and an event sequence.

## Acceptance criteria

- Each gap listed in Trellis `plans/optimus-interface/caller-needs.md` (except X20's version field) and comfy-opt's "Gaps for Optimus" is answered in a contract document, answered by the PRD with a pointer, or recorded as deliberately left to implementation with its reason.
- The contract documents and fixtures contain no version fields, negotiation or compatibility tables.
- The Trellis and comfy-opt agents review each slice PR, and their objections are resolved or recorded.
- The contract conflicts with no requirement in the amended PRD. Any needed PRD change goes to the engineer separately.
- Implementation features may amend the contract when reality disagrees, with consumer review.

## Scope boundaries

- No implementation, no code module and no change to code beyond fixtures. Implementation features prove conformance by validating the fixtures against their generated schemas.
- No hand-written JSON Schema files.
- No consumer repository is edited.
- Init, scaffold and scaffold-check, an import passthrough, the reference plugin, and E1 are out of scope.
- A non-Python plugin protocol is out of scope.

## Open questions

None. Argument names, exact field names and the default event-file location are settled in the slices, with consumer review.
