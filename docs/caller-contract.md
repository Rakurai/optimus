# Optimus caller contract

This contract spells what a caller sends to `clo` and reads back: commands, request keys, the rubric document, results, errors and the closed sets. The [product requirements](PRD.md) own behavior, terminology and failure semantics, and each row cites the ID that owns it. The [plugin contract](plugin-contract.md) owns row kinds, question fields, output records, observations and evidence references, and this document points to them instead of respelling them. It describes the interface the PRD requires, not the CLI as implemented today. The Git encoding of a record is outside it, because a caller reads records only through `clo` (G1).

## 1 · Operations and requests

### Transport

| Spelling | Meaning | PRD |
|---|---|---|
| `--request <path>` or `--request -` | The request document: one JSON object whose keys are the request keys below. `-` reads stdin. | C1 |
| `--output json`, `-o json` | Selects the machine-readable mode. One success document on stdout, one error document on stderr. | C2 |
| `--project <dir>` | The project directory. Defaults to the current directory. | G3 |
| Positional argument or flag shown in the command column | Another spelling of the request key it names. Naming one input both ways is refused with `FIELD_COMBINATION`. | C1 |

### Commands

| ID | Operation | Command | Request keys | Result keys |
|---|---|---|---|---|
| O1 | Start | `clo start --request <path>` | `project_name`, `platform` | `project_name`, `platform`, `branch`, `commit` |
| O2 | Change | `clo change --request <path>` | `branch`, `instruction`, `context`, `inputs`, `rubric_edits`, `reference_commit`, `sample_count`, `execution_controls` | `branch`, `pinned_revision`, `try_id`, `commit`, `counts`, `outputs`, `observations`, `summaries`, `measurement_status`, `lesson`, `warnings` |
| O3 | Optimize | `clo optimize --request <path>` | `target`, `goal`, `scope`, `budget`, `target_conditions`, `direction`, `initial_instruction`, `context`, `inputs`, `rubric_additions`, `sample_count`, `execution_controls`, `reference_commit` | `optimization_id`, `branch`, `target`, `pinned_revision`, `commit`, `stop_reason`, `target_status`, `condition_results`, `members`, `candidates`, `counts`, `warnings` |
| O4 | Run | `clo run [--at <revision>] [--count <n>] [--combine <batch_id>…] --request <path>` | `at`, `count`, `combine`, `execution_controls` | `at`, `pinned_revision`, `execution_id`, `batch_id`, `counts`, `outputs`, `observations`, `summaries`, `combined`, `warnings` |
| O5 | History | `clo history [<branch>] --request <path>` | `branch` | `branch`, `cards` |
| O5 | Show | `clo show <ref> --request <path>` | `ref` | `record` |
| O6 | Integrate | `clo optimize --request <path>` with `integration_source` | The O3 keys, `integration_source`, `rubric_resolutions` | The O3 keys, `integration_source` |
| O9 | Apply | `clo apply <optimization_id> --select <commit> --request <path>` | `optimization_id`, `select` | `optimization_id`, `target`, `pinned_revision`, `commit`, `selection`, `checkout_updated`, `warnings` |
| O10 | Continue | `clo continue <optimization_id> --request <path>` | `optimization_id`, `inputs` | The O3 keys |
| O11 | Status | `clo status --request <path>` | None | `active`, `kind`, `run_id`, `branch`, `events_file`, `unfinished` |
| C1 | Schema | `clo schema <selector>` | `selector`, `operation` | `selector`, `schema` |
| C1 | Validate | `clo validate <operation> --request <path>` | `operation` and the request keys of that operation | `operation`, `valid`, `errors`, `effective` |

Every command except `schema` takes `--request` optionally. An absent request is an empty document. A key is spelled once, in the table that owns it, and keeps its spelling in every operation that takes it. The common keys and the per-operation result keys are defined in section 3. `clo run` also reads `--at`, `--count` and `--combine` as spellings of `at`, `count` and `combine` (O4, C4).

### Request keys

