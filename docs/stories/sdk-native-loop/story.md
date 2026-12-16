# SDK-native experiment loop

_Story stub from project planning, 2026-12-16. Feature intake expands the behavior and acceptance criteria. The route entry in `plans/roadmap.html` (SDK-native experiment loop) holds the agreed scope and the decisions it awaits._

## Outcome

An engineer runs `clo optimize` on a plugin and the loop runs on the Claude Agent SDK, with every exit bounded and accounted for. The loop drives the agent; the agent does not drive the loop. Each iteration gives one experimenter conversation the goal, the surface and the feedback the loop chooses to release. The conversation edits the candidate with built-in file tools, the loop runs the deterministic Checks and the adapter's evaluation, and the loop alone decides what is recorded, retried, abandoned or halted. Turns are bounded by deadline and turn limit. The Role runner, `typed_call`, the Microsoft Agent Framework workflow and the direct Azure client are retired with their last callers.

The run refuses to start on a surface with uncommitted edits. Cancellation is honoured within a turn, and the CLI turns SIGINT and SIGTERM into that cancellation with the caller's branch restored. New code adds no reliance on the shared checkout's HEAD or on one run per repository.

## Integration boundary

The feature publishes optimus's local adapter contract, which optimus owns and which any platform adapter builds on without optimus knowing its consumers: execution, evaluation, Checks and the run's outcome, with one endpoint. It also publishes the CLI's run outcome, exit status and the cancellation behavior. Three seams stay open so the hosted feature extends the contract instead of replacing it:

- Endpoint choice is per conversation and made in one place.
- Feedback to a conversation passes through one point where an approved-facts release rule can later sit, and no free-text evaluator prose is forwarded that could not later be restricted.
- Every model call passes one audit hook that records role or conversation, endpoint and outcome, and no content.

## Not in this feature

Concurrent runs, pause and resume, hosted reasoning, and any planner, critic, lesson writer or scrubber that the evidence has not shown a job for.
