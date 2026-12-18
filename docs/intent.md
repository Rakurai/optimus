# Project intent

`clo` improves an LLM-based plugin toward a measurable goal without a human in the loop for each change. Its defining behavior is a closed experiment loop: propose a change to the plugin, run it, evaluate the result against the goal metric, and retain the measurement. The engineer, not the loop, chooses which experiment to apply. Every completed measurement is recorded in Git.

## Users and representative use

The users are engineers who own an LLM-based plugin (a prompt-and-config pipeline such as an invoice extractor, an agent pipeline, or a media-generation workflow) and have a way to score its output. They declare which files an agent may change (the optimization surface), supply a runner that executes the plugin and an evaluator that scores it, and start an optimization run. They return to a branch of committed experiments, each with its hypothesis, metric movement and lesson, and apply the best result to their plugin.

## Outcome

A run produces a reviewable, resumable lineage of experiments on a dedicated branch. Each iteration ends in exactly one of two recorded outcomes: measured (the iteration was evaluated with a usable primary score, with its metrics and lesson recorded, whether or not the metric improved) or abandoned (the conversation could not produce an acceptable candidate and the iteration is marked, not counted against the iteration budget). A halt or an interruption is not an outcome: it commits nothing for the iteration in flight. Only completed work is preserved, so the engineer can stop at any point without losing it, and the best experiment is derived from history at read time. Whether a measurement is eligible is decided before scores are compared, and `clo apply` leaves the final choice to the engineer.

## Boundaries

- Agents may change only files declared in the optimization surface. This boundary holds regardless of adapter.
- The plugin owner owns the goal: evaluation is expressed in the plugin's business metric, not code aesthetics.
- `clo` is a single-branch, sequential optimizer. It holds no memory beyond Git history and the previous iteration's outcome.
- Platform-specific plugin execution belongs to adapters. The framework supplies primitives and leaves policy to adapters.
- Cost and token-budget enforcement are outside the framework.

## Direction and open questions

Optimus is intended as the executor primitive of a larger system: a meta-layer would choose which research directions to run across branches, and a knowledge graph would carry transferable understanding between problems. That direction is working material, not an approved design. The open questions, ranked by definition risk, are in the meta-layer discussion draft. Whether and when the meta-layer becomes a feature is a project-planning decision.

The Claude Agent SDK is the sole agent runtime: each iteration is one conversation that the run loop drives, and the loop alone decides what is recorded (`docs/architecture.md`, ADR-0013). The direction for local and hosted models is SDK-compatible deployment configuration, with endpoint selection that follows the design's conversation and confidentiality boundaries; this release has one policy-configured endpoint and refuses hosted configuration. A local endpoint setting selects where requests go but cannot enforce the destination or the request count. A live conversation may carry context across edits and feedback, but every result the engineer relies on stays recoverable from Git after the session ends. Further agents, conversation lifetimes and tools are derived from the experiment workload and remain to be designed.

Settled direction for the experiment record: each completed experiment is one commit whose tree is the pre-run snapshot of the surface the platform measured, checked against the surface again at commit time, including additions and deletions. A later experiment starts from the measured parent, the most recent feasible measured experiment, else the baseline, and its measured score is that tree's. A comparable regression is carried forward; an infeasible result is not. The starting-tree choice is provisional until a real model shows how it recovers from a carried regression. The baseline measurement is recorded in Git. `clo apply` installs the best feasible comparable measured experiment only when it strictly improves on a feasible baseline under the configured objective, or whatever its score when the baseline is infeasible. Otherwise it reports that no experiment improved on the baseline and leaves the engineer's working tree untouched. A restart drops the interrupted attempt, which was never recorded, keeps every completed result, and begins the next attempt in a fresh conversation.

Unsettled for planning: the sequence of the next features and which adapters are first-class.