| Operation | Key | Type | Presence | Meaning | PRD |
|---|---|---|---|---|---|
| `start` | `project_name` | string | Required | Name of the new project | O1 |
| `start` | `platform` | string | Required | Registered platform. The destination is `--project`. | O1 |
| `change` | `branch` | string | Required | Existing branch the change builds on. Its tip is pinned at submission. | O2, O7 |
| `change` | `instruction` | string | Required | The builder's prescription and the change's only statement of intent. A change has no goal key. | O2, R3 |
| `change`, `optimize` | `context` | string | Optional | Deliberate caller context. Passed to the builder unchanged for a change. | R3 |
| `change`, `optimize`, `continue` | `inputs` | object | When the plugin requires any | Declared input name, from the plugin description's `inputs`, mapped to a list of caller source paths. A `file` input takes one path and a `directory` input takes one or more. The destination comes from the description and the caller never states it. | O2, O3, F3 |
| `change` | `rubric_edits` | list | Optional | Ordered rubric edit entries, below. The builder never sees them. | O2, M1 |
| `change`, `optimize` | `reference_commit` | string | Optional | Revision of the reference example. For a change the caller pastes what the builder should see into `context`. | O8, R3 |
| `change`, `optimize`, `run` | `sample_count` | integer | Optional | Positive sample request. Absent means the effective default in section 2. For `run` the key is `count`. | O2, O3, C4 |
| `change`, `optimize`, `run` | `execution_controls` | object | Optional | Control name, from the description's `execution_controls`, mapped to a value within the declared bounds | O2, N1 |
| `optimize` | `target` | string | Required | Existing branch to optimize. Its tip is pinned at submission. | O3, O7 |
| `optimize` | `goal` | string | Required | The desired outcome. May be qualitative. | O3, S3 |
| `optimize` | `scope` | string | Required | Statement of what the search may explore. The effective surface is enforced separately. | O3 |
| `optimize` | `budget` | integer | Required | Finite number of try slots | O3, S1 |
| `optimize` | `target_conditions` | list | Optional | Condition entries, all required. Section 2. | S3, S4 |
| `optimize` | `direction` | object | Optional | `sense` (`maximize` or `minimize`) and `summary_id`, naming a declared summary. Never rubric content. | M2, C1 |
| `optimize` | `initial_instruction` | string | Optional | Applies until the first completed member | O3 |
| `optimize` | `rubric_additions` | list | Optional | Rubric edit entries with `op` `add` only | O3, M1 |
| `optimize` | `integration_source` | string | Optional | Source revision or branch. Its presence makes the request an integration. | O6 |
| `optimize` | `rubric_resolutions` | list | When resolving a conflict | One entry per conflicting ID, below | O6 |
| `run` | `at` | string | Optional | Revision to execute. Absent means the project's current artifact. | O4 |
| `run` | `count` | integer | Optional | Positive sample request | O4, C4 |
| `run` | `combine` | list | Optional | Batch IDs at that revision to include in the combined view | O4, C4 |
| `apply` | `optimization_id` | string | Required | A finished optimization | O9 |
| `apply` | `select` | string | Required | SHA of a completed member or the starting revision | O9, S2 |
| `continue` | `optimization_id` | string | Required | An unfinished optimization | O10 |
| `history` | `branch` | string | Required | Branch whose cards are listed | O5 |
| `show` | `ref` | string | Required | A branch, an optimization ID or a commit | O5 |
| `schema` | `selector` | string | Required | One selector from the schema table | C1 |
| `schema` | `operation` | string | With selector `request` | Operation whose request is described | C1 |
| `validate` | `operation` | string | Required | Any operation above | C1 |

The same positional arguments and flags spell `branch`, `target`, `at`, `count`, `combine`, `optimization_id`, `select`, `ref` and `selector`. `continue` accepts no limit of its own, and the limits recorded at the optimization's start apply (O10, F3).

### Rubric edit entries

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `op` | Required | `add`, `replace` or `remove` | M1 |
| `target` | Required | `question` or `summary` | M1, M2 |
| `id` | Required | `question_id` or `summary_id` the entry addresses. For `add` it names the new one. | M1 |
| `definition` | For `add` and `replace` | A question or summary declaration, spelled in section 2 | M1, M2 |

The entries apply in order to the branch rubric. An entry that addresses an unknown ID, or removes a question a summary or direction still names, is a field error (C1).

### Rubric conflict

| Part | Spelling | PRD |
|---|---|---|
| Refusal | Error code `RUBRIC_CONFLICT`. `details.conflicts` lists one entry per conflicting question or summary: `id`, `target` (the target branch's definition) and `source` (the source's definition). | O6, C2 |
| Resolution | The caller sends the same request again with `rubric_resolutions`. One entry per conflicting ID: `id`, `choice` (`target`, `source` or `replacement`) and `definition` when the choice is `replacement`. | O6, A7 |
| Validation | `clo validate optimize` reports the same conflicts in `errors` with code `RUBRIC_CONFLICT` | C1 |

