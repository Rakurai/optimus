# Optimus caller contract

This is the target CLI for local callers. The [PRD](PRD.md) owns behavior. [Examples](fixtures/caller/) are complete JSON documents for building a caller before the CLI ships. The document types live in [clo.models.caller](../src/clo/models/caller.py). A caller can operate through the CLI without importing Python.

## Transport and commands

Use `clo <command> --project <directory> --request <path> --output json`. The project defaults to the current directory. Use `-` for a request on stdin. A request is one JSON object. Omit it for empty input. Commands wait for completion. Success writes one result to stdout and exits 0. Failure writes one error to stderr and exits 1. Paths use the local filesystem. Item identities are opaque strings stable from acceptance through completion.

| Command | Request keys | Success document |
|---|---|---|
| `start` | `folder`, `name`, `plugin` from the start form. The folder is the new project. | Project |
| `status` | None | Project |
| `history` | `branch`, optional positive `page` starting at 1 | History |
| `show` | `id` of an iteration or exploration | Iteration or Exploration |
| `schema` | `action` and applicable context below | Form |
| `branch` | `iteration`, new `name` | Project |
| `change` | ChangeRequest | Iteration |
| `optimize` | OptimizeRequest for exploration or integration | Exploration |
| `run` | `iteration`, positive integer `count` | Iteration with the additional run |
| `apply` | `exploration`, `iteration` from its choices | Exploration with selection |
| `stop` | None | Project |
| `discard` | Either `exploration` or `branch` | Project |

### Project and history

[Project](fixtures/caller/status.json) gives `project` (name), `plugin` (installed name), `default_branch`, `branches`, `running` and `watch`. Each branch has a unique `name`, `from` (origin branch name and iteration ID as `{branch, iteration}`, or null), `current` (iteration ID or null) and `actions`. See [empty](fixtures/caller/status-empty.json) and [active](fixtures/caller/status-active.json) projects. Follow `current` to find the basis of the next change, even when a newer card exists.

`running` is null when idle. Otherwise it gives `operation` (change, optimize or run), `on` (iteration ID for change or additional run, exploration ID for optimize) and boolean `can_stop`. Read that item with `show`. The project publishes an absolute `watch` path. Start watching that path and then reread the current state. Optimus touches it on visible changes. Notices have no payload and may coalesce. Refresh the project and visible history or items on a notice.

[History](fixtures/caller/history.json) returns `branch`, `page`, nullable `next_page` and `items` in display order, newest first. Each entry is a whole iteration or exploration. A group contains its own tries in chronological order. A caller displays the supplied entries once, including running, failed and stopped work.

For a branch made from a card, `history` includes the source cards through the chosen card, followed in time by the new branch’s own work. Inherited cards keep their IDs and original `branch` values. Discarding the source branch leaves this history intact.

For example, [create sunrise](fixtures/caller/request-branch.json) from `i2` on `warmer-light`. The [history response](fixtures/caller/history.json) for `sunrise` lists `i2` and its predecessor `i1`, newest first, even after discarding `warmer-light`. A later `i3` on `warmer-light` never appears on `sunrise`.

### Forms and actions

Read `actions` on the object in question. These arrays name currently available operations. A branch can offer `change`, `explore`, `integrate` (receive a finding) and `discard`. An iteration can offer `branch`, `integrate` (supply a finding), `run` and `stop`. An exploration can offer `apply`, `discard` and `stop`. Use `running.can_stop` for the active operation. A caller can inspect items and edit drafts independently.

| Action | Context keys for schema | Example |
|---|---|---|
| start | None, works outside a project. Plugin choices are in the plugin field. | [Start](fixtures/caller/form-start.json) |
| branch | `iteration` | [Branch](fixtures/caller/form-branch.json) |
| change | `branch` | [Change](fixtures/caller/form-change.json) |
| explore | `branch` | [Explore](fixtures/caller/form-explore.json) |
| integrate | target `branch`, `source` iteration | [Integrate](fixtures/caller/form-integrate.json) |
| run | `iteration` | [Run](fixtures/caller/form-run.json) |
| apply | `exploration` | [Apply](fixtures/caller/form-apply.json) |
| discard | `branch` or `exploration` | [Discard](fixtures/caller/form-discard.json) |
| stop | None | [Stop](fixtures/caller/form-stop.json) |

