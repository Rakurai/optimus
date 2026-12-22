# Optimus caller contract

This contract spells what a caller sends to `clo` and reads back: commands, request keys, the rubric document, results, errors and the closed sets. The [product requirements](PRD.md) own behavior, terminology and failure semantics, and each row cites the ID that owns it. The [plugin contract](plugin-contract.md) owns row kinds, question fields, output records, observations and evidence references, and this document points to them instead of respelling them. It describes the interface the PRD requires, not the CLI as implemented today. The Git encoding of a record is outside it, because a caller reads records only through `clo` (G1).

## 1 · Operations and requests

### Transport

| Spelling | Meaning | PRD |
|---|---|---|
| `--request <path>` or `--request -` | The request document: one JSON object whose keys are the request keys below. `-` reads stdin. | C1 |
| `--output json`, `-o json` | Selects the machine-readable mode. One success document on stdout, one error document on stderr. | C2 |
| `--project <dir>` | The project directory. Defaults to the current directory. | G3 |
| `--events <path>` | The event file of an operation that writes. Defaults as section 6 spells. | C3 |
| Positional argument or flag shown in the command column | Another spelling of the request key it names. Naming one input both ways is refused with `FIELD_COMBINATION`. | C1 |

### Commands

| ID | Operation | Command | Request keys | Result keys |
|---|---|---|---|---|
| O1 | Start | `clo start --request <path>` | `project_name`, `platform` | `project_name`, `platform`, `branch`, `commit` |
| O2 | Change | `clo change --request <path>` | `branch`, `instruction`, `context`, `inputs`, `rubric_edits`, `reference_commit`, `sample_count`, `execution_controls` | `branch`, `pinned_revision`, `try_id`, `commit`, `checkout_updated`, `counts`, `outputs`, `observations`, `summaries`, `measurement_status`, `lesson`, `warnings` |
| O3 | Optimize | `clo optimize --request <path>` | `target`, `goal`, `scope`, `budget`, `target_conditions`, `direction`, `initial_instruction`, `context`, `inputs`, `rubric_additions`, `sample_count`, `execution_controls`, `reference_commit` | `optimization_id`, `branch`, `target`, `pinned_revision`, `commit`, `stop_reason`, `target_status`, `condition_results`, `members`, `candidates`, `counts`, `warnings` |
| O4 | Run | `clo run [--at <revision>] [--count <n>] [--combine <batch_id>…] --request <path>` | `at`, `count`, `combine`, `inputs`, `execution_controls` | `at`, `pinned_revision`, `execution_id`, `batch_id`, `counts`, `outputs`, `observations`, `summaries`, `combined`, `failures`, `warnings` |
| O5 | History | `clo history [<branch>] [--limit <n>] [--before <commit>] --request <path>` | `branch`, `limit`, `before` | `branch`, `cards`, `next_before` |
| O5 | Show | `clo show <ref> [--view <view>] [--path <path>] [--combine <batch_id>…] --request <path>` | `ref`, `view`, `path`, `combine` | The key the `view` names in section 5: `record`, `diff`, `rubric`, `artifact` or `batches`, with `combined` when `combine` is present. A `batches` result also carries `warnings`. |
| O6 | Integrate | `clo optimize --request <path>` with `integration_source` | The O3 keys, `integration_source`, `rubric_resolutions` | The O3 keys, `integration_source` |
| O9 | Apply | `clo apply <optimization_id> --select <commit> --request <path>` | `optimization_id`, `select` | `optimization_id`, `target`, `pinned_revision`, `commit`, `selection`, `checkout_updated`, `warnings` |
| O10 | Continue | `clo continue <optimization_id> --request <path>` | `optimization_id`, `inputs` | The O3 keys |
| O11 | Status | `clo status --request <path>` | None | `active`, `kind`, `run_id`, `at`, `pinned_revision`, `branch`, `events_file`, `unfinished` |
| G2 | Evidence | `clo evidence --request <path>` | `references` | `results` |
| C1 | Schema | `clo schema <selector>` | `selector`, `operation` | `selector`, `schema` |
| C1 | Validate | `clo validate <operation> --request <path>` | `operation` and the request keys of that operation | `operation`, `valid`, `errors`, `effective` |

Every command except `schema` takes `--request` optionally. An absent request is an empty document. A key is spelled once, in the table that owns it, and keeps its spelling in every operation that takes it. The common keys and the per-operation result keys are defined in section 3. `clo run` also reads `--at`, `--count` and `--combine` as spellings of `at`, `count` and `combine` (O4, C4). A value given by flag and by request key together is refused with `INVALID_REQUEST`, `FIELD_VALUE` on that key, whatever the two values are.

### Request keys