### Schema and validation

| Selector | Returns | PRD |
|---|---|---|
| `manifest` | JSON Schema of the project manifest | C1 |
| `policy` | JSON Schema of the policy document, including the default sample count | C1, N1 |
| `rubric` | JSON Schema of the rubric document in section 2 | C1, M1 |
| `request <operation>` | JSON Schema of that operation's request, with valid reductions and invalid combinations | C1 |
| `controls` | JSON Schema of the effective controls in section 2, with their defaults and bounds | C1, N1 |
| `plugin` | The active plugin's declarations as JSON Schema: identity, inputs, environment names, configuration, sampling and `execution_controls` | C1 |
| `row-kinds` | The plugin's `row_kinds` and `measurements` as the plugin contract declares them | C1 |

`clo schema` and `clo validate` make no model call and have no side effect. A validate result has these keys, and the success document wraps them in the common keys of section 3.

| Key | Meaning | PRD |
|---|---|---|
| `valid` | Boolean | C1 |
| `errors` | List of `path` (field path), `code` (a field error code of section 4) and `correction` | C1 |
| `effective` | The controls and defaults the CLI would apply to this request, spelled as the effective controls of section 2, so the request cannot validate under one default and run under another | C1, N1 |

## 2 · Rubric, conditions and controls

### Rubric document

| Part | Spelling | PRD |
|---|---|---|
| Path | `clo/rubric.json` on the branch tip. Read at any commit like any file in the tree. | M1 |
| Absent file | Zero questions and zero summaries | M1 |
| Top-level keys | `questions` and `summaries`, each a list | M1, M2 |
| `questions` entry | A question with the keys the plugin contract lists under "Question fields" | M1 |
| `summaries` entry | A summary declaration, below | M2 |

A target condition, a direction and a form row are not rubric content. A form offers the plugin's `row_kinds` (use `clo schema row-kinds`), and a question and its summary are separate declarations.

### Question made from a row kind

| Part | Rule | PRD |
|---|---|---|
| `kind_id` | The question carries the `kind_id` of the kind it was made from | M1 |
| Copied keys | `answer_type`, `source`, `subject_scope`, `measurement`, `units`, `bounds` and `allowed_values` are the kind's values, restricted by the caller only where the kind allows | C1 |
| Kind `parameters` | Inputs to the form only. A value appears in the question `text` and the rubric stores no parameter key. | M1 |
| `question_id`, `text` | Written by the caller | M1 |

### Summary declaration

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `summary_id` | Required | Unique within the rubric. Conditions and `direction` name it. | M2, S3 |
| `question_id` | Required | The question summarized | M2 |
| `subject_scope` | Required | `execution`, `sample` or `output`, the scope of the subjects summarized | M2 |
| `grouping` | Required | `all` (every subject of the scope in the try) or `by_sample` | M2 |
| `operation` | Required | `count`, `fraction`, `median` or `range` | M2 |
| `predicate` | With `fraction` | `comparator` and `threshold`, as in a mechanical condition | M2 |

### Target conditions

`target_conditions` is a list of entries and every entry is required (S3). Each entry has a `condition_id`, unique within the request, and a `type`.

| Type | Key | Presence | Meaning | PRD |
|---|---|---|---|---|
| `mechanical` | `summary_id` | Required | The declared summary the predicate reads | S3 |
| `mechanical` | `comparator` | Required | `lt`, `le`, `gt`, `ge`, `eq` or `ne` | S3 |
| `mechanical` | `threshold` | Required | Number or boolean compared with the summary, or with the relative quantity when `relative` is present | S3 |
| `mechanical` | `relative` | Optional | `against` (`starting_artifact`) and `form`, below | S4 |
| `interpretive` | `text` | Required | The condition the evaluator answers | S3 |
| `interpretive` | `reference` | Optional | `commit` of a revision whose recorded evidence the evaluator receives | S3, R1 |

| `relative.form` | Quantity the comparator and threshold apply to, with s the starting artifact's summary value and x the try's | PRD |
|---|---|---|
| `fractional_reduction` | (s − x) / s | S4 |
| `fractional_increase` | (x − s) / s | S4 |
| `difference` | x − s | S4 |

