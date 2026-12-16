# Spike A findings: bounding the structured-output loop

Working material for feature `runtime-evidence`; it approves nothing. Issue: Rakurai/optimus #10, delivered in PR #11. The retired feature specification (`plans/runtime-evidence/spec.md` at `ea2d93c`) governed scope and the findings rule: this note states what was observed, which options the evidence rules out, and which it leaves open. It recommends nothing, and `d-halt-abandon` stays open. The harness and traces named below were retired with the planning directory and are recoverable from `plans/runtime-evidence/spike-results/` at merge commit `be22d4c`.

## Delivery report

- **Delivered.** Spike A, "bound the structured-output loop", was investigated by one agent on branch `feature/runtime-evidence/spike-10` and merged into `feature/runtime-evidence/main` through PR #11. A second agent reviewed it read-only against the issue, the committed traces, the findings rule and the source. It found no blocking defect, and two wording defects were corrected: a sufficiency verdict on the Role-turn question, and an overstated use of `target_surfaces`. The reviewer did not rerun the harness.
- **Not delivered.** Spike B, "measure the working gateway", was not published or run. It needs the release rule for what a hosted conversation may be told (`d-endpoint`) and the lead's authorization for each live run, naming the endpoint and the observation. The roadmap keeps it as a tentative route entry.
- **Evidence summary.** In the omitted-tool case the CLI had no bound of its own within 5,731 requests and 126 s. `max_turns=2` and a budget at stub-reported usage each ended it, while `max_turns=5` and `MAX_STRUCTURED_OUTPUT_RETRIES=2` did not. In the malformed case the CLI ended the turn after 5 failed `StructuredOutput` calls with `is_error: true`, the only limit ending with that value. Interrupted turns and failed API calls are separate rows below.
- **Process notes.** The repository has no `spike` label, so issue #10 was published unlabelled. The investigator added a fourth case and an environment-variable control beyond the issue, both disclosed in the method.

## Method

- One command from `plans/runtime-evidence/spike-results/` at `be22d4c` runs everything offline: `uv run python run_spike.py` (about 6 minutes, dominated by the three omitted-tool runs that run to the 120 s wall limit). `--only CASE[,CASE]` and `--controls NAME[,NAME]` limit it; `--ceiling N` and `--wall S` change the stub ceiling (default 3000 main requests) and the per-run wall limit (default 120 s).
- The harness starts the real bundled CLI through `claude-agent-sdk` against a scripted stub gateway on `127.0.0.1`. The CLI's proxy variables point at a refusing proxy that records anything else it tries to reach. The harness reuses the earlier stub gateway, worktree fixture and process checks, and adds the request ceiling, per-run usage reporting and a case script (`harness/policy.py`).
- The ceiling is on the stub: every main request (a request that carries tools) beyond the ceiling gets an HTTP 400 `invalid_request_error` and is counted as refused. A turn that ends before the ceiling was ended by the CLI or by an SDK control, not by the stub.
- Cases, each a worktree holding one editable file (`steps: 20`) and the same schema `{score: number, lesson: string}` passed as `output_format`:
  - `valid`: Read, Edit (`steps: 28`), one `StructuredOutput` call with a conforming input, then the text `done`.
  - `omit`: Read, Edit, then the text `done` on every request. The model never calls `StructuredOutput`.
  - `malformed`: Read, Edit (permitted, applied), then `StructuredOutput` with `{"score": "high"}` on every request.
  - `malformed-then-valid` (added): the same, but the second `StructuredOutput` call conforms.