| Operation | Key | Type | Presence | Meaning | PRD |
|---|---|---|---|---|---|
| `start` | `project_name` | string | Required | Name of the new project | O1 |
| `start` | `platform` | string | Required | Registered platform. The destination is `--project`. | O1 |
| `change` | `branch` | string | Required | Existing branch the change builds on. Its tip is pinned at submission. | O2, O7 |
| `change` | `instruction` | string | Required | The builder's prescription and the change's only statement of intent. A change has no goal key. | O2, R3 |
| `change`, `optimize` | `context` | string | Optional | Deliberate caller context. Passed to the builder unchanged for a change. | R3 |
| `change`, `optimize`, `continue`, `run` | `inputs` | object | When the plugin requires any | Declared input name, from the plugin description's `inputs`, mapped to a list of caller source paths. A `file` input takes one path and a `directory` input takes one or more. The destination comes from the description and the caller never states it. A `run` freezes the files and passes `execute` each name mapped to the frozen file, or to the directory holding the files under their base names. It never reads an input from the operator's checkout. A supplied input overrides a same-named file in the revision's tree for that run only. A file committed at its destination is readable through the `project_dir` the plugin receives, so a caller need not supply it again. | O2, O3, F3, O4 |
| `change` | `rubric_edits` | list | Optional | Ordered rubric edit entries, below, with `op` `add`, `replace` or `remove`. The builder never sees them. | O2, M1 |
| `change`, `optimize` | `reference_commit` | string | Optional | Revision of the reference example. In an optimization the proposer receives it (R1). A change has no proposer, so the caller pastes what the builder should see into `context`. | O8, R1, R3 |
| `change`, `optimize`, `run` | `sample_count` | integer | Optional | Positive sample request. Absent means the effective default in section 2. For `run` the key is `count`. | O2, O3, C4 |
| `change`, `optimize`, `run` | `execution_controls` | object | Optional | Control name, from the description's `execution_controls`, mapped to a value within the declared bounds | O2, N1 |
| `optimize` | `target` | string | Required | Existing branch to optimize. Its tip is pinned at submission. | O3, O7 |
| `optimize` | `goal` | string | Required | The desired outcome. May be qualitative. | O3, S3 |
| `optimize` | `scope` | string | Required | Statement of what the search may explore. The effective surface is enforced separately. | O3 |
| `optimize` | `budget` | integer | Required | Finite number of try slots | O3, S1 |
| `optimize` | `target_conditions` | list | Optional | Condition entries, all required. Section 2. | S3, S4 |
| `optimize` | `direction` | object | Optional | `sense` (`maximize` or `minimize`) and `summary_id`, naming one declared summary. One summary and one sense, never a list. Never rubric content. | M2, C1 |
| `optimize` | `initial_instruction` | string | Optional | Applies until the first completed member | O3 |
| `optimize` | `rubric_additions` | list | Optional | Rubric edit entries with `op` `add` only. The branch rubric's existing rows are not editable for that run. | O3, M1 |
| `optimize` | `integration_source` | string | Optional | Source revision or branch. Its presence makes the request an integration. A branch is pinned to its tip revision at submission, and the reference example the proposer receives is that revision's diff and recorded evidence (O8). The caller adds anything else through `context`. | O6, O8 |
| `optimize` | `rubric_resolutions` | list | When resolving a conflict | One entry per conflicting ID, below | O6 |
| `run` | `at` | string | Optional | Revision to execute. Absent means the project's current artifact. | O4 |
| `run` | `count` | integer | Optional | Positive sample request | O4, C4 |
| `run` | `combine` | list | Optional | Batch IDs at that revision to include in the combined view | O4, C4 |
| `apply` | `optimization_id` | string | Required | A finished optimization | O9 |
| `apply` | `select` | string | Required | SHA of a completed member or the starting revision | O9, S2 |
| `continue` | `optimization_id` | string | Required | An unfinished optimization | O10 |
| `history` | `branch` | string | Optional | Branch whose cards are listed. Absent lists the unmerged optimization cards. | O5 |
| `history` | `limit` | integer | Optional | Positive. The most cards one result returns. Absent returns every card. | O5 |
| `history` | `before` | string | Optional | Commit of a card. The result holds only cards older than it. Absent starts at the newest card. | O5 |
| `show` | `ref` | string | Required | A branch, an optimization ID or a commit | O5 |
| `show` | `view` | string | Optional | `record` (default), `diff`, `rubric`, `artifact` or `batches` | O5, C4 |
| `show` | `path` | string | With `view` `artifact`, optional | A file path whose content is returned. With any other `view` it is `FIELD_COMBINATION`. | O5 |
| `show` | `combine` | list | With `view` `batches`, optional | The `combine` list of `run`: batch IDs at that revision to include in the combined view. With any other `view` it is `FIELD_COMBINATION`. | O5, C4 |
| `evidence` | `references` | list | Required | One or more entries of `evidence` (an evidence reference) and `identity` (the record that holds it), section 7 | G2 |
| `schema` | `selector` | string | Required | One selector from the schema table | C1 |
| `schema` | `operation` | string | With selector `request` | Operation whose request is described | C1 |
| `validate` | `operation` | string | Required | Any operation above | C1 |

`branch`, `target`, `at`, `count`, `combine`, `optimization_id`, `select`, `ref` and `selector` are spelled as the Commands table shows for each command. `continue` accepts no limit of its own, and the limits recorded at the optimization's start apply (O10, F3).

### Rubric edit entries

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `op` | Required | `add`, `replace` or `remove` | M1 |
| `target` | Required | `question` or `summary` | M1, M2 |
| `id` | Required | `question_id` or `summary_id` the entry addresses. For `add` it names the new one. | M1 |
| `definition` | For `add` and `replace` | A question or summary declaration, spelled in section 2 | M1, M2 |

The entries apply in order to the branch rubric. An entry that addresses an unknown ID, or removes a question a summary or direction still names, is a field error (C1). A summary's `remove` entry therefore comes before the `remove` entry of its question. An optimization's `rubric_additions` accept `add` only, and a change's `rubric_edits` accept all three operations.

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
| `grouping` | Required | `all` (every subject of the scope in the try). Other groupings are left to implementation, because no summary shape carries a group key. | M2 |
| `operation` | Required | `count`, `fraction`, `median` or `range` | M2 |
| `predicate` | With `fraction` | `comparator` and `threshold`, as in a mechanical condition | M2 |

### Rubric validation

A rubric that does not validate at the revision a command reads refuses with `INVALID_REQUEST` at stage `input` before any execution. Each field error names its `path` as `rubric`, followed by the JSON path of the member, such as `rubric.questions[0].answer_type`. A file that is not JSON has the path `rubric` and `FIELD_VALUE`.

| Rule | Field error |
|---|---|
| A required key is absent: `question_id`, `text`, `answer_type`, `source`, `subject_scope`, a summary's `summary_id`, `question_id`, `subject_scope`, `grouping` or `operation` | `FIELD_REQUIRED` |
| A key the declaration does not take | `FIELD_UNKNOWN` |
| A value of the wrong type | `FIELD_TYPE` |
| A value outside its closed set, including a `grouping` other than `all` | `FIELD_VALUE` |
| A `question_id` or `summary_id` that repeats | `FIELD_VALUE` on the repeating entry's ID |
| A `run` question without `measurement` | `FIELD_REQUIRED` |
| A `run` question whose `measurement` the plugin description does not declare | `ID_UNKNOWN` |
| A `vlm` question whose `subject_scope` is not `output` | `FIELD_VALUE` |
| A summary whose `question_id` names no question | `ID_UNKNOWN` |
| A summary of `median` or `range` over a question whose `answer_type` is not `integer` or `float` | `FIELD_VALUE` on `operation` |
| A summary of `fraction` without `predicate` | `FIELD_REQUIRED` |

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

The project default sample count has no operation that sets it. It is the value in the policy document at the branch tip, so it can differ between branches, and a caller reads it from `effective` in a `clo validate` result. The operator changes it by editing the policy document on a branch. A request overrides only the rows marked "Yes" (O7).

## 3 · Results and errors

### Common keys

Every document, success or error, carries the keys that apply to it (C2). A key that does not apply is absent.