A form that divides by an s of zero is undefined, and the request is refused with `RELATIVE_CONDITION_UNDEFINED` before a try is spent (S4).

### Effective controls

`clo schema controls` publishes each control's type, default and bounds. A validate result reports the values in `effective`. A bound is published, never restated here.

| Control | Key in `effective` | Owner | Request may override | Bounds | PRD |
|---|---|---|---|---|---|
| Sample count | `sample_count` | Optimus policy document (`clo/policy.yaml` today) holds the project default | Yes, with `sample_count` or `count` | Positive integer, published by `controls` | N1, C1 |
| Try budget | `budget` | The request | Required in the request for `optimize` | Positive integer | S1 |
| Check retries | `check_retries` | Optimus policy document | No | Non-negative integer, published by `controls` | F1, N1 |
| Repairs | `repairs` | Optimus policy document | No | Non-negative integer, published by `controls` | F1, N1 |
| Model turns | `model_turns` | Optimus policy document | No | Positive integer, published by `controls` | N1 |
| Deadlines | `deadlines` | Optimus policy document. An object with `agent_seconds`, `execution_seconds` and `observation_seconds`. | No | Positive numbers, published by `controls` | N1 |
| Plugin execution controls | `execution_controls` | The plugin description's `execution_controls` | Yes, with `execution_controls`, within the declared bounds | As declared. Within the N1 deadlines. | N1, P1 |

The operator sets a project default by editing the policy document on a branch. A request overrides only the rows marked "Yes" (O7).

## 3 · Results and errors

### Common keys

Every document, success or error, carries the keys that apply to it (C2). A key that does not apply is absent.

| Key | Meaning | PRD |
|---|---|---|
| `operation` | The operation name used in section 1 | C2 |
| `run_id` | Identity of the operation, where one is assigned. A read assigns none. | C2 |
| `disposition` | One value of the disposition set in section 4 | C2 |
| `branch` | The branch the operation worked on. For `optimize` it is `optimize/<id>`. | C2, G1 |
| `target` | The branch designated to receive a result | C2, G3 |
| `pinned_revision` | The tip SHA pinned at submission | O7 |
| `optimization_id`, `try_id` | Identities, where applicable | C2 |
| `commit` | The resulting commit. For `optimize` the end commit, for `apply` the merge commit. | C2 |
| `counts` | Object of integers: `samples_requested`, `samples_actual`, `attempts`, `completed` and `abandoned` | C2 |
| `warnings` | List of strings | C2 |
| `stop_reason` | A value of the stop reason set in section 4 | S1 |
| `target_status` | A value of the target status set in section 4 | S3 |

### Result keys by operation

| Key | Operations | Shape | PRD |
|---|---|---|---|
| `project_name`, `platform` | `start` | Strings | O1 |
| `outputs` | `change`, `run` | List of output records as the plugin contract spells them. Each holds its evidence reference. | G2, O4 |
| `observations` | `change`, `run` | List of observations as the plugin contract spells them | M1 |
| `summaries` | `change`, `run` | List of `summary_id`, `value`, `total`, `available` and `missing`. `value` is absent when no available answer exists. | M2 |
| `measurement_status` | `change` | A value of the measurement status set in section 4 | F2 |
| `lesson` | `change` | String, absent when none exists | F2 |
| `condition_results` | `optimize`, `continue` | List of `condition_id`, `status` (a target status) and `evidence`. Each is the last assessed completed member's result. | S3 |
| `members` | `optimize`, `continue` | List in order of `try_id`, `ordinal`, `kind` (`optimization_try` or `abandoned_member`) and `commit` | G1 |
| `candidates` | `optimize`, `continue` | The starting revision and each completed member: `commit`, `role` (`start` or `member`), `try_id` when a member, and `evidence` (a list of evidence references) | S2, O3 |
| `integration_source` | `optimize` | The source as submitted | O6 |
| `execution_id`, `batch_id` | `run` | Strings | C4 |
| `at` | `run` | The revision executed | O4 |
| `combined` | `run`, when `combine` is present | The combined view of C4, spelled with batches | C4 |
| `selection` | `apply` | `selected_commit` and `selection_commit` (present only when one was written) | O9 |
| `checkout_updated` | `apply` | Boolean | G3 |
| `cards`, `record` | `history`, `show` | Card and record documents | O5 |
| `active`, `kind`, `events_file`, `unfinished` | `status` | Spelled with the status result | O11 |
| `valid`, `errors`, `effective` | `validate` | Section 1 | C1 |
| `selector`, `schema` | `schema` | A selector and its JSON Schema | C1 |

