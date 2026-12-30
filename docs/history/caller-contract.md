> Historical MVP document. Superseded by the [current PRD](../PRD.md) and [Contract 4](../contracts/optimus-caller.md).

# Optimus caller contract

The [PRD](mvp-PRD.md) owns intended behavior. This document explains the target CLI. Callers can operate through the CLI without importing Python.

## Schemas

The caller types (see pre-loam) and plugin types (see pre-loam) define the JSON shapes. Generate the schema for any document from the checkout you are building against.

```sh
uv run python scripts/contract_schema.py caller History
uv run python scripts/contract_schema.py caller ChangeRequest
uv run python scripts/contract_schema.py plugin ObservationRequest
```

These schemas describe the shared interface. In the target CLI, `clo schema` supplies the specific choices, limits and defaults for the current action and project. Use IDs, states, action lists, codes and typed values for decisions. Display messages, lessons, stop reasons and diagnostics as text without parsing them.

## Transport and commands

Use `clo <command> --project <directory> --request <path> --output json`. The project defaults to the current directory. Use `-` for a request on stdin. A request is one JSON object. Omit it for empty input. Commands wait for completion. Success writes one result to stdout and exits 0. Failure writes one error to stderr and exits 1. Paths use the local filesystem. Item identities are opaque strings stable from acceptance through completion.

| Command | Request type | Result type |
|---|---|---|
| `start` | StartRequest | Project |
| `status` | None | Project |
| `history` | HistoryRequest | History |
| `show` | ShowRequest | Iteration or Exploration |
| `schema` | SchemaRequest | Form |
| `branch` | BranchRequest | Project |
| `change` | ChangeRequest | Iteration |
| `optimize` | OptimizeRequest for exploration or integration | Exploration |
| `run` | RunRequest | Iteration with the additional run |
| `apply` | ApplyRequest | Exploration with selection |
| `stop` | None | Project |
| `discard` | DiscardRequest | Project |

### Project and history

`start` accepts an optional `initial_artifact` path to a file or directory in the plugin’s artifact format. Optimus copies the declared contents without an iteration or model call. In `start` and `status` results, `Project.initial_artifact` is the absolute path to an independent editable export of that starting copy, or null for an empty start.

A branch’s `from` identifies its origin and is null for the initial branch. Follow `current` to the selected iteration, even when a newer card exists. A null `current` means the next change uses the project’s initial artifact if present, otherwise an empty basis.

`running` is null when idle. Otherwise it gives `operation` (change, optimize or run), `on` (iteration ID for change or additional run, exploration ID for optimize) and boolean `can_stop`. Read that item with `show`. The project publishes an absolute `watch` path. Start watching that path and then reread the current state. Optimus touches it on visible changes. Notices have no payload and may coalesce. Refresh the project and visible history or items on a notice.

History includes failed cards that later edits bypass. Begin at page 1. Follow `next_page` until null. Display entries once in supplied order, newest first. Each exploration groups its tries chronologically.

For a branch made from a card, `history` includes the source cards through the chosen card, followed in time by the new branch’s own work. Inherited cards keep their IDs and original `branch` values. Discarding the source branch leaves this history intact.

For example, create `sunrise` from `i2` on `warmer-light`. History for `sunrise` lists `i2` and its predecessor `i1`, newest first, even after discarding `warmer-light`. A later `i3` on `warmer-light` never appears on `sunrise`.

### Forms and actions

Offer the operations listed in each object’s `actions`. On a branch, integrate means the branch can receive a finding. On an iteration it means the iteration can supply one. Use `running.can_stop` for active work. Inspection and drafting remain available.

Supply the action to `schema` with its context. Start and stop take no context. Start works outside a project and lists installed plugins in the plugin field. Branch and run take an iteration. Change and explore take a branch. Integrate takes a target branch and source iteration. Apply takes an exploration. Discard takes either a branch or an exploration.