| Key | Meaning | PRD |
|---|---|---|
| `operation` | The operation name used in section 1 | C2 |
| `run_id` | Identity of the operation, where one is assigned. A read assigns none. | C2 |
| `disposition` | One value of the disposition set in section 4. A `validate` or `status` result carries `succeeded`. | C2 |
| `branch` | The branch the operation worked on. For `optimize` it is `optimize/<id>`. | C2, G1 |
| `target` | The branch designated to receive a result | C2, G3 |
| `pinned_revision` | The tip SHA pinned at submission | O7 |
| `optimization_id`, `try_id` | Identities, where applicable | C2 |
| `commit` | The resulting commit. For `optimize` the end commit, for `apply` the merge commit. | C2 |
| `counts` | Object of integers: `samples_requested`, `samples_actual`, `attempts`, `completed` and `abandoned`. For a `run`, `samples_actual` is the number of samples the plugin realized and `completed` the number of those that produced output. A change reports `abandoned` as 0 because it writes no abandonment marker, and the `CHANGE_ABANDONED` error carries no `counts`. | C2, F2 |
| `warnings` | List of strings, each `<responsibility>: <message>`. A `run` reports a plugin failure fact that left output, an observation or analysis hook that failed, and an event file that could not be written. Output that survives an infrastructure failure still exits 0 with these warnings. A `batches` result reports a batch record that cannot be read (see "Batches" in section 7). | C2 |
| `stop_reason` | A value of the stop reason set in section 4 | S1 |
| `target_status` | A value of the target status set in section 4 | S3 |

### Result keys by operation

| Key | Operations | Shape | PRD |
|---|---|---|---|
| `project_name`, `platform` | `start` | Strings | O1 |
| `outputs` | `change`, `run` | List of output records as the plugin contract spells them. Each holds its evidence reference. | G2, O4 |
| `observations` | `change`, `run` | List of observations as the plugin contract spells them | M1 |
| `summaries` | `change`, `run` | List in declaration order of `summary_id`, `value`, `total`, `available` and `missing`. `total` is the number of subjects of the summarized question, `available` those with an answer and `missing` the rest. `value` is absent when no available answer exists, except for a `count`, which is 0. | M2 |
| `measurement_status` | `change` | A value of the measurement status set in section 4 | F2 |
| `lesson` | `change` | String, absent when none exists | F2 |
| `condition_results` | `optimize`, `continue` | List of `condition_id`, `status` (a target status) and `evidence`, a list of evidence references as the plugin contract spells them (empty for a mechanical condition). Each is the last assessed completed member's result. | S3 |
| `members` | `optimize`, `continue` | List in order of `try_id`, `ordinal`, `kind` (`optimization_try` or `abandoned_member`) and `commit` | G1 |
| `candidates` | `optimize`, `continue` | The starting revision and each completed member: `commit`, `role` (`start` or `member`), `try_id` when a member, and `evidence` (a list of evidence references) | S2, O3 |
| `integration_source` | `optimize` | The source as submitted | O6 |
| `execution_id`, `batch_id` | `run` | Strings | C4 |
| `failures` | `run` | The plugin's failure facts of that run, in the order the plugin reported them, spelled as the plugin contract and `EXECUTION_FAILED`'s `details.failures` spell them: `responsibility`, `kind`, `message`, and `diagnostic`, `subject`, `evidence` when present. Present on every successful `run` result, and an empty list when nothing failed. Each fact that left output also appears in `warnings` as `<responsibility>: <message>`, in the same order. A hook failure that is not a plugin failure fact (a failed `observe` or `analyze`, an event file that could not be written, an unreadable batch record) appears in `warnings` only, so `failures` is what the plugin reported and `warnings` is everything a caller may want to read. | O4, F1 |
| `at` | `run` | The revision executed | O4 |
| `sampling_limitation` | `run` | `single_realization`, present only when the plugin reported it. Spelled as a batch entry's key of section 7. | C4, N3 |
| `combined` | `run` and `show` with `view` `batches`, when `combine` is present | The combined view of C4, spelled in section 7. In `show` it is computed on read and never stored. | C4 |
| `selection` | `apply` | `selected_commit` and `selection_commit` (present only when one was written) | O9 |
| `checkout_updated` | `change`, `apply` | Boolean. True when the target was checked out in the project directory, clean, and Optimus updated that checkout to the result. | G3 |
| `cards` | `history` | List of card documents, section 5 | O5 |
| `next_before` | `history` | Commit of the oldest card returned, present only when older cards remain. A caller sends it as `before` for the next page. | O5 |
| `record`, `diff`, `rubric`, `artifact`, `batches` | `show` | The one the `view` names, section 5 | O5 |
| `warnings` | `show` with `view` `batches` | List of strings, empty when nothing is wrong. Section 7 spells the batch record warning. | O5, C4 |
| `results` | `evidence` | List with one result per reference, in request order, section 7 | G2 |
| `active`, `kind`, `at`, `events_file`, `unfinished` | `status` | Section 6 | O11 |
| `valid`, `errors`, `effective` | `validate` | Section 1 | C1 |
| `selector`, `schema` | `schema` | A selector and its JSON Schema | C1 |

### Error document

The error document is written to stderr as one JSON object. Its `disposition` is one value of the dispositions set in section 4.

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
| `run_id`, `pinned_revision` | A `run` error once both are assigned | The run id is assigned after the project and the revision resolve. `NOT_A_PROJECT` and `REVISION_NOT_FOUND` therefore carry neither, and every later error of `clo run` carries both. | C2, O4 |