### Error document

The error document is written to stderr as one JSON object. Its `disposition` is the category.

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `code` | Required | An error code of section 4 | C2 |
| `category` | Required | `refusal`, `abandonment`, `halt` or `interruption` | C2, F2 |
| `stage` | Required | A stage of section 4 | C2 |
| `message` | Required | Text for a person. A caller never parses it. | C2 |
| `guidance` | Required | Retry or continuation guidance, as text | C2, F3 |
| `last_durable` | When available | `commit`, with `optimization_id` and `try_id` when they apply | C2, F2 |
| `lesson` | `CHANGE_ABANDONED`, when one exists | The evaluator's lesson. No commit is made. | F2 |
| `details` | Per code, below | Object whose keys depend on the code | C2 |

| Code | `details` keys | PRD |
|---|---|---|
| `INVALID_REQUEST` | `errors`, spelled as a validate result | F2, C1 |
| `TARGET_MOVED` | `expected` and `actual`, each a commit SHA | G3 |
| `RUBRIC_CONFLICT` | `conflicts`, spelled in section 1 | O6 |
| `RUN_IN_PROGRESS` | `run_id`, `kind` and `events_file` of the active operation | G3, O11 |
| `TARGET_RESERVED` | `optimization_id` holding the reservation | G3 |
| `DIRTY_CHECKOUT` | `paths`, a list of the changed paths | G3 |

### Exit codes

| Category | Exit code | Disposition | PRD |
|---|---|---|---|
| None (success) | 0 | `succeeded`, `finished_unapplied` or `merged` | C2 |
| `refusal` | 1 | `refused` | C2 |
| `abandonment` | 1 | `abandoned` | C2 |
| `halt` | 2 | `halted` | C2, F2 |
| `interruption` | 130 | `interrupted` | C2, F3 |

## 4 · Closed sets

Every set is closed and every code is upper snake case, except the lower snake words of the sets that are not codes (C2).

### Record kinds

| Kind | G1 record | PRD |
|---|---|---|
| `project_setup` | Project setup | G1 |
| `change` | Change | G1 |
| `optimization_try` | Completed optimization try | G1 |
| `optimization_start` | Optimization start | G1 |
| `abandoned_member` | Abandoned member | G1 |
| `optimization_end` | Optimization end | G1 |
| `selection` | Selection | G1 |
| `adoption` | Adoption | G1 |

### Stop reasons, target statuses, dispositions and measurement statuses

| Set | Values | PRD |
|---|---|---|
| Stop reason | `budget_exhausted`, `target_met`, `strategic_stop` | S1 |
| Target status | `met`, `unmet`, `inconclusive`, `none` | S3 |
| Disposition | `succeeded` (the operation completed), `finished_unapplied` (a search ended and no selection was applied), `merged` (an apply landed), `refused`, `abandoned`, `halted`, `interrupted` | C2 |
| Measurement status | `measured`, `unscored` (output exists and no requested measurement succeeded) and `no_rubric` (a deliberately empty rubric) | F2, M1 |

### Stages

| Stage | Meaning | PRD |
|---|---|---|
| `input` | The request was checked | F2 |
| `project_state` | Branch, checkout and reservation were checked | G3 |
| `proposal` | A proposal was requested | F2 |
| `build` | The builder worked | F2 |
| `check` | The Check stage inspected the candidate | F1 |
| `execution` | The plugin executed an attempt | F1 |
| `observation` | Measurements were taken | F2 |
| `evaluation` | The evaluator wrote a lesson or judged a condition | F2 |
| `persistence` | A record or a merge was being written | F2 |
| `apply` | A selection was applied | O9 |

### Error codes

