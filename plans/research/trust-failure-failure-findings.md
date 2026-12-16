# Spike B findings: SDK failures and experiment outcomes

Working material for feature `trust-failure`; it approves nothing. The retired feature specification (`plans/trust-failure/spec.md` at `0e71e1b`) governed scope, and `d-halt-abandon`, `d-hook-denial` and `d-egress` stay undecided until the lead decides them. Issue: Rakurai/optimus #8. Spike A's findings are in `trust-failure-confidentiality-findings.md`, where "item 8" below is found. The harness and traces named below were retired with the planning directory and are recoverable from `plans/trust-failure/spike-results/` at commit `0e71e1b`; the earlier conversation spikes' material is recoverable from merge commit `51e29d8`.

## Method

- Reproduce offline with one command from this directory: `uv run python run_failure.py` (about 20 minutes, mostly retry backoff). `--part faults|caps|workload` and `--only ID[,ID]` limit it. Each case writes `traces/failure/<case>.json`.
- Runtime: claude-agent-sdk 0.1.48 with bundled CLI 2.1.71 (`traces/failure/environment.json`), one macOS machine. The CLI is the real bundled binary; the gateway is a scripted stub on loopback. The harness reuses spike A's stub gateway and script policy and adds `harness/faults.py` (a gateway that fails on demand, and a proxy that drops or holds connections) and `harness/failure_runner.py`.
- Faults apply to main agent-loop requests only. Kinds: an HTTP status with optional headers, a stall before any bytes, a stall after the stream's first event, and a stream cut mid-text. Each fault repeats forever or a set number of times.
- The Check, platform run, evaluation and commit are deterministic harness code (`harness/workload.py`, copied from the conversation harness). The Optimus run loop was not executed. Where this note says what Optimus does with an outcome, that is read from `docs/architecture.md` and `src/clo/core/run_loop.py`.
- The process environment is reduced to an allow-list, because the CLI refuses to start when it sees the variables of an enclosing Claude Code session.

## Limits that govern every result

- The gateway and the model are scripts. Backoff and retry behavior is the CLI's, observed against this stub; other gateways may send other headers.
- One run per case on one CLI version. Retry counts and timings were not repeated.
- Failures were injected at the gateway. Nothing was dropped below the proxy layer: the "network" cases use `HTTPS_PROXY` pointing at a refusing, dropping, silent or absent proxy, and a CLI that ignored the proxy variable would not have been constrained. An operating-system firewall was not used.
- The Optimus-side outcome (halt or abandon, slot, observer) is read from source and not run, so it describes the documented mapping, not an observed one.
- No live endpoint, no LLM call.

## Failure kinds: what the CLI and SDK did

Requests counted are main agent-loop requests at the gateway. "Result" is the SDK's `ResultMessage`; "error" is `AssistantMessage.error`. The surface tree was unchanged in every case where no edit was scripted to succeed.

| case | CLI behavior | SDK result | error field | tree |
| --- | --- | --- | --- | --- |
| 429 always, `retry-after: 1` | 11 requests, one per second, over 10 s | `subtype: success`, `is_error: true`, text `API Error: 429 …` | `unknown` | unchanged |
| 429 once | 4 requests, the turn completed | success, edit applied | none | edited |
| 503 always | 11 requests with growing gaps (0.6 s up to about 40 s) over 185 s | `subtype: success`, `is_error: true`, `API Error: 503 …` | `unknown` | unchanged |
| 503 once | 4 requests, recovered after 0.6 s | success, edit applied | none | edited |
| 529 always | 11 requests over 181 s | `success`, `is_error: true`, `API Error: 529 …` | `unknown` | unchanged |
| 401 always | 11 requests over 184 s | `success`, `is_error: true`, `Failed to authenticate. API Error: 401 …` | `authentication_failed` | unchanged |
| 400 always | 1 request, no retry | `success`, `is_error: true`, `API Error: 400 …` | `unknown` | unchanged |
| stall before any bytes, default timeout | 1 request; no result within 60 s, the CLI still waiting | none yet | none | unchanged |
| same stall, `API_TIMEOUT_MS=8000` | 11 requests, gaps growing from 8 s, over 255 s | `success`, `is_error: true`, text `Request timed out` | `unknown` | unchanged |
| stall after the stream's first event, `API_TIMEOUT_MS=8000` | the 8 s timeout did not fire; the second request, non-streaming, arrived when the stall ended at 120 s; no result by 200 s | none yet | none | unchanged |
| stream cut mid-text, always | 2 requests at once: the streaming one, then a non-streaming one | `error_during_execution`, `is_error: false`, empty text | none | unchanged |
| stream cut once | 4 requests; the non-streaming retry succeeded and the turn completed | success, edit applied | none | edited |
| cancel the reading task during a stall | 1 request; no exception; disconnect returned at once | none | none | unchanged |
| `interrupt()` during a stall | returned at once | `error_during_execution`, `is_error: false`, empty text | none | unchanged |
| decision to stop before editing | 1 request | `success`, `is_error: false`, text `done` | none | unchanged |
| `Edit` called without `new_string` | 3 requests; the tool result was an error that went back to the model | `success`, `is_error: false` | none | unchanged |
| `Edit` with a string not in the file | same | same | none | unchanged |
| schema-constrained turn, stub never calls the structured-output tool | the CLI re-prompted without pause (`Stop hook feedback: You MUST call the StructuredOutput tool…`): 2,331 requests in 21 s, no result when the wall limit ended the case | none yet | none | unchanged |