| Code | `details` keys | PRD |
|---|---|---|
| `INVALID_REQUEST` | `errors`, spelled as a validate result | F2, C1 |
| `TARGET_MOVED` | `expected` and `actual`, each a commit SHA | G3 |
| `RUBRIC_CONFLICT` | `conflicts`, spelled in section 1 | O6 |
| `RUN_IN_PROGRESS` | `run_id`, `kind` and `events_file` of the active operation. A refused `clo run` also carries its own `run_id` at the top level. | G3, O11 |
| `TARGET_RESERVED` | `optimization_id` holding the reservation | G3 |
| `DIRTY_CHECKOUT` | `paths`, a list of the changed paths | G3 |
| `EXECUTION_FAILED` | `failures`, the plugin's failure facts as the plugin contract spells them | F1, O4 |
| `INVALID_FILE` | `paths`, a list of the refused input source paths | O2, O4 |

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
| Optimization state | `unfinished` (no end commit), `finished_unapplied` (an end commit and no merge) and `applied` | G1, G3 |
| Evidence outcome | `ok`, `missing`, `unreadable`, `unsupported`, `mismatched` | G2 |
| Continuation | `continuable`, `resubmit`, `none` | F3 |
| Event kinds | The kinds of the table in section 6 | C3 |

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
| `NOT_A_PROJECT` | `refusal` | 1 | `project_state` | No manifest on any branch tip of the directory, or none in the revision `clo run --at` names | G1, O4 |
| `DESTINATION_NOT_EMPTY` | `refusal` | 1 | `project_state` | `start` would overwrite existing work | O1 |
| `BRANCH_NOT_FOUND` | `refusal` | 1 | `project_state` | A named branch is missing | G3, C2 |
| `REVISION_NOT_FOUND` | `refusal` | 1 | `project_state` | A named revision, reference or integration source is missing, or the `before` commit of a `history` request | O4, O5, O6 |
| `OPTIMIZATION_NOT_FOUND` | `refusal` | 1 | `project_state` | No optimization has that ID | F3, O9 |
| `DIRTY_CHECKOUT` | `refusal` | 1 | `project_state` | The target of a `change` or an `apply` is checked out in the project directory with changes, or `clo run` would execute a checkout with changes | G3 |
| `BRANCH_IN_USE` | `refusal` | 1 | `project_state` | The target of a `change` or an `apply` is checked out in another worktree | G3 |
| `RUN_IN_PROGRESS` | `refusal` | 1 | `project_state` | Another operation that writes owns the project, including `clo run` | G3, C2 |
| `TARGET_RESERVED` | `refusal` | 1 | `project_state` | An unmerged optimization branch reserves the target | G3 |
| `TARGET_MOVED` | `refusal` | 1 | `project_state` | An external writer moved the target | G3, C2 |
| `PLUGIN_UNAVAILABLE` | `refusal` | 1 | `project_state` | The project names no plugin, the plugin cannot be loaded or does not implement the plugin interface, or its `describe` hook raised or returned no description | O4, C1 |
| `NOT_A_RECORD` | `refusal` | 1 | `input` | `clo show` names a commit Optimus did not write | G1 |
| `INVALID_FILE` | `refusal` | 1 | `input` | A supplied input path is refused, including a path of a `clo run` input that does not exist | O2, O4 |
| `INPUT_MISSING` | `refusal` | 1 | `input` | A required external input is missing on continue | F3 |
| `RUBRIC_CONFLICT` | `refusal` | 1 | `input` | Conflicting rubric edits need resolution | O6 |
| `REFERENCE_MISSING` | `refusal` | 1 | `input` | A required reference for a relative condition cannot be produced | S4 |
| `RELATIVE_CONDITION_UNDEFINED` | `refusal` | 1 | `input` | The requested comparison is undefined | S4 |
| `OPTIMIZATION_UNFINISHED` | `refusal` | 1 | `apply` | Apply was requested before an end commit | S2 |
| `OPTIMIZATION_FINISHED` | `refusal` | 1 | `project_state` | Continue was requested on a finished optimization | O10 |
| `ALREADY_APPLIED` | `refusal` | 1 | `apply` | The optimization is already applied | S2, O10 |
| `NOT_A_MEMBER` | `refusal` | 1 | `apply` | The selection is an abandoned try or an unrelated revision | S2 |
| `CHANGE_ABANDONED` | `abandonment` | 1 | `build`, `check` or `execution` | The change could not produce a valid candidate within bounds. It carries `lesson` when one exists. | F2 |
| `EXECUTION_FAILED` | `abandonment` | 1 | `execution` | A `clo run` execution failed for a candidate reason and left no usable output. No infrastructure failure is present. | F1, F2, O4 |
| `PROPOSAL_UNAVAILABLE` | `halt` | 2 | `proposal` | No valid proposal after bounded attempts | F2 |
| `INFRASTRUCTURE_UNAVAILABLE` | `halt` | 2 | Any of `execution`, `observation` or `evaluation` | Unavailable infrastructure, or a plugin hook of a `run` that returned a value of the wrong type. `details` names the hook and the returned type, never the content. | F2 |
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
| `FIELD_BOUNDS` | A value outside its declared bounds, including a number of paths a `file` or `directory` input does not take | C1, N1 |
| `FIELD_VALUE` | A value outside its allowed set | C1 |
| `FIELD_COMBINATION` | Keys that cannot be given together, including one input named twice and two files of a `directory` input with the same base name | C1 |
| `ID_UNKNOWN` | A question, summary, condition, batch or input name that does not exist | C1, M2 |
| `INPUT_UNDECLARED` | An input name the plugin description does not declare | O2 |
| `RUBRIC_CONFLICT` | Conflicting rubric edits | O6 |

## 5 · History and show

A caller reads records only through `clo history` and `clo show`. Both make no model call, need no working plugin and have no side effect, so they run while another operation owns the project (O5, G3). Optimus computes every summary on read and a caller never recomputes one (M2).

### Cards

`clo history <branch>` returns `cards`, oldest first, one per top-level record on the first-parent line of the branch. With `limit` it returns the newest `limit` cards, still oldest first, and `next_before` names the commit to send as `before` for the page of older cards. With `before` the page ends at the card before that commit. Without a branch it returns the optimization cards that are not merged, one per `optimize/<id>` branch (O5, G3). Each card has these keys.

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `kind` | Always | A record kind of section 4. A card has kind `project_setup`, `change`, `optimization_start`, `optimization_end` or `adoption`. The other kinds appear only inside an optimization record. | G1 |
| `commit` | Always | The commit of the record the card shows. For an applied optimization it is the merge commit. | G1 |
| `time` | Always | Commit time, RFC 3339 in UTC | G1 |
| `branch` | Always | The branch the card was read from | G1 |
| `project_name`, `platform` | `project_setup` | As in the `start` result | O1 |
| `try_id` | `change` | Identity of the try | G1 |
| `request` | `change` | The first line of the change's `instruction`. A caller reads the rest with `clo show`. | O5, G1 |
| `optimization_id` | Optimization cards | Identity of the optimization | G1 |
| `state` | Optimization cards | A value of the optimization state set in section 4 | G1, G3 |
| `last_durable` | `state` `unfinished` | A commit SHA string: the tip of the optimization branch, the last durable record. An error document spells `last_durable` as an object. | F3, O5 |
| `goal` | Optimization cards, always | The optimization's `goal` as submitted. Every optimization card carries it, whatever its `state`. | O5, G1 |
| `target` | Optimization cards | The branch the optimization applies to | G3 |
| `reserves_target` | Optimization cards | Boolean. True while the optimization is unmerged. | G3 |
| `stop_reason`, `target_status` | `optimization_end` and `adoption` | Values of the sets in section 4 | S1, S3 |
| `selected_commit` | `adoption` | The caller-selected SHA | G1 |
| `integration_source` | `adoption`, when one was recorded | The source as submitted | O6, G1 |
| `counts` | `change` and optimization cards | For a change, the counts of section 3. For an optimization, `completed`, `abandoned` and `budget`. | G1, S1 |
| `summaries` | `change` | List of `summary_id`, `value`, `total`, `available` and `missing`, as in section 3 | M2 |
| `measurement_status` | `change` | A value of the measurement status set in section 4 | F2 |

| Rule | Spelling | PRD |
|---|---|---|
| Optimization card | One card per optimization: `adoption` once merged, otherwise `optimization_end` when finished and `optimization_start` when not. The members are never listed as cards, so no try is counted twice. | O5, G1 |
| Card on an optimization branch | `clo history optimize/<id>` returns that one card | G1 |
| Commit not written by Optimus | Not a card. `history` omits it. `clo show` refuses it with `NOT_A_RECORD`. | G1 |
| Optimization card summaries | None. A card carries no aggregate, rank or preference. | M2 |