| Code | Category | Exit | Stage | Source | PRD |
|---|---|---|---|---|---|
| `INVALID_REQUEST` | `refusal` | 1 | `input` | A request with one or more field errors | F2, C1 |
| `NOT_A_PROJECT` | `refusal` | 1 | `project_state` | No manifest on any branch tip of the directory | G1 |
| `DESTINATION_NOT_EMPTY` | `refusal` | 1 | `project_state` | `start` would overwrite existing work | O1 |
| `BRANCH_NOT_FOUND` | `refusal` | 1 | `project_state` | A named branch is missing | G3, C2 |
| `REVISION_NOT_FOUND` | `refusal` | 1 | `project_state` | A named revision, reference or integration source is missing | O4, O6 |
| `OPTIMIZATION_NOT_FOUND` | `refusal` | 1 | `project_state` | No optimization has that ID | F3, O9 |
| `DIRTY_CHECKOUT` | `refusal` | 1 | `project_state` | The target is checked out in the project directory with changes | G3 |
| `BRANCH_IN_USE` | `refusal` | 1 | `project_state` | The target is checked out in another worktree | G3 |
| `RUN_IN_PROGRESS` | `refusal` | 1 | `project_state` | Another operation that writes owns the project, including `clo run` | G3, C2 |
| `TARGET_RESERVED` | `refusal` | 1 | `project_state` | An unmerged optimization branch reserves the target | G3 |
| `TARGET_MOVED` | `refusal` | 1 | `project_state` | An external writer moved the target | G3, C2 |
| `INVALID_FILE` | `refusal` | 1 | `input` | A supplied input path is refused | O7 |
| `INPUT_MISSING` | `refusal` | 1 | `input` | A required external input is missing on continue | F3 |
| `RUBRIC_CONFLICT` | `refusal` | 1 | `input` | Conflicting rubric edits need resolution | O6 |
| `REFERENCE_MISSING` | `refusal` | 1 | `input` | A required reference for a relative condition cannot be produced | S4 |
| `RELATIVE_CONDITION_UNDEFINED` | `refusal` | 1 | `input` | The requested comparison is undefined | S4 |
| `OPTIMIZATION_UNFINISHED` | `refusal` | 1 | `apply` | Apply was requested before an end commit | S2 |
| `OPTIMIZATION_FINISHED` | `refusal` | 1 | `project_state` | Continue was requested on a finished optimization | O10 |
| `ALREADY_APPLIED` | `refusal` | 1 | `apply` | The optimization is already applied | S2, O10 |
| `NOT_A_MEMBER` | `refusal` | 1 | `apply` | The selection is an abandoned try or an unrelated revision | S2 |
| `CHANGE_ABANDONED` | `abandonment` | 1 | `build`, `check` or `execution` | The change could not produce a valid candidate within bounds. It carries `lesson` when one exists. | F2 |
| `PROPOSAL_UNAVAILABLE` | `halt` | 2 | `proposal` | No valid proposal after bounded attempts | F2 |
| `INFRASTRUCTURE_UNAVAILABLE` | `halt` | 2 | Any of `execution`, `observation` or `evaluation` | Unavailable infrastructure | F2 |
| `AUTHENTICATION_FAILED` | `halt` | 2 | Any stage that uses a credential | A required credential was refused | F2 |
| `STREAM_BROKEN` | `halt` | 2 | Any stage that uses a model | A model stream ended abnormally | F2 |
| `DEADLINE_EXCEEDED` | `halt` | 2 | Any stage with a deadline | An N1 deadline lapsed before usable output | F2, N1 |
| `PERSISTENCE_FAILED` | `halt` | 2 | `persistence` | A completed result or a merge did not land. `last_durable` identifies what did. | F2 |
| `UNCLASSIFIED_HALT` | `halt` | 2 | Any | The ending could not be classified | F2 |
| `INTERRUPTED` | `interruption` | 130 | Any | The caller sent SIGINT | F3, C2 |

### Field error codes

| Code | Meaning | PRD |
|---|---|---|
| `FIELD_REQUIRED` | A required key is absent | C1 |
| `FIELD_UNKNOWN` | A key the operation does not take | C1 |
| `FIELD_TYPE` | A value of the wrong type | C1 |
| `FIELD_BOUNDS` | A value outside its declared bounds | C1, N1 |
| `FIELD_VALUE` | A value outside its allowed set | C1 |
| `FIELD_COMBINATION` | Keys that cannot be given together, including one input named twice | C1 |
| `ID_UNKNOWN` | A question, summary, condition, batch or input name that does not exist | C1, M2 |
| `INPUT_UNDECLARED` | An input name the plugin description does not declare | O2 |
| `RUBRIC_CONFLICT` | Conflicting rubric edits | O6 |
