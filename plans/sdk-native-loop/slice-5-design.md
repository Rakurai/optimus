# Slice 5 design: bounds and exits

_Working design record for [issue #72](https://github.com/Rakurai/optimus/issues/72), design revision 1. `spec.md` governs; this note settles the choices the spec leaves to the designer and the task order. Delete it when the slice's tasks are spent and the README documents the bounds._

## Settled choices

**Classification (R3).** `Conversation` classifies a turn from the result's `subtype`, `is_error`, the `AssistantMessage.error` seen on the turn, the application's own cancel state and the tree, never from `subtype` alone. The research (`plans/research/trust-failure-failure-findings.md`) established that a failed API call arrives as `subtype: success` with `is_error: true`, that only 401 names its kind in `error` (`authentication_failed`), and that a cut stream arrives as `error_during_execution` with `is_error: false`.

| Ending | `subtype` / `is_error` | Outcome |
| --- | --- | --- |
| API failure after the CLI's retries | any, `is_error: true` | halt `api_error` |
| authentication failure | `AssistantMessage.error == "authentication_failed"` | halt `authentication_failed` |
| deadline exceeded | the loop's own timer fired | halt `deadline_exceeded` |
| interrupted stream | `error_during_execution`, `is_error: false`, no application cancel | halt `interrupted_stream` |
| anything else not understood | | halt `unclassified` |
| turn limit without a reply (`error_max_turns`), or a reply that fails validation or is empty where the turn needs content | `is_error: false` | abandon `proposer_malformed` on `opening`, `check` and `repair` turns, `lesson_malformed` on the `evaluation` turn |
| `KeyboardInterrupt` / cancellation | | propagates after cleanup (exit 130) |

`ConversationHalt.halt_kind` becomes the literal of the five halt kinds above. `lesson_malformed` is added to `RoleMalformedReason` (stage `evaluate_success`). Optimus adds no retry to the CLI's. The abandon rides the existing `AbandonSignal(RoleMalformedPayload(...))`, so the run loop's abandon path (marker commit, slot consumed, observers fired) is unchanged.

**Deadline (R1).** `Conversation.send` bounds the exchange with `asyncio.timeout(deadline_seconds)`; on expiry it ends the turn (interrupt the client, then the context's `disconnect` ends the CLI child) and raises the `deadline_exceeded` halt. Whatever the CLI is waiting for (a stalled call, a re-prompt loop) the deadline stops it. The README line "not yet enforced" is replaced.

**Observers (R4).** An abandon fires observers once, as today. A halt and a cancel record nothing and fire none (an `IterationCommitted` event needs a commit); this keeps the existing posture of `ObserverHalt` and the old halt paths. If the lead reads R4 as requiring an event for halts, that is a contract change (open question 1).

**CLI (R5).** `clo optimize` keeps `conversation_halt` and exit 2 and adds `details={"halt_kind": <kind>}` to the JSON error; the text output names the kind in its message. Exit 130 for a cancel is unchanged.

**Audit guard (R7).** `Conversation.send` catches an exception from `AuditLog.append` in its `finally` when an exception is already in flight and lets the in-flight one propagate (the failure is logged). A failed append on a successful turn is not specified; the worker keeps today's behavior (it propagates) unless the review disagrees.

**Endpoint (R7).** Extend the suppressed set with the six variables the issue names; no allow-list (proxy and path variables must stay inherited, as slice 3 settled). The test is neutral between the two options: it checks the merge of an inherited environment with `Endpoint.environment`.

**Slow test (R8).** Cause established from the source, not by running the 185 s test: `TestTheDiffCheckStillCatchesWhatTheRulesAllow` scripts only `exp-001` while the policy allows five abandons (`max_abandoned_iterations` default 5). The cap-0 abandon consumes a slot, the loop starts `exp-002`, the scripted model's `self.steps["exp-002"]` raises `KeyError` inside the stub's handler, the connection drops, and the CLI retries a dropped connection for about three minutes before the run halts; the test only reads `exp-001`'s record. This is a test defect, not a driver defect. The stub now answers a script error with a 400 and records it in `gateway.errors`. The R8 task fixes the test (script `exp-002` or set `max_abandoned_iterations: 1`), asserts `gateway.errors == []` in the scripted-run helper at exit, and records the new duration.

**Harness.** `tests/stub_gateway.py` gains `Fault` (HTTP status with optional `retry-after`, stall, stream cut) and answers a script error with a 400; `tests/scripted_run.py` gains `fault=`, `plain_text=`, `child_pids()` and an `observers` argument on `optimize_api`. Committed with the design.

## Behavior tests

`tests/test_conversation_exits.py` (real CLI against the stub, a class-scoped scenario per parameter), `tests/test_conversation_robustness.py` (fake client, no CLI), and one test appended to `tests/test_endpoint.py`.

| Requirement | Tests | Red now |
| --- | --- | --- |
| R2 row 2, R3, R4, R6 (malformed) | `test_conversation_exits.py::TestAMissingOrMalformedReplyAbandonsTheIteration`, three scenarios (turn limit without a proposal, empty hypothesis, empty lesson) x four tests: abandon record and reason, slot consumed (`budget_exhausted`), one observer event, nothing left behind (worktrees, caller HEAD, scratch directory, no bundled CLI child) | 9 of 12: all three scenarios halt instead of abandoning. The three `nothing_left_behind` tests pass (behavior to preserve) |
| R3 | `test_conversation_robustness.py::test_a_turn_is_classified_...` (7 cases at the SDK boundary with a fake client: API failure, authentication, interrupted stream, unknown subtype, turn limit, no structured output, invalid structured output) | 7 of 7, on the missing `TurnFailed.halt_kind` attribute (see *Limits*) |
| R1, R2 row 1, R4, R9 | `TestAnEndingThatIsAHaltStopsTheRunAndConsumesNoSlot`: a gateway that answers every call with a 400 and a gateway that stalls, each with a 2 s deadline, each x three tests (halt kind `deadline_exceeded`, nothing recorded and no observer event, ends within 15 s with nothing left behind); `TestAModelThatOnlyAnswersInText` (3 s deadline, turn limit 100000, the stub counts more than one request) | all: the deadline is not enforced, the watchdog ends the run |
| R6 | `TestAHaltedRunContinuesWithTheSameSlot` (a halted run continues with the same id and commits `exp-001`) | red through the halt it needs |
| R2 row 5, R4, R9 | `TestAnApplicationCancel`: nothing recorded, no observer event, worktree, scratch directory and child gone, the slot free | none (passes; protects behavior) |
| R5 | `TestTheCommandMapsAHalt` (json and text): exit 2, `conversation_halt`, `details.halt_kind` | all 4 (exit 130 today: the deadline is not enforced) |
| R7 audit | `test_conversation_robustness.py::test_an_audit_failure_cannot_replace_...` (cancellation, failed turn) | both: the `OSError` replaces them |
| R7 endpoint | `test_endpoint.py::test_inherited_variables_that_could_redirect_...` | red: all six survive the merge |
| R8 | `TestAnUnscriptedExperimentFailsFast` (a script error ends the run at once and is visible in `gateway.errors`) | none: it holds the harness change made in this design |

## Evidence the tests can pass

A stand-in (copied to `.scratch/slice-72/standin/`, untracked and not for reuse: `TurnFailed.halt_kind`, classification, `asyncio.timeout` around the exchange, the audit guard, malformed abandon in `iteration.py`, `lesson_malformed`, `halt_kind` in the run loop and the CLI details, six more suppressed variables) made every test pass: abandon class 12 of 12 (9.8 s), halt class 6 of 6 (10.1 s), plain-text 2, continue 1, cancel 1, command 4, unscripted 1, robustness 11, endpoint 1.

## Durations and the red baseline

Against the unchanged driver, each real-CLI class once: abandon class 13.8 s (setups 5.4, 2.9, 2.9 s); halt class 183 s for six tests; plain-text and continue classes 31 s each; command class 31 s per parameter; cancel 4.4 s; unscripted 4.8 s; no-CLI tests about 1 s. **Over 60 s, flagged:** the halt class on the unchanged driver. The `stalled_call` scenario's cleanup after the 30 s watchdog hung for about 2.5 minutes (the CLI was still running), which is the R9 defect on record; on the fixed driver the class takes about 10 s. I ended the leftover CLI and pytest myself. An earlier version of the halt class (a 401 with `retry-after`, a stream cut, a 400, a stall) hit the watchdog in every scenario and was reworked, see *Limits*.

Validation baseline: `uv run ruff check src/ tests/ examples/` and `uv run mypy` pass on the design commits. The full offline suite was not run in this design; the repository's last accepted result is slice 4's.

## Limits the designer found

- **A failed API call never reaches the loop under a schema.** With `output_format` set, the bundled CLI (2.1.71) re-prompts without pause after a 400 (2,144 requests in 20 s), a stream cut (2,253 in 20 s) and a 401 with `retry-after: 1` (22 requests in 20 s: retry sequences repeat). No `is_error: true` or `error_during_execution` result reached the loop in 20 s probes, though the research saw both without a schema. So the failure rows of the exits table are, through the real CLI, observable only as `deadline_exceeded`. Their classification is tested at the SDK boundary with a fake client; whether the CLI ever returns them under a schema is open question 2.
- The classification tests are red on a missing attribute (`halt_kind`) as well as on behavior, because they sit below the loop. The loop-level tests above are red on behavior.
- A pid in the child check: `pgrep -P` also listed non-CLI children of the test process; `child_pids()` now filters on `_bundled/claude`.

## Task order

[#73](https://github.com/Rakurai/optimus/issues/73) classify and abandon (R2, R3, R4, R6). [#76](https://github.com/Rakurai/optimus/issues/76) deadline and audit guard (blocked by #73). [#77](https://github.com/Rakurai/optimus/issues/77) CLI mapping and README (blocked by #76). [#74](https://github.com/Rakurai/optimus/issues/74) endpoint variables (independent). [#75](https://github.com/Rakurai/optimus/issues/75) the 185 s test (independent). Every task runs `make check`; until its task lands, each task's red tests above are the only expected failures, and after #73 the deadline and command classes still fail until #76 and #77.

Workers: stay inside your own child's scope; do not run a second interpreter (`uv run --python 3.13`) during `make check`; run real-CLI test classes one at a time with a 10-minute limit per command; report any test over 60 s.

## Open questions

1. R4 says observers receive the iteration's outcome as for any other ending. This design delivers an event for an abandon and none for a halt or a cancel (nothing is committed). Confirm, or the loop needs a new event type.
2. Does the pinned CLI ever return `is_error: true` or `error_during_execution` to a conversation opened with a schema? If not, rows 1 and 4 of the spec's table are reachable only as the deadline. A worker with a live-capable probe cannot settle this offline; the lead may accept the deadline as the bound or authorize one live observation.
3. Audit failure on a successful turn is unspecified (it propagates today).

## Standards evidence for the engineer

This slice adds a fourth convention the standards do not describe: failures are injected at the loopback gateway (`Fault`) and classification is tested at the SDK boundary with a fake client, and a test asserts that no bundled CLI child process remains. It extends the pending proposal (one reassessment after slice 6 retires the old half); nothing in `docs/CODE_STANDARDS.md` or `docs/TEST_STANDARDS.md` was edited. `CODE_STANDARDS.md` "Failures and configuration" has no home for "classify a model-call ending from the result, the error and the cancel state, never from `subtype` alone", which the spec owns.

## Test edits made in design

`tests/test_conversation_iteration.py`: removed `TestAConversationThatNeverAnswers` (a turn-limit turn halted with `halt_kind == "unclassified"`), which encoded the behavior this slice supersedes; the turn-limit abandon is now `TestAMissingOrMalformedReplyAbandonsTheIteration[turn_limit_without_a_proposal]`. Harness: `tests/stub_gateway.py` (`Fault`, script errors answered with a 400 and an interrupt) and `tests/scripted_run.py` (`fault`, `plain_text`, `child_pids`, observers).