### Show

`clo show <ref>` returns one document. `view` selects its content. The default is `record`.

| `view` | Result key | Content | PRD |
|---|---|---|---|
| `record` | `record` | A record document (below) for a commit or branch tip. An optimization record (below) for an optimization ID. | O5, G1 |
| `diff` | `diff` | `against` (first parent SHA), `paths` and `patch` (unified diff text). Empty `paths` and `patch` when the tree is unchanged. | O5, G1 |
| `rubric` | `rubric` | The rubric document of section 2 at the commit, additions included | M1, G1 |
| `artifact` | `artifact` | `files`, a list of `path`, `role` (`artifact` for a file inside the plugin's declared `surface`, `input` for a declared supplied input) and `digest`. With the request key `path`, each entry also holds `content` when the file is UTF-8 text. | G1 |
| `batches` | `batches` | Section 7. With the request key `combine`, the result also holds `combined`, computed read-only from the recorded answers and the named batches and never stored. | C4 |

A `ref` names a branch, an optimization ID or a commit. A branch resolves to its tip commit. `optimize/<id>` and `<id>` show the same optimization record (G1).

### Record document

Every record document carries `kind`, `commit`, `parents` (list of SHA), `time` and `branch` when read through one. The keys below are per kind. Output records, observations, evidence references, provenance and failure facts are spelled by the [plugin contract](plugin-contract.md) and are not respelled here.

| Kind | Keys | PRD |
|---|---|---|
| `project_setup` | `project_name`, `platform` | G1 |
| `change`, `optimization_try` | `try_id`, `optimization_id` and `ordinal` (a try only), `request` (the frozen request as submitted, with the keys of section 1 except `inputs`, which is omitted so no caller source path is stored), `pinned_revision`, `supplied_inputs` (list of `name`, `path` and `digest`; `path` is the in-tree destination, never the caller's source path), `hypothesis` when supplied, `intervention` (string), `criteria` (list of strings), `execution_id`, `counts`, `effective_controls` (as `effective` in section 1), `provenance` (object with `plugin` and `revision`), `outputs`, `observations`, `measurement_failures` (the unavailable observations), `summaries`, `measurement_status`, `lesson` or `lesson_absent_reason`, `reference_commit`, `condition_results` and `evidence_status` | G1, M2 |
| `optimization_start` | `optimization_id`, `target`, `starting_revision`, `goal`, `target_conditions`, `direction`, `scope`, `budget`, `effective_controls`, `initial_instruction`, `context`, `inputs` (the identities, spelled as `supplied_inputs`), `reference_commit`, `rubric_additions` (pending) and, for a relative condition, `reference_execution` holding `observations`, `settings` and `evidence` | G1, S4 |
| `abandoned_member` | `optimization_id`, `try_id`, `ordinal`, `request`, `hypothesis`, `criteria` (list of strings), `rubric_additions`, `failed_stage` (a stage of section 4), `reason`, `diagnostic`, `counts` and `lesson` | G1 |
| `optimization_end` | `optimization_id`, `stop_reason`, `strategic_explanation`, `counts` (`completed`, `abandoned` and `budget`, as on the card), `target_status`, `condition_results`, `assessed` (`try_id` and `commit` of the last assessed member) and `explanation` of insufficient evidence | G1, S3 |
| `selection` | `optimization_id`, `selected_commit` | G1 |
| `adoption` | `optimization_id`, `target`, `end_commit`, `selected_commit`, `integration_source` | G1 |

`supplied_inputs` holds the destinations and identities of the supplied files and is the only record of them (G2). The `request` of an `abandoned_member` omits `inputs` the same way. A key with no recorded content is absent. On a try or change record, an absent `lesson` has `lesson_absent_reason` (F2, G1). An `abandoned_member` record and the `CHANGE_ABANDONED` error carry a `lesson` only when one exists, and have no reason key.

| `evidence_status` entry | Meaning | PRD |
|---|---|---|
| `output_id`, `sample_id` | The output whose evidence was checked | G2 |
| `outcome` | A value of the evidence outcome set in section 4. A clone with no local outputs reports `missing` and the recorded observations stay readable. | G2 |

### Optimization record

`clo show <optimization_id>` finds the optimization from its branch or, when the branch is gone, from the second parent of its adoption. It returns this document as `record`.

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `optimization_id`, `state`, `target`, `reserves_target` | Always | As in a card | G1, G3 |
| `found_via` | Always | `branch` or `second_parent` | G1 |
| `start` | Always | The `optimization_start` record | G1 |
| `members` | Always | Records in `ordinal` order, each an `optimization_try` or `abandoned_member` record | G1, O5 |
| `end` | When finished | The `optimization_end` record | G1 |
| `selection` | When one was written | The `selection` record | G1 |
| `adoption` | When applied | The `adoption` record | G1 |
| `candidates` | When `state` is `finished_unapplied` | The starting revision and each completed member, spelled as in section 3. These are the revisions `clo apply` accepts. | S2 |

An optimization whose members were all abandoned lists only the starting revision in `candidates` (S2).

`clo history` takes only `branch`, `limit` and `before`. A caller reads an optimization or a commit with `clo show` (O5).

| Command | Refusals | PRD |
|---|---|---|
| `clo history` | `NOT_A_PROJECT`, `BRANCH_NOT_FOUND`, and `REVISION_NOT_FOUND` when `before` names no commit on the branch | O5, G1 |
| `clo show` | `NOT_A_PROJECT`, `BRANCH_NOT_FOUND`, `REVISION_NOT_FOUND`, `OPTIMIZATION_NOT_FOUND`, `NOT_A_RECORD` | O5, G1 |

## 6 · Progress, status and continue

### Event file

| Part | Spelling | PRD |
|---|---|---|
| Default path | `clo/output/<run_id>/events.jsonl`. Project setup already excludes `clo/output/` from Git. | C3, G2 |
| Named path | `--events <path>` on any operation that writes. The file is created if absent and is appended to, never rewritten. A path naming a directory, or one `clo` cannot append to, is refused before the operation starts with `INVALID_REQUEST` and `FIELD_VALUE` on `events`. So is an existing file that lies under `clo/output/*/evidence/`, is `clo/output/<run_id>/batch.json`, or is tracked by Git at the project's `HEAD`, compared after symbolic links resolve and by file identity, so a different letter case on a case-insensitive filesystem does not bypass it. An earlier run's `events.jsonl` is still appended to. | C3 |
| Path in a result | Relative to the project directory with forward slashes when inside it, else as the caller named it | C3 |
| Line | One JSON object per line. Nothing else is written to the file. | C3 |
| Stdout and stderr | Never carry an event. The success document and the error document stay alone on their streams. | C2, C3 |
| Resume | `sequence` lets a caller that restarts re-read the file from any offset | C3 |

### Event line

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `kind` | Always | A kind from the table below | C3 |
| `run_id` | Always | Identity of the operation, as in section 3 | C3 |
| `sequence` | Always | Integer. Starts at 1 and rises by 1 on every line of a run. | C3 |
| `time` | Always | RFC 3339 in UTC | C3 |
| `operation` | Always | An operation name of section 1 | C2 |
| `optimization_id`, `try_id`, `execution_id`, `attempt_id`, `sample_id`, `output_id` | When applicable | Identities. Each is the value the final record carries, so a provisional event matches its record. | C3, G2 |
| `payload` | Always | Object with the keys the kind lists below | C3 |

### Event kinds

| Kind | C3 family | Payload keys | PRD |
|---|---|---|---|
| `operation_started` | Operation started | `branch` when known, `target`, `at`, `pinned_revision`, `budget` for an optimization, `events_file` | C3 |
| `try_started` | Try started | `ordinal`, `remaining_slots`. An optimization only: a change has no slots, so its sequence has no `try_started`. | C3, S1 |
| `proposal_ready` | Proposal ready | `request`, `hypothesis` when available. An optimization only: a change has no proposer. | C3, R1 |
| `build_progress` | Build | The build payload below | C3 |
| `check_objection` | Check objection | The build payload below | C3 |
| `repair_started` | Repair | The build payload below | C3, F1 |
| `execution_started` | Execution started | `samples_requested` | C3 |
| `sample_available` | Sample available | `samples_requested`, `samples_actual` | C3 |
| `output_available` | Output available | `output` (an output record) and `provisional` (true) | C3 |
| `observation_available` | Observation available | `observation`, an observation spelled by the plugin contract | C3 |
| `evaluation_completed` | Evaluation completed | `lesson`, or `gap` with the reason none exists | C3 |
| `try_committed` | Try committed | `commit`, the durable SHA after publication | C3 |
| `try_abandoned` | Try abandoned | `failed_stage`, `reason` and `commit` when a marker was written. A change writes none. | C3, F2 |
| `search_ended` | Search ended | `commit`, `stop_reason`, `target_status`, `condition_results` | C3, S1 |
| `selection_applied` | Selection applied | `selected_commit`, `merge_commit` | C3, O9 |
| `operation_halted` | Halt | `code`, `stage`, `message`, `guidance`, `last_durable`, `continuation`, and `failures` when the error carries `details.failures`. `message` and `guidance` are those of the error document. | C3, F2 |
| `operation_interrupted` | Interrupt | `message`, `guidance`, `last_durable`, `continuation`. `message` and `guidance` are those of the error document. | C3, F3 |
| `operation_finished` | Search ended, selection applied and every other success or abandonment | `disposition`, and `commit` when one resulted. For disposition `abandoned`, also `code` and `message` of the error document, and `failures` when the error carries `details.failures`. | C3, C2 |

| Build payload key | Presence | Meaning | PRD |
|---|---|---|---|
| `phase` | Always | `build`, `check` or `repair` | C3 |
| `paths` | When known | The affected paths | C3 |
| `diff` | When available | `against` (SHA) and `patch` (unified diff text) of the in-flight candidate. It is a transient payload: it appears only in the event file and is never in a record. | C3, G2 |
| `objections` or `failure_category` | By kind | The Check objections, or the failure category that caused a repair | C3, F1 |
| `round`, `remaining` | Always | The round number and the remaining allowance of that phase | C3, N1 |

| Rule | Spelling | PRD |
|---|---|---|
| Terminal line | The last line of a stream is one of `operation_finished`, `operation_halted` or `operation_interrupted`. It is written after cleanup, when the operation stops being active. | C3, O11 |
| Provisional to durable | `try_committed` repeats the `try_id` and `execution_id` of the provisional events. A caller matches them by those IDs and by `output_id`. | C3, G2 |
| Continuation | `continuation` is `continuable` (`clo continue` resumes it), `resubmit` (a change that can be sent again) or `none` | F3, O10 |
| Provisional evidence | An `output_available` reference resolves through `clo evidence` with the event's `run_id` (section 7) | C3, G2 |
| Events of a `run` | `operation_started` once the run holds the project and has begun work; `execution_started` before `execute`; one `sample_available` per realized sample, in order, with `samples_actual` counting the samples so far, each followed by one `output_available` for each of that sample's outputs; one `observation_available` per stored observation; then `operation_finished` with `disposition` `succeeded` or `abandoned` (an `EXECUTION_FAILED` ending), or `operation_halted`. A refusal before the run begins work writes no event and no file. | C3, O4 |
| Revision of a `run` | In `operation_started`, `at` and `pinned_revision` are the full SHA executed. `branch` is present only when `--at` is absent (the checkout's branch, omitted when HEAD is detached) or names a branch (that branch). It is omitted, never guessed, for a commit, a tag or any other spelling. | C3, O4 |
| Halt of a `run` | `operation_halted` carries `continuation` `none` and no `last_durable`, because a run records nothing durable before it ends. It carries `failures` when the error does, as the infrastructure halt does. | C3, F3 |
| Finish of a `run` | `operation_finished` carries `disposition` and no `commit`. A succeeded run's line is `{"disposition": "succeeded"}` alone. An abandoned run's line adds `code`, `message` and, when the error carries them, `failures`. | C3 |

### Status

`clo status` returns these keys with `operation` and `disposition` `succeeded`. It is read-only and probes no lock (O11).

| Key | Presence | Meaning | PRD |
|---|---|---|---|
| `active` | Always | Boolean. True while an operation that writes owns the project, whoever started it, and until its cleanup finishes. | O11, C3 |
| `kind` | When active | An operation name: `change`, `optimize`, `run`, `apply` or `continue` | O11 |
| `run_id`, `events_file` | When active | As in section 3 and the event file table | O11 |
| `at`, `pinned_revision` | When active and the operation records them: a `run` | The full SHA executed, as in section 3 | O11, O4 |
| `branch` | When active and known | The branch the operation works on. For a `run` it follows the rule of the "Revision of a `run`" row above, so it is absent for a run at a commit. | O11 |
| `unfinished` | Always | List of the optimization cards (above) whose `state` is `unfinished`. Empty when none. | O11, F3 |

A dead run reads as `active` false with an `unfinished` entry. Status records no cause for the end of a process, and the caller reconciles with `clo history` (O11, F3).

### Continue

| Part | Spelling | PRD |
|---|---|---|
| Command | `clo continue <optimization_id> --request <path>`. The request keys are those of section 1. | O10 |
| Result | The O3 result keys of section 1 | O10 |
| Refusals | `OPTIMIZATION_NOT_FOUND`, `OPTIMIZATION_FINISHED`, `ALREADY_APPLIED`, `TARGET_MOVED`, `INPUT_MISSING` and `RUN_IN_PROGRESS`, each with `last_durable` where one exists | O10, F3 |
| Progress | A new `run_id` and a new event file. The optimization keeps its `optimization_id`. | F3, C3 |

## 7 · Evidence, batches, branches and apply

### Evidence resolution

`clo evidence --request <path>` takes a list of evidence references, each with the identity of the record that holds it, and returns one result per reference. It makes no model call. It runs while another operation owns the project (G3).

| Request key | Presence | Meaning | PRD |
|---|---|---|---|
| `references` | Required | A non-empty list of entries with the two keys below | G2 |
| `references[].evidence` | Required | An evidence reference, spelled by the plugin contract: `path`, `media_type` and `digest` | G2 |
| `references[].identity` | Required | The record that holds the reference. `commit` for a recorded one, or `run_id` for a provisional one named by an event. With `try_id`, `execution_id`, `attempt_id`, `sample_id` and `output_id` as applicable, and `batch_id` for a batch. | G2, C3 |

| Result key | Meaning | PRD |
|---|---|---|
| `results` | List with one entry per reference, in request order. Each entry has the keys below. One reference's outcome never changes another's. | G2 |
| `outcome` | A value of the evidence outcome set in section 4. Exactly one. | G2 |
| `path` | Local path of the file, relative to the project directory when inside it. Absent when `outcome` is `missing`. | G2 |
| `media_type`, `digest` | The recorded values | G2 |
| `provisional` | True when the reference was resolved through `run_id` and has no durable record yet | C3 |

A reference whose path is absolute or escapes the evidence location refuses the whole request with `FIELD_VALUE` on `references[<index>].evidence.path` (G2). An identity that names no record refuses it with `REVISION_NOT_FOUND`. A reference that is missing, unreadable, unsupported or mismatched is a result with that `outcome`, not an error.

### Batches

`clo run` is a writer under G3. It counts toward `RUN_IN_PROGRESS` and appears in `clo status` with `kind` `run` (G3, O11). Its result keys are in section 1.

| Part | Spelling | PRD |
|---|---|---|
| Listing | `clo show <commit> --view batches` returns `batches`, a list of the batches at that revision, usable after a restart | C4 |
| Batch entry | `batch_id`, `execution_id`, `at`, `time`, `counts` (`samples_requested`, `samples_actual` and `completed`, the samples that produced output, as in the run result), `failures` (the run's `failures`, spelled as in section 3), `sampling_limitation` when one was reported, `outputs`, `observations`, `summaries` (computed over that batch only) and `evidence_status`. `batch.json` stores `completed` and `failures`, so a restart loses neither. An observation reused from earlier evidence carries the plugin contract's `reused_from`. | C4, N3 |
| Original evidence | A batch is listed apart from the try's recorded outputs and aggregate, which it never changes | C4 |
| Combined view | `combined` in a `run` result, or in a `show` result with `view` `batches`, when `combine` is present. `show` computes it read-only and stores nothing, so a caller can read it again after a restart. | C4 |

| Batch rule | Spelling | PRD |
|---|---|---|
| Order | The listing is oldest first by `time`, which is RFC 3339 in UTC with fractional seconds | C4 |
| Where batches live | Batches live under `clo/output/` on this machine only. Another clone lists none. | C4, G2 |
| Unreadable record | A `batch.json` that cannot be read or parsed is reported as the warning `infrastructure: could not read clo/output/<run directory name>/batch.json`, never as an error. Every operation that lists batches reports it: `clo run` (for continuation, reuse and `combine`) and `clo show --view batches`. A `batches` result carries `warnings`, a list of strings that is empty when nothing is wrong. In a `run` these strings come first in `warnings`. Such a record never contributes samples, answers or combined sources. | C4, C2 |
| Continuing samples | A `run` at a revision asks the plugin for the samples that follow the highest sample `index` recorded at that revision, from the try and from every batch, and from 1 when there are none. The plugin contract's `earlier_answers` likewise covers the try's answers and every batch's. A try's own samples and answers count the same way once the `change` operation records them. The code reads them through `next_sample_index` and `earlier_answers_of` and supplies none yet, so the `recorded` source below appears only when a try recorded answers. | C4 |
| Evidence status | `evidence_status` is one evidence outcome, read on every listing: `ok` when every output's evidence reference resolves `ok`, and for a batch with no output. Otherwise it is the outcome of the first output in the batch's `outputs` that is not `ok`. | G2, C4 |
| Batch of a run | A `run` records its batch when it succeeds, including a run whose failures left output. A run that ends in an error records none. | C4 |
| Batch IDs given to `combine` | Each must name a batch at the revision the command reads. An ID that names none is `ID_UNKNOWN` at `combine[<index>]`, an ID given twice is `FIELD_COMBINATION` at `combine[<index>]` of the second, and a value that is not a list of strings is `FIELD_TYPE` at `combine`. All are `INVALID_REQUEST` and nothing executes. | C4, C1 |
| Context rule | A batch's context for a question is the set of measurement contexts on the outputs its observations of that question carry, none counting as a context of its own. Two sources agree when those sets are equal for every question both answered at output scope. When the try recorded answers at the revision, they are the reference and every named batch is judged against them. A batch whose context for a question both answered differs is `excluded` with reason `context`, and the `recorded` source is never excluded. Only when the try recorded no answers is the reference the newest source: the last named batch whose evidence is `ok`, which for a `run` is its own batch. A batch left out for its evidence is not also judged for its context. A question whose text, type or bounds changes is a different question, and Optimus compares that itself, so a plugin's `measurement_context` need not encode the question text. | C4, N3 |
| `show` request keys | `ref`, `view` and `combine` are request keys beside the argument and the flags. A value given both ways is `FIELD_VALUE` on that key, and a missing `ref` is `FIELD_REQUIRED`. `combine` with a `view` other than `batches` and `path` with a `view` other than `artifact` are `FIELD_COMBINATION`. For `view` `batches`, `path` is `FIELD_COMBINATION` and any other key `FIELD_UNKNOWN`. All are `INVALID_REQUEST`. | O5, C1 |
| `show` views | `show` answers `view` `batches` for the revision `ref` names, and an unknown `ref` is `REVISION_NOT_FOUND`. A revision that holds no batch returns an empty `batches`. | O5, C4 |

| `combined` key | Meaning | PRD |
|---|---|---|
| `at` | The revision | C4 |
| `sources` | `recorded` for the try's own answers when the revision holds any, first, then each named `batch_id` that contributed, in the order named. A `run` result lists its own `batch_id` last, because the combined view of a run includes the batch the run just recorded. | C4 |
| `summaries` | List per declared summary: `summary_id`, `value`, `total`, `available`, `missing` over all sources, and `by_source`, a list of `source`, `total`, `available` and `missing` | C4, M2 |
| `excluded` | Always present. List of a named batch left out: `batch_id`, `reason` (`evidence` or `context`) and `outcome` (an evidence outcome other than `ok`) when the reason is `evidence`; a `context` entry holds no `outcome`. A left-out batch is never counted as zero. | C4, N3 |

### Branches, change and apply

| Topic | Spelling | PRD |
|---|---|---|
| Optimization branch | `optimize/<id>`, where `<id>` is the `optimization_id`. The name is part of the contract. | G1, G3 |
| Reservation | A card shows `reserves_target` true until the optimization is merged. A request that would write the target is refused with `TARGET_RESERVED`. | G3 |
| Discard | The caller deletes the inactive, unmerged `optimize/<id>` branch. There is no discard command and no record. | G3 |
| Leftover worktree | Left to implementation. The PRD names branch deletion as the only discard act and says nothing of a worktree, and `docs/architecture.md` describes current cleanup, not a requirement. A caller cannot rely on Optimus or on itself to remove one. | G3 |
| Interrupt | SIGINT to the operation's process group ends it with the `interruption` category | F3, C2 |

A `change` commits on its `branch` and an `apply` merges onto its `target`. Each writes a branch that can be checked out, so the rows below govern both. An optimization commits on `optimize/<id>`, which is never checked out in the project directory, so `optimize` and `continue` are unaffected (G3).

| Change or apply onto | Result | PRD |
|---|---|---|
| A branch not checked out anywhere | `checkout_updated` false | G3 |
| A branch checked out in the project directory, clean | The checkout is updated and `checkout_updated` is true | G3 |
| A branch checked out in the project directory, with changes | Refused with `DIRTY_CHECKOUT` and `details.paths`. Nothing changes. | G3 |
| A branch checked out in another worktree | Refused with `BRANCH_IN_USE` | G3 |
| A branch that moved | Refused with `TARGET_MOVED` and `details.expected` and `details.actual` | G3 |
| An optimization that is unfinished, applied, or a selection that is not a member | `OPTIMIZATION_UNFINISHED`, `ALREADY_APPLIED` or `NOT_A_MEMBER` | S2 |
| An apply that fails after the end commit | `PERSISTENCE_FAILED` with `last_durable` naming the end commit. The same request may be sent again. | F3, F2 |

## 8 · Fixtures

Each file below is a plain JSON document in `docs/fixtures/caller/`, except `events.jsonl`, which holds one JSON object per line. It shows one shape from this contract and carries only keys spelled above. The files agree on identities and reuse the spellings of the [plugin fixtures](plugin-contract.md#fixtures): run `run-0012` is the change `try-3` with execution `exec-7`, whose outputs, observations and evidence references are those of `docs/fixtures/plugin/`. Optimization `opt-4` and its records share one chain of commits. The run fixtures use `run-0014` to `run-0021`, and each run, execution, batch, sample and output ID names one thing across them.

| File | Shape shown | PRD |
|---|---|---|
| `request-change.json` | A `change` request with `instruction`, `context`, `inputs`, a `rubric_edits` entry, `sample_count` and `execution_controls` | O2, C1 |
| `request-optimize.json` | An `optimize` request with a relative mechanical condition, an interpretive condition, `direction` and `rubric_additions` | O3, S4 |
| `validate-result.json` | A validate-only result with the effective controls | C1, N1 |
| `rubric.json` | The rubric document: questions made from row kinds, a question with no kind, and two summary declarations | M1, M2 |
| `result-change.json` | A `change` success document with `checkout_updated` | C2, G3 |
| `error-change-abandoned.json` | The `CHANGE_ABANDONED` error with its `lesson` | F2, C2 |
| `error-target-moved.json` | The `TARGET_MOVED` error with `details` | G3, C2 |
| `record-project-setup.json` | A `project_setup` record | G1 |
| `record-change.json` | A `change` record | G1 |
| `record-optimization-start.json` | An `optimization_start` record with a relative condition's `reference_execution` | G1 |
| `record-optimization-try.json` | An `optimization_try` record with `condition_results` | G1 |
| `record-abandoned-member.json` | An `abandoned_member` record | G1 |
| `record-optimization-end.json` | An `optimization_end` record | G1 |
| `record-selection.json` | A `selection` record | G1 |
| `record-adoption.json` | An `adoption` record | G1 |
| `history-cards.json` | A `clo history` card list: setup, change with `request`, and adoption with `goal` | O5, G1 |
| `events.jsonl` | The event sequence of a change, with `sequence`, an in-flight `diff` on a build and a repair event, and a terminal line | C3 |
| `result-run.json` | A `run` success document for one sample under an empty rubric, with an empty `failures` and `warnings` | O4, C4 |
| `result-run-samples.json` | A `run` success document for three requested samples of which the plugin realized one, with `sampling_limitation` | O4, C4, N3 |
| `result-run-failures.json` | A `run` success document with two failure facts, one carrying `diagnostic`, `subject` and `evidence`, of which the output of two of three samples survived: `failures` and the matching `warnings` | O4, F1 |
| `error-execution-failed.json` | The `EXECUTION_FAILED` error with its `details.failures`, the run `run-0019` that `events-run-abandoned.jsonl` ends | F1, O4 |
| `result-run-rubric.json` | A `run` success document for the rubric of `rubric.json` over two samples, with answers that are false, zero, empty and unavailable, and the two declared summaries with their coverage | O4, M1, M2 |
| `result-run-combined.json` | A `run` success document that continues the sample sequence and holds `combined` over two named batches, one of them left out for its evidence | O4, C4 |
| `result-show-batches.json` | A `clo show --view batches` result with two batches that carry `counts.completed` and `failures`, one whose evidence is missing, `warnings` and `combined` | O5, C4 |
| `events-run.jsonl` | The event sequence of a `run` of one sample: start with `branch`, `at` and `pinned_revision`, execution, sample, output, observation and a terminal `operation_finished` | C3, O4 |
| `events-run-at-commit.jsonl` | The event sequence of a `run` at a commit: `operation_started` carries `at` and `pinned_revision` and no `branch` | C3, O4 |
| `events-run-abandoned.jsonl` | The sequence of an abandoned `run`, whose terminal `operation_finished` carries `disposition`, `code`, `message` and `failures` | C3, O4 |
| `status-active.json` | A `clo status` result for an active optimization | O11 |
| `status-active-run-at-commit.json` | A `clo status` result for an active `run` at a commit: `at` and `pinned_revision`, no `branch` | O11, O4 |
| `status-dead-run.json` | A `clo status` result for a dead run: inactive, with an unfinished optimization | O11, F3 |
| `request-evidence.json` | An evidence request naming two provisional references by `run_id` | G2, C3 |
| `result-evidence.json` | The evidence resolution result, one entry per reference | G2 |