Observed across the cases:

- **A failed API call came back as `subtype: "success"`.** Rate limiting, service errors, authentication failure, an invalid request and a timeout all returned `subtype: success` with `is_error: true` and the error as text. Only `is_error` and the text distinguished them from a completed turn. A stopped turn (`interrupt()`, an exhausted stream) returned `error_during_execution` with `is_error: false` and empty text.
- **`AssistantMessage.error` named one kind.** `authentication_failed` appeared for 401. Rate limit, overloaded, unavailable, invalid request and timeout all read `unknown`. The status was in the text only.
- **The CLI retried before returning anything.** Each retried kind used 10 retries (11 requests). With `retry-after: 1` they were one second apart and the turn took 10 s. Without it the gaps grew, and the turn took about 3 to 4 minutes. A caller that adds its own retry multiplies these.
- **A timeout cut by `API_TIMEOUT_MS` was retried the same way.** Without the variable one stalled request was still pending after 60 s. A stall after the stream began was not cut by the 8 s timeout in this window.
- **A cut stream retried at once with a non-streaming request** and, when that also failed, ended the turn without error text.
- **No process was left.** In every case, including the interrupted, cancelled and wall-limited ones, no CLI child remained after `disconnect()` returned (checked 1.5 s later), and disconnect never raised.
- **Tool failures and a decision not to edit are not SDK failures.** Both returned `success` with an unchanged tree. Whether an edit happened is visible only in the tree or the tool results.
- **Wall-limited cases** (one stalled request; the stream stall; the schema turn) show the CLI still running at the limit. They establish no outcome beyond that window.
- **Schema-constrained output**: the case had no scripted edit, so malformed output after an edit was not run in this form. The CLI's response to a model that does not call the structured-output tool was an unpaused re-prompt loop; its own bound was not reached in 21 s. A model that does call the tool was not scripted.

## What Optimus does today, read from source

From `docs/architecture.md` (failure table) and `src/clo/core/run_loop.py`; not executed here.

| outcome | Optimus path | iteration slot | observers | client, worktree, branch |
| --- | --- | --- | --- | --- |
| transient LLM failure (network, 5xx, auth, content filter, rate limit, timeout) after `transient_retry_cap` retries | `TransientCallError`, then `TransientHalt`, exit 2 | not consumed | the halt branch returns before the commit paths that fire observers | `checkout_branch(original_branch)` runs; worktree cleanup is not visible in that branch |
| Check burnout | abandoned commit, `ProposerCheckBurnoutPayload` | consumed (`abandoned_count`) | fired on the abandoned path | commit on the experiment branch |
| schema burnout of the proposer or an evaluator | abandoned commit, `RoleMalformedPayload` | consumed | fired | commit |
| planner schema burnout | `RoleHalt`, exit 2 | not consumed | not fired | `checkout_branch(original_branch)` |
| a raising observer | `ObserverHalt`, exit 2 | not consumed | the failing one | chain stops |

The SDK has no `TransientCallError`. To reproduce the halt rule, a design would have to read `is_error` and the text itself; nothing in these runs showed another signal for the kinds that read `unknown`.

## Check retry caps

The Check loop of `core/role_loop.py` was mirrored: `cap` is the number of retries after the first attempt, and a first edit sets steps to 40 against a ceiling of 30. After a rejection the surface is restored and the objection sent in the same conversation. A compliant model then sets 28; a stubborn one sets 40 again.