A Form gives `action`, `fields` (a self-contained JSON Schema for the request), `defaults` (starting values by request key), `limits` (applicable numeric limits such as `check_retries`, `repairs`, `model_turns`, `deadline_seconds`), `inputs` (the plugin’s InputDeclaration list for this action) and `row_kinds` from the [plugin contract](plugin-contract.md#questions-and-answers). Schema references resolve inside `fields`. Contextual defaults take precedence over field defaults. A form can have no fields to edit.

## Change and exploration requests

A change uses the operator’s instruction. An exploration uses a goal, scope and finite try budget. Integration is an exploration with a source iteration. A reference iteration can illustrate an intervention independently of the source. Use `Form.inputs` to choose a picker by kind, media types and multiplicity. Request `inputs` maps each supplied name to one local path, or to an ordered list of paths for a file declaration with `multiple: true`, even for one file. Omit unused optional inputs. The action’s `fields` schema gives the shape for each name. The sample count applies to each execution.

The form starts with the latest questions and summaries and the current artifact’s inputs and controls. Integration offers a single editable list from the target and source. Differing definitions have distinct IDs and their summary references follow those IDs. Send the resulting complete list. A question made from a row kind carries its `kind_id` and applicable constraints. Incorporate parameter values in the question text.

The operator keeps the content of every supplied input stable (PRD O7). When the caller accepts an upload it supplies a durable path and keeps the file available to retained work, including inherited cards after a branch or conversation is discarded. Additional runs and relative comparisons reuse the references. Replacing content at a path can pool answers about different inputs.

### Summaries and targets

A summary groups all subjects of one question’s scope. IDs are unique within the rubric. Match a fraction predicate’s threshold to the answer type. An objective guides planning. Every supplied condition is required for attainment. An empty list means no target. Mechanical comparisons use a named summary. An interpretive condition can name a reference iteration.

For starting summary s and try summary x, `relative` may be `difference` (x − s), `fractional_reduction` ((s − x) / s) or `fractional_increase` ((x − s) / s). Zero s makes either fraction undefined. Each assessment contains the original `condition`, `status` (met, unmet or inconclusive) and `reason`. See PRD S3–S4.

## Reading work

Every iteration and exploration includes `started_at` and `ended_at`. Use RFC 3339 timestamps with a UTC offset or `Z`. For example, a running exploration reports `"started_at": "2026-12-28T14:00:00Z", "ended_at": null`. Set `ended_at` when the item finishes, fails or stops. Additional runs leave both timestamps unchanged, even while a new run is active. An exploration ends when the search ends, independently of when the operator applies a choice.

The phase stays at the point of failure or stop. Results fill in as work proceeds. Usage includes nested work, so read the desired level without adding parent and child totals. Unknown model, token counts or cost are null.

### Iteration

An iteration keeps its identity as results arrive. `previous` identifies the actual basis iteration. When null, the diff starts from the project’s initial artifact if present, otherwise from empty. `request` is the operator instruction or proposed intervention, null until known. A try adds the proposer’s reason. Check objections and repair diagnostics appear in order. The editable artifact path becomes available once produced, including on unsuccessful cards. It points to an independent export of the complete file or directory. `change.diff` records the change from the iteration’s basis to the final available edit, including repairs, even when `change.summary` is absent.

History and retained files are available offline. Read project-owned paths from the current response. Optimus resolves them against the project’s present location, so a moved project returns new absolute paths. References to external inputs retain their original locations.

### Run

Use the absolute `output_dir` to display outputs. While a run is active it names the current attempt’s directory. The finished run names the result directory after any repair. File names are relative to it. A sample may have several files or none. A sample answer names its number, a file answer names its path, and a run answer has neither key.

The [worked iteration](fixtures/caller/iteration-more.json) supplies two pictures under one input name, `images`. The first run requests two samples and produces one realization with two files. The observer returned false for the image and could not judge the mask. A later run adds a third file. The combined median uses all three widths while the first run retains its own answers and summary.

### Exploration

An ordinary exploration has no source. The start identifies the initial iteration when present. Relative targets include a baseline run. Assessments reflect the last completed judgment. An exploration finishes on budget, goal or strategic stop, stops on interruption and fails on a halting error. Inspect its choices and actions in each case.

`choices` contains the applicable iteration IDs while awaiting adoption, including the start when present. `selected` is null until application. After application it identifies the branch’s new current artifact. All tries remain readable.

## Errors

The Error schema covers all commands. Every error carries `code` and a useful `message` string. A shortened display can use the full message in the returned object.

| Code | Additional data and caller response |
|---|---|
| `INVALID_REQUEST` | `fields` lists `field` (request path) and `message` for each correction. Keep the draft. |
| `BUSY` | Show the active operation or reservation message and keep the draft. |
| `NOT_FOUND` | Show the message for an unknown item or branch. |
| `NOT_A_PROJECT` | Offer project creation. |
| `FAILED` | Accepted work failed. Read the named `iteration` or `exploration` with show. A failed run also names `run` within its iteration. |