A Form gives `action`, `fields` (a self-contained JSON Schema for the request), `defaults` (starting values by request key), `limits` (applicable numeric limits such as `check_retries`, `repairs`, `model_turns`, `deadline_seconds`) and `row_kinds` from the [plugin contract](plugin-contract.md#questions-and-answers). Schema references resolve inside `fields`. Contextual defaults take precedence over field defaults. A form can have no fields to edit. Pair each form example with the corresponding `request-<action>.json` in [the examples](fixtures/caller/). For explore the request is named `request-optimize.json`.

## Change and exploration requests

[Change](fixtures/caller/request-change.json) takes `instruction` (text). [Explore](fixtures/caller/request-optimize.json) takes `goal`, `scope` (text), `max_tries` (positive integer) and optional `first_idea` (text), `objective` and `conditions`. [Integrate](fixtures/caller/request-integrate.json) adds `source`, the iteration to draw from. Both exploration forms submit to `optimize`.

| Common key | Value |
|---|---|
| `branch` | Target branch name |
| `sample_count` | Positive integer requested per execution |
| `questions` | Full ordered list of plugin Question objects, possibly empty |
| `summaries` | List of requested reductions, default empty |
| `inputs` | Supplied input name to local path, default empty |
| `controls` | Plugin execution controls, default empty |
| `context` | Optional operator text, default empty |
| `reference` | Optional reference iteration ID |

The form starts with the latest questions and summaries and the current artifact’s inputs and controls. Integration offers a single editable list from the target and source. Differing definitions have distinct IDs and their summary references follow those IDs. Send the resulting complete list. A question made from a row kind carries its `kind_id` and applicable constraints. Incorporate parameter values in the question text.

### Summaries and targets

Each summary names a unique `summary_id`, a `question_id` and an `operation` over all subjects of that question’s scope. Use `count`, `median`, `range` or `fraction`. Only fraction takes a `predicate` with `comparator` and `threshold`. Comparators are `lt`, `le`, `gt`, `ge`, `eq` and `ne`. Use a threshold matching the answer type. A reduction returns `summary_id`, `value` (number or null), `total`, `available` and `missing` counts.

An objective is `{summary_id, sense}` with sense `maximize` or `minimize`. Each entry of `conditions` is required for attainment. An empty list means no target.

| Condition type | Other keys |
|---|---|
| `mechanical` | `summary_id`, `comparator`, numeric `threshold`, optional `relative` |
| `interpretive` | `text`, optional `reference` iteration ID |

For starting summary s and try summary x, `relative` may be `difference` (x − s), `fractional_reduction` ((s − x) / s) or `fractional_increase` ((x − s) / s). Zero s makes either fraction undefined. Each assessment contains the original `condition`, `status` (met, unmet or inconclusive) and `reason`. See PRD S3–S4.

## Reading work

States are `running`, `finished`, `failed` and `stopped`. The phase is `proposing`, `building`, `checking`, `executing`, `scoring` or `recording`. Retain the phase reached on failure or stop. A nullable `error` carries the cause. Lists fill as results arrive. Each `usage` list covers the work of that object, including nested work. Read the desired level without adding parent and child totals. Entries have `role`, `model`, `elapsed_seconds`, `input_tokens`, `output_tokens` and `cost`. Unknown model, token counts or cost are null.

### Iteration

Compare [running](fixtures/caller/iteration-running.json), [failed](fixtures/caller/iteration-failed.json), [stopped](fixtures/caller/iteration-stopped.json) and [finished](fixtures/caller/iteration-finished.json) examples. Each is an alternative outcome for the same ID.

| Keys | Meaning |
|---|---|
| `kind`, `id`, `branch`, `previous` | Kind `iteration`, stable ID, branch name and actual basis iteration ID or null |
| `state`, `phase`, `error`, `actions`, `usage` | Lifecycle and available operations |
| `request`, `reason` | Operator instruction or proposed intervention, null until known. A try adds the proposer’s reason when available. |
| Common request keys, `plugin` | Effective assignment and plugin identity with `plugin` and `revision` |
| `change`, `repairs` | Edit with `summary` and `diff`, null until available, and ordered Check and repair diagnostics as strings |
| `artifact` | Absolute local path to the editable artifact, omitted until produced |
| `runs`, `combined` | Runs in order. With multiple runs include reductions over their pooled answers. |
| `assessments`, `lesson` | Applicable condition assessments and nullable interpretation |

### Run

Each run has an `id`, `state`, `phase`, `error`, `usage`, absolute `output_dir`, integer `requested`, `realized` and `file_count`, lists of `samples`, `answers` and `summaries` (reductions), and optional `limitation` such as `single_realization`. Use `output_dir` directly to display outputs. While a run is active it names the current attempt’s directory. The finished run names the result directory of the execution that counts, including after repair. [Additional run](fixtures/caller/iteration-more.json) shows unchanged original answers and combined summaries.

Each sample carries `number`, `settings`, `files` (paths relative to the run directory) and optional `error`. A failed sample can appear with no files. An answer has `question` (question ID), optional `sample` (number) or `file` (relative path), and either `value` or `unavailable` (reason). Neither subject key means the whole run. Optional `note` gives commentary.

### Exploration

Compare [running](fixtures/caller/exploration-running.json), [ended](fixtures/caller/exploration-ended.json), [stopped](fixtures/caller/exploration-stopped.json), [applied](fixtures/caller/exploration-applied.json) and [integration](fixtures/caller/integration.json).

An Exploration carries the OptimizeRequest fields plus `kind` (`exploration`), `id`, `state`, `phase`, `error`, `actions` and `usage`. The `source` is null for ordinary exploration. The nullable `start` identifies the initial iteration. Relative targets include a `baseline` Run. The ordered `tries` are complete Iterations. The last assessment appears in `assessments` with overall `target` (met, unmet, inconclusive or null for no conditions). The nullable `stop_reason` explains why work ended. An exploration ends as finished on budget, goal or strategic stop, stopped on interruption, and failed on a halting error. Inspect its choices and actions in each case.

`choices` contains the applicable iteration IDs while awaiting adoption, including the start when present. `selected` is null until application. After application it identifies the branch’s new current artifact. All tries remain readable.

## Errors

Every error carries `code` and a useful `message` string. A shortened display can use the full message in the returned object.

| Code | Additional data and caller response |
|---|---|
| [INVALID_REQUEST](fixtures/caller/error-invalid-request.json) | `fields` lists `field` (request path) and `message` for each correction. Keep the draft. |
| [BUSY](fixtures/caller/error-busy.json) | Show the active operation or reservation message and keep the draft. |
| [NOT_FOUND](fixtures/caller/error-not-found.json) | Show the message for an unknown item or branch. |
| [NOT_A_PROJECT](fixtures/caller/error-not-a-project.json) | Offer project creation. |
| [FAILED](fixtures/caller/error-failed.json) | Accepted work failed. Read the named `iteration` or `exploration` with show. A failed run also names `run` within its iteration. |
