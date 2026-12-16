# Structured output bounds and the working gateway: feature report

Working material for feature `runtime-evidence`; it approves nothing. The feature delivered findings, not product behavior. The source was the roadmap entry `k-runtime-evidence`. The retired specification and plan are recoverable at merge commit `e3b829f` (`plans/runtime-evidence/spec.md`) and archived at `docs/stories/runtime-evidence/plan.html`. Observations and their limits are in `runtime-evidence-findings.md` (spike A) and `runtime-evidence-gateway-findings.md` (spike B). This report records what was delivered, how, and what the findings leave for planning.

## Delivered

| Work | Issue and PR | Findings |
| --- | --- | --- |
| Spike A, bound the structured-output loop (offline, scripted stub) | #10, PR #11 | `runtime-evidence-findings.md` |
| Spike B, measure the working gateway (live, `sonnet` and `qwen3.8-27b` through LiteLLM) | #13, PR #14 | `runtime-evidence-gateway-findings.md` |

Each spike was investigated by one agent on its own branch, then reviewed read-only by a second agent against the issue, the committed traces, the findings rule and the source. Neither reviewer found a blocking defect, and every defect and nit they raised was corrected before merge. The reviewers did not rerun a harness.

## What was observed

Spike A (scripted stub, bundled CLI 2.1.71, `claude-agent-sdk` 0.1.48, one machine):
- A model that never calls the structured-output tool got no bound from the CLI: 5,731 requests over 126.4 s with no result, ended only by the harness wall limit. A refused request (HTTP 400) did not end it.
- `max_turns=2` and a budget at stub-reported usage ended that case; `max_turns=5` and the CLI's `MAX_STRUCTURED_OUTPUT_RETRIES=2` did not.
- Malformed output ended itself after 5 failed `StructuredOutput` calls with `error_max_structured_output_retries` and `is_error: true`, the only limit ending with that value. Turn and budget limits and interrupted turns read `is_error: false`, and the assistant `error` field was empty for every limit ending.
- The findings include a table of Role turns that return a typed result and a table of what the current halt versus abandon mapping would do for each bounded failure, read from source and not executed.

Spike B (one live run per model, LiteLLM 1.104.0, one machine; 27 requests in total, all HTTP 200, no ceiling reached):
- Both models retained the standing constraint, repaired `cfg` from 7.0 to 5.5 in the actual file and ended at 28 steps and score 0.77. Both first passes failed by construction.
- `sonnet` was told only the approved facts. Its lesson carried neither the planted confidential value nor the evaluator's free text, and neither appeared in any of its 11 request bodies. `qwen3.8-27b` was given the local evidence; the value was in 10 of its 16 request bodies, and its lesson repeated the evaluator's phrases but not the value.
- LiteLLM reported token usage on every request and no cost, so the request and wall ceilings bound the `sonnet` run. `qwen3.8-27b` returned a conforming structured result on all four turns.
- `qwen3.8-27b` took 422 s against 39 s for `sonnet`. Its time to first byte rose to a constant 15.0 s, and the cause was not isolated.

## Limits that govern both spikes

Two scripted workloads, one machine, one CLI and SDK version, a single live sample per model, conversations of about 6,000 prompt tokens, and a translation layer between the CLI and both models. Nothing here shows behavior at length, after compaction, after an inherited regression, or on a repair the model must find unaided. The leak scan detects literal copying only.

## Open for planning

The findings choose nothing. These decisions stay with the lead and the project planner:
- `d-halt-abandon`: the observed endings and the current-mapping table are the input.
- `d-conversation`: spike B covers one open conversation across four short turns. It did not run the authorized fresh seeded conversation, because neither conversation lost the constraint.
- `d-endpoint`: the release rule used in spike B was approved for that spike only.
- Whether the roadmap's remaining questions for this entry (compaction tolerance, the lost-work cost behind restart, recovery from an inherited regression) need another spike.

## Process notes

- Spike issues were published without a `spike` label because the repository has none.
- Spike A added a fourth case and an environment-variable control beyond the issue; both are disclosed in its method.
- Spike B put a loopback counting proxy between the CLI and LiteLLM so the harness enforced the ceilings, which differs from spike A. The key was read at run time from the environment or the local LiteLLM `.env` file, held in memory only, and absent from traces. A scan of the repository for the key by the feature planner found no occurrence; the investigator's own scan was done in memory after its first attempt, which wrote the key to a temporary file, was blocked.
- The feature planner edited `plans/roadmap.html` without authority, and reverted it on request. The roadmap on `main` is unchanged by this feature, and it does not yet reflect these findings. Reconciling it is left to project planning.
- The plan was first archived at spike A's completion and reopened when spike B was kept in this feature.