| cap | model | edit attempts | Checks | gateway requests | outcome | final tree |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | compliant | 1 | 1 | 3 | abandon (Check burnout) | restored: steps 20, clean, baseline only |
| 0 | stubborn | 1 | 1 | 3 | abandon | same |
| 1 | compliant | 2 | 2 | 6 | passed, committed | steps 28, one experiment commit |
| 1 | stubborn | 2 | 2 | 6 | abandon | restored, baseline only |
| 2 | stubborn | 3 | 3 | 9 | abandon | restored, baseline only |

- A cap of 0 allowed one attempt and abandoned on its first rejection. A cap of N allowed N + 1 attempts.
- The model's behavior did not matter at cap 0, since its first attempt was the same.
- Hook denial counts: `d-hook-denial` rests on the permissions spike's counts (issue #4; `plans/conversation/spike-results/findings-permissions.md` on `main` today, `plans/research/conversation-permissions-findings.md` once PR #6 merges); they were not repeated.

## The whole workload with network access besides the gateway removed

The workload: plan edit rejected by Check and restored, corrected edit, platform run and evaluation giving a repair direction, repair edit, platform run, success evaluation and commit, then a lesson turn. One conversation, 10 gateway requests.

| non-gateway network | traffic flags | completed | elapsed | requests the CLI made elsewhere |
| --- | --- | --- | --- | --- |
| proxy refuses (403) | on | yes | 0.4 s | 1 `CONNECT raw.githubusercontent.com:443` |
| proxy accepts and closes | on | yes | 0.4 s | 1, same host |
| proxy accepts and holds silent | on | yes | 0.4 s | 1, same host |
| proxy address with nothing listening | on | yes | 0.4 s | not visible, since no server recorded it |
| proxy accepts and closes | off | yes | 0.6 s | 3: `api.anthropic.com:443` and `raw.githubusercontent.com:443` |
| proxy accepts and holds silent | off | yes | 5.7 s | 3, same hosts |

- All six runs ended with the same tree: steps 28, cfg 5.5, one experiment commit.
- The one cost seen was a delay of about 5 s in the first turn when the proxy held connections silent with the traffic flags off. With the flags on, the held connection cost nothing measurable.
- Which requests to other hosts carry what payload, when they succeed, is in `trust-failure-confidentiality-findings.md` (item 8). It is not repeated here.
- The runs show the workload does not depend on a reply from any host but the gateway, for connections refused or held at the proxy. They do not show it under an operating-system firewall, and a CLI that bypassed the proxy variable was not tested.

## Which options the evidence rules out, and which it leaves open

`d-halt-abandon`
- Rules out: classifying by `ResultMessage.subtype`, which read `success` for every failed API call. Rules out classifying by `AssistantMessage.error` alone, which named one kind of the six failure statuses.
- Established: the CLI retries rate limit, service errors, authentication and timeouts internally before returning, taking 10 s to about 4 minutes. Stream cuts retry once, non-streaming. Nothing in the SDK reports the retry count except the gateway-side request log.
- Leaves open: which kinds halt and which abandon, whether to classify by text, and whether Optimus retries on top of the CLI's own.

`d-hook-denial` and the meaning of a zero cap
- Established: a cap of 0 gave one attempt and an abandon on the first rejection; a cap of N gave N + 1 attempts, with the tree restored in every abandon. Hook denial counting rests on the earlier spike.
- Leaves open: whether a denial counts as a Check rejection.

`d-egress`
- Rules out: nothing further to what spike A's findings ruled out.
- Established: the workload completed with refused, dropped, held-silent and absent non-gateway connections at the proxy, with a delay of about 5 s in one flags-off case.
- Leaves open: allowing only the gateway at the network, which this showed workable only at the proxy layer; accepting the traffic; seeding the cache. Behavior under an operating-system firewall, or a CLI that ignores the proxy variable, was not measured.

A custom parsing fallback (the spike's question): the stub never produced a schema failure the SDK could classify, so whether native structured output suffices is open. The only observed behavior was the unpaused re-prompt loop.

## Not run

- A live endpoint; real status headers from the production gateway.
- An operating-system firewall, packet drop, or a CLI that ignores `HTTPS_PROXY`.
- A model that calls the structured-output tool correctly, or malformed output after an edit.
- `max_turns`, `max_budget_usd`, and fallback-model options; newer CLI versions.
- The Optimus run loop against any of these outcomes.
