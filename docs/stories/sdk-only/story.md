# Show what the SDK experiment actually measured

**In progress · [#99](https://github.com/Rakurai/optimus/issues/99)** · [Agreement](../../../plans/sdk-only/spec.md) · [Slice plan](../../../plans/sdk-only/plan.md)

As an engineer returning to a run in a fresh clone, I want to see the change the agent tried, the revision it started from, both sets of measurements and the evidence it left. I can then choose which result to use, even when the next experiment took a different path.

Suppose A met my constraints. B was measured but missed a constraint. C used A as its starting point. History should still show A, B and C in order. Opening C should show exactly what changed from A. Opening B should still explain what was measured and why it was ineligible. A usable measurement can be worse than the previous one. Only I decide which result to carry forward.

As a platform author, I want one set of instructions for giving a Claude Agent SDK conversation guidance, checking its edits and evaluating a candidate. A rejected edit should cost no platform run. If a run needs repair, I want to trace each attempt to its own outputs and see which attempt supplied the result.

Optimus owns enforcement, evidence and automatic comparisons. An agent can explain its hypothesis or lesson. When something fails, the record must distinguish what happened without inventing an explanation or exposing private diagnostics. Existing histories must remain readable.

As an operator, I need to keep private workflow inputs available for execution and review. I want the editing conversation to receive only the files and feedback the platform approved for that purpose, including after I resume a run.

## Feedback decision

Keep one Claude Agent SDK conversation. Optimus directs Check, execution, evaluation and feedback. In the [offline comparison](https://github.com/Rakurai/optimus/issues/100), letting the model call a feedback tool saved requests on corrections and repairs. It added timer, cancellation and duplicate-call handling. Both approaches still needed independent checks of the measured files and the reply. A stream can end with SDK success and no usable reply.