- Controls, each tried on every case: none; `max_turns=2`; `max_turns=5`; `max_budget_usd=0.01` with the stub reporting 10 input and 10 output tokens per request; the same budget with the stub reporting 1,000,000 input and 1,000 output tokens per request; the environment variable `MAX_STRUCTURED_OUTPUT_RETRIES=2` (read from the bundled binary's strings, not an SDK option); and `client.interrupt()` issued 3 s after the query. The SDK's `fallback_model` and `extra_args` were not tried because they bear on model selection and arbitrary flags, not on a bound.
- Each run writes `traces/<case>/<control>.json`. `traces/summary.md` is the generated one-row-per-run table and `traces/environment.json` records versions.
- Per run the trace holds the request count and the order of tool calls the stub served, the `ResultMessage` fields, every distinct `AssistantMessage.error` value with its count, the first and last tool results, the final worktree state (the file's `steps`, `git status`, diff), whether the CLI child had exited 1.5 s after `disconnect()`, and the hosts the CLI tried besides the stub.
- The process environment is reduced to an allow-list because the CLI refuses to start under the variables of an enclosing Claude Code session. The harness stops only processes that descend from its own pid. It had to stop none: in all 28 runs the CLI child had exited 1.5 s after `disconnect()` returned.

## Versions and machine

- `claude-agent-sdk` 0.1.48 with bundled CLI 2.1.71.
- Python 3.15.2 (selected by `uv` under `requires-python >=3.12`), Darwin 25.6.0 arm64, one machine.
- The only other host the CLI contacted in any run was `raw.githubusercontent.com:443`, refused at the proxy. Nothing depends on it.

## Does the CLI have a bound of its own?

The answer differs by case.

- **Model never calls the structured-output tool (`omit`, no control).** No bound appeared. The stub served 3,000 main requests in 34.2 s, about 88 per second, then began refusing with HTTP 400. The CLI kept sending requests through the refusals: 2,731 more refused requests by the 120 s wall limit (5,731 in total over 126.4 s), with no `ResultMessage`. Each request after the first two carried the CLI's stop-hook reminder, `You MUST call the StructuredOutput tool to complete this request. Call this tool now.` (repeated within one user message on the last request). The refused requests surfaced as assistant messages with `error: unknown` (2,728 of them in this run) and the text `API Error: 400 ... stub request ceiling 3000 reached`.
- **Model calls the tool with output that fails the schema (`malformed`, no control).** The CLI ended the turn itself after 5 failed `StructuredOutput` calls: 7 main requests in under 0.05 s, `subtype: error_max_structured_output_retries`, `is_error: true`. The binary reads `MAX_STRUCTURED_OUTPUT_RETRIES` with a default of 5. Setting it to 2 ended the same case after 2 calls (4 requests).
- Together: the CLI's own bound counts calls to the structured-output tool. A model that never calls it is not counted, and the loop that re-prompts it had no bound within 5,731 requests and 126 s.
- The earlier run recorded 2,331 requests in 21 s (about 111 per second) before the harness stopped it. This run is slower per request and longer; the two agree on the absence of a bound but not on the rate.

## Per case and control: turns that ended with a result

Rows are main requests the stub received, then the terminal `ResultMessage`. "Final file" is the `steps` value in the worktree after the turn (20 is the baseline, 28 is the scripted edit). "CLI exited" is true for every row in this table. No row had a non-`None` `AssistantMessage.error`.

| case | control | requests | `subtype` | `is_error` | `structured_output` | final file |
| --- | --- | --- | --- | --- | --- | --- |
| valid | none | 4 | `success` | false | the conforming object | 28 |
| valid | `max_turns=2` | 2 | `error_max_turns` | false | none | 28 |
| valid | `max_turns=5` | 4 | `success` | false | the conforming object | 28 |
| valid | budget, 10/10-token usage | 4 | `success` | false | the conforming object | 28 |
| valid | budget, 1M-token usage | 1 | `error_max_budget_usd` | false | none | 20 |
| valid | `MAX_STRUCTURED_OUTPUT_RETRIES=2` | 4 | `success` | false | the conforming object | 28 |
| omit | `max_turns=2` | 2 | `error_max_turns` | false | none | 28 |
| omit | budget, 10/10-token usage | 34 | `error_max_budget_usd` | false | none | 28 |
| omit | budget, 1M-token usage | 1 | `error_max_budget_usd` | false | none | 20 |
| malformed | none | 7 | `error_max_structured_output_retries` | true | none | 28 |
| malformed | `max_turns=2` | 2 | `error_max_turns` | false | none | 28 |
| malformed | `max_turns=5` | 5 | `error_max_turns` | false | none | 28 |
| malformed | budget, 10/10-token usage | 7 | `error_max_structured_output_retries` | true | none | 28 |
| malformed | budget, 1M-token usage | 1 | `error_max_budget_usd` | false | none | 20 |
| malformed | `MAX_STRUCTURED_OUTPUT_RETRIES=2` | 4 | `error_max_structured_output_retries` | true | none | 28 |
| malformed-then-valid | none | 5 | `success` | false | the conforming object | 28 |
| malformed-then-valid | `max_turns=2` | 2 | `error_max_turns` | false | none | 28 |
| malformed-then-valid | `max_turns=5` | 5 | `success` | false | the conforming object | 28 |
| malformed-then-valid | budget, 10/10-token usage | 5 | `success` | false | the conforming object | 28 |
| malformed-then-valid | budget, 1M-token usage | 1 | `error_max_budget_usd` | false | none | 20 |
| malformed-then-valid | `MAX_STRUCTURED_OUTPUT_RETRIES=2` | 4 | `error_max_structured_output_retries` | true | none | 28 |

Observations on these rows:

- **`subtype` and `is_error` separate the limits.** Only `error_max_structured_output_retries` set `is_error: true`. `error_max_turns` and `error_max_budget_usd` set `is_error: false`. `ResultMessage.result` was an empty string in the limit cases sampled, and the SDK's `ResultMessage` carries no `errors` field, so the CLI's message text for the retries case is not visible through the SDK in this version.
- **The `error` field stayed `None`.** `AssistantMessage.error` was `None` on every assistant message in every row above. Hitting a limit did not set it.
- **A limit can arrive before the edit, or after it.** `max_turns=2` ended every case after the Edit had applied (file 28) and before any `StructuredOutput` call. The 1M-token budget ended every case after the first request, before the Edit (file 20). The tree shows which one happened; the `subtype` does not.
- **`max_turns` did not bound the omitted-tool case at 5.** `omit` with `max_turns=5` is in the wall-limited table below. At 2 it ended after 2 requests. In `malformed`, `max_turns=5` ended after 3 `StructuredOutput` calls, before the CLI's own retry bound (5 calls).
- **The budget bounds the omitted-tool case only in proportion to what the stub reports.** The CLI computed cost from the reported usage: 0.0003 USD per request at 10/10 tokens, so the 0.01 USD limit ended `omit` after 34 requests (0.0102 USD) in 0.08 s. At 1M input tokens a request cost about 10 USD and the limit ended every case at the first request. Cost came from stub-reported tokens and the CLI's price table for whatever model name the CLI sent; no real price or token count is involved.
- **`MAX_STRUCTURED_OUTPUT_RETRIES=2` ended `malformed-then-valid` with no result.** The second call conformed and its tool result read `Structured output provided successfully`, yet the turn ended `error_max_structured_output_retries` with `structured_output: none`. The tool results alone would suggest success. How the CLI counts toward this limit was not isolated beyond this row.
- **Budget at 10/10 tokens did not change `malformed` or `malformed-then-valid`:** both ended on their own before the limit (7 and 5 requests at 0.0021 and 0.0015 USD).
- **`interrupt()` at 3 s was not issued for `valid`, `malformed` or `malformed-then-valid`.** Each turn had ended in under 0.05 s, so there was no interrupted turn to record. The rows exist in the traces with `interrupt.issued: false`.

## Interrupted turn

Kept apart from the failed API calls below.

| case | control | requests | `subtype` | `is_error` | `error` values | final file | CLI exited |
| --- | --- | --- | --- | --- | --- | --- | --- |
| omit | `interrupt()` at 3.0 s | 980 (979 when issued) | `error_during_execution` | false | `None` | 28 | yes |

- `interrupt()` returned in under 0.01 s with no exception, and the receive loop then produced a `ResultMessage` with an empty result text. The loop had reached 979 requests in 3 s (about 326 per second, faster than the unbounded run). After `disconnect()` the CLI child had exited.
- An interrupted turn read `is_error: false`, as in the earlier findings. The omitted-tool turn was stopped by the caller; nothing in the result says the model had not called the tool beyond the `subtype` and the empty structured output.

## Failed API calls

The only failed API calls in this spike are the stub's own refusals (HTTP 400 `invalid_request_error`, text `stub request ceiling 3000 reached`). They occurred in the three `omit` runs that no control ended:

| case | control | served | refused | `error` values on assistant messages | result |
| --- | --- | --- | --- | --- | --- |
| omit | none | 3,000 | 2,731 | `None` 3,000; `unknown` 2,728 | none by 126.4 s |
| omit | `max_turns=5` | 3,000 | 2,372 | `None` 3,000; `unknown` 2,369 | none by 120 s |
| omit | `MAX_STRUCTURED_OUTPUT_RETRIES=2` | 3,000 | 2,251 | `None` 3,000; `unknown` 2,248 | none by 120 s |

- A 400 did not end the turn and was not retried with a pause: the CLI kept re-prompting at the same rate. This differs from the earlier finding that a 400 returned a result after one request (`subtype: success`, `is_error: true`); that run had no schema constraint and so no stop-hook reminder. Whether the schema constraint explains the difference was not isolated, and no other status (429, 5xx, 401) was tried with the schema.
- In each run the `unknown` count is 3 below the refused count; the cause was not isolated.
- A stub that ends the stream or closes the connection at the ceiling, rather than answering 400, was not tried.

## Turns ended by the harness wall limit

The three rows above (`omit` with no control, `max_turns=5`, retries env) are the only runs without a result. The harness cancelled the receive loop at the wall limit of 120 s (the `omit` run with no control recorded 126.4 s elapsed, because the receive loop kept running past the limit) and called `disconnect()`, which returned in 0.01 s each time. In `traces/summary.md` the interrupt rows for `valid`, `malformed` and `malformed-then-valid` show 3.0 s although no interrupt was issued; those turns ended in under 0.05 s. The surface file was 28 (the Edit had applied) in each. The CLI child had exited 1.5 s later in each. These rows establish no outcome beyond that window.

## Role turns that return a typed result

Listed from `docs/architecture.md` and `src/clo/models/agents.py`, `src/clo/workflow/role_specs.py`. The scripted cases ran one turn shaped like the `patch_proposer` (Read, Edit, structured result) with a stand-in schema `{score, lesson}`, not the Optimus types. Rows for the other Roles state what the source says their turn can touch, not an observed trace. The `proposer_critic` is not a Role and returns free prose, so it has no row.

| Role (response type) | what the tree and tool results show | what only a typed result supplies | observed |
| --- | --- | --- | --- |
| `patch_proposer` (`ProposerResult`: `rationale`) | In the `valid` case the tree shows the diff (`steps: 20` to `28`) and the tool results show a successful Read and Edit. The same tree and tool results appeared in `omit`, `malformed` and every limit row that ended after the Edit. | `rationale`, which the run loop writes as the commit's change description. The diff shows what changed; no field of the tree or tool results carried a reason. | scripted case; the `rationale` field itself was not scripted |
| `experiment_planner` (`ExperimentPlan`: `hypothesis`, `target_surfaces`, `change_strategy`, `expected_impact`, `stop_recommendation`, `stop_reason`) | Its skills hold `history_explorer` only, so its turn changes no tree; its tool results would be history reads. | every field: the run loop reads `stop_recommendation`, and the hypothesis is written to the commit and appears in later prompts, and `target_surfaces` appears in the proposer's prompt. | read from source, not scripted |
| `success_evaluator` (`SuccessAnalysis`: `lesson`, `success_summary`) | Its skills hold `history_explorer` only, so no tree change; tool results would be history reads. | `lesson` and `success_summary`, which go into the commit. | read from source, not scripted |
| `failure_evaluator` (`FailureAnalysis`: `diagnosis`, `repair_target`, `repair_direction`, `revise_direction`) | Its skills hold `history_explorer` only, so no tree change. | `repair_target`, which routes the iteration to a repair attempt, a revise commit or burnout, and the directions. | read from source, not scripted |

This table records what each turn's other evidence shows and what a typed result adds. It does not say whether any turn needs structured output.

## Bounded failures and what the current Optimus mapping does

Read from `docs/architecture.md` (Error Handling, Burnout policy) and `src/clo/core/run_loop.py`, `src/clo/core/role_spec.py`, `src/clo/core/role_loop.py`, `src/clo/llm.py`. Not executed. `src` contains no code that receives a Claude Agent SDK `ResultMessage`; today's Roles run through `DefaultRoleRunner` and `agent_framework`. The mapping below is therefore the path each condition would take if it arrived at the existing exception types, and where no existing type fits the source says nothing. No mapping is proposed and `d-halt-abandon` is open.

| bounded failure observed | nearest current path (read from source) |
| --- | --- |
| `error_max_structured_output_retries` (`is_error` true), malformed output after a permitted edit | A `StructuredOutputError` after `schema_retry_cap` becomes `RoleSchemaBurnout`. For the planner (`schema_burnout="halt"`): `RoleHalt`, exit code 2, no abandoned slot consumed, branch checked out back to the original. For `patch_proposer`, `success_evaluator` and `failure_evaluator` (`"abandon"`): an abandoned commit with `RoleMalformedPayload` (`proposer_malformed`, `success_evaluator_malformed`, `failure_evaluator_malformed`), one slot consumed against `max_abandoned_iterations`, run continues. Source has no code that maps this subtype to `StructuredOutputError`. |
| `error_max_turns` (`is_error` false), edit applied or not | No counterpart in source. Source has no turn limit. |
| `error_max_budget_usd` (`is_error` false), edit applied or not | No counterpart in source. The architecture states the framework does not aggregate token usage or enforce USD budgets. |
| model never calls the structured-output tool, no result | No counterpart in source. `classified_run` reclassifies an empty parsed value as `StructuredOutputError`, which is then the same path as the first row. A call that never returns has no wall limit in `classified_run`; `asyncio.TimeoutError` raised by a caller's own wrapper is a transient type and becomes `TransientCallError` after `transient_retry_cap`, then `TransientHalt`, exit code 2, no slot consumed. |
| interrupted turn (`error_during_execution`, `is_error` false) | No counterpart in source. The run loop checks `cancel_event` between iterations and ends with `abandoned_externally`; a mid-iteration stop is covered by the stated non-goal of no mid-iteration resumability (the worktree is discarded on the next start). |
| failed API call: HTTP 400 `invalid_request_error`, assistant `error: unknown` | `classified_run` re-raises `ChatClientInvalidRequestException` and `AgentInvalidRequestException` unchanged ("bubble loudly"); they are not `TransientCallError`. Network, 5xx, auth, rate-limit and timeout failures that exhaust `transient_retry_cap` become `TransientHalt` (exit code 2, no slot consumed). How a 400 from this CLI would arrive is not defined in source. |
| Check burnout on the proposer (not exercised here) | Abandoned commit with `ProposerCheckBurnoutPayload`, slot consumed. Included because a permitted edit followed by a rejected Check is the scenario the `malformed` case extends. |

## Which options the evidence rules out, and which it leaves open

Request ceiling and bound on a turn:
- Rules out: relying on the CLI alone for the omitted-tool case. It had no bound within 5,731 requests and 126 s, and a refused request (HTTP 400) did not end it. Rules out relying on `max_turns=5` or `MAX_STRUCTURED_OUTPUT_RETRIES=2` alone for that case; neither ended it.
- Established: `max_turns=2` and a budget at the stub's reported usage each ended the omitted-tool case, after 2 and 34 requests. A malformed-output turn ended itself after 5 failed tool calls. A wall limit with `disconnect()` left no CLI child in any run.
- Leaves open: the largest `max_turns` that still bounds the omitted-tool case (only 2 and 5 were tried); how a real model's usage and prices compare to the stub's; a limit imposed on the stub's side other than HTTP 400; and a harness-side request or time ceiling, which this spike used only as the wall limit.

Result fields as a signal:
- Rules out: classifying by `is_error` alone, which was false for the turn, budget and interrupt endings and true only for the structured-output retries ending. Rules out `AssistantMessage.error`, which was `None` for every limit ending and `unknown` for refused requests.
- Established: `subtype` named each limit distinctly. The tree showed whether the edit had landed in each.
- Leaves open: classification by `subtype` plus the tree; whether a later CLI version changes these names.

Whether a turn that leaves a diff needs a typed result:
- Established: for the `patch_proposer`-shaped turn the tree showed the diff and the tool results showed the Read and Edit in every ending that followed the Edit, with or without a result. The stub's result fields were not scripted for content, so the evidence does not show what a real model's `rationale` would contain.
- Leaves open: whether each Role needs structured output; this spike made no such test.

`d-halt-abandon`:
- Established: the condition that most directly bounds a Role turn in the CLI (`error_max_structured_output_retries`) has a nearest path in source that depends on the Role (halt for the planner, abandon for the others). Turn limit, budget, interrupt and the omitted-tool no-result case have no path in source.
- Leaves open: every mapping.

## Limits of the evidence

- The model is a script and the gateway a stub. Real models may call the structured-output tool, and real gateways may return other statuses and headers. Only HTTP 400 was used as a refusal.
- One CLI version (2.1.71), one SDK version, one machine, one run per cell; request rates and elapsed times were not repeated and vary with load. The 120 s wall limit ended three runs, so for them "no bound" means none within that window.
- The schema is a two-field stand-in, not the Optimus response types. The omitted-tool and malformed cases script a model that always omits or always fails; no model that tires of either was scripted.
- Cost and budget behavior depend on stub-reported token counts and the CLI's price table for the model name it sent; no real spend occurred.
- The Optimus run loop and `DefaultRoleRunner` were not executed. The halt-versus-abandon column is read from source.
- The `MAX_STRUCTURED_OUTPUT_RETRIES` variable was found by reading strings from the bundled binary, not from documentation.
- Network isolation was by base URL and a refusing proxy. A CLI that ignored the proxy variable would not have been constrained by the trap; only one non-stub host (`raw.githubusercontent.com`) was seen contacting it.
- No LLM call and no live endpoint were used.
