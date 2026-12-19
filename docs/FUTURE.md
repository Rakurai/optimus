# Future Work

Ideas and planned enhancements beyond the current implementation. Items are not committed to a timeline.

## Multi-branch experiment exploration

An experiment adds commits to one named branch, tip to tip. Future work:

- Each new hypothesis starts a branch from any prior try.
- Within a hypothesis branch, experiments remain linear.
- `max_active_branches` and `max_branch_depth` bound exploration.
- Cherry-pick combines ideas from separate branches. Conflicts abandon the combination (not agent-resolved).
- Experiment graph visualization showing branch structure, metric trajectories, and best tries per branch.

## Docker container isolation

v1 uses git worktrees for candidate isolation. For untrusted plugins or strict sandboxing:

- Policy declares `isolation: container`.
- Each experiment candidate runs in a Docker container instead of a worktree.
- Network access, filesystem mounts, and resource limits configurable per policy.

## Other coding-agent endpoints

Each iteration is one Claude Agent SDK conversation against the single endpoint the policy's `optimizer` settings name (`docs/architecture.md`, The Iteration). Future:

- A local-model endpoint reached through SDK-compatible deployment configuration.
- Thin adapter wrappers for Codex, VS Code, Cursor.
- Agent Skills wrapping CLI subcommands for use inside coding agents.

## In-process runner/evaluator interface

Runner and evaluator scripts are subprocess-only (two-script contract: `runner.py` + `evaluator.py`). Future:

- Python callable interface for faster iteration.
- Direct function call instead of subprocess invocation for both runner and evaluator.

## History compaction

A finished branch keeps every try. Squash integration of a branch into another is planned work. Future:

- Branch pruning for abandoned exploration paths.

## Staleness detection

Detect when cached evaluation results may be invalid:

- Track evaluator file hash and dataset hash per experiment.
- Flag experiments whose evaluator or dataset changed since evaluation.
- Recommend re-evaluation for stale experiments.

## Multi-provider and hosted endpoints

`clo optimize` reads one API-key environment variable and has no hosted configuration. Future:

- Bedrock, Vertex and token-authenticated credentials.
- Hosted configuration: a different release rule and audit sink behind the existing release and audit seams (ADR-0013).
- Endpoint selection per conversation role.

## `clo package` command

Packaging a plugin after optimization:

- Bundle optimized plugin files for deployment.
- Include benchmark summary and optimization metadata.
- Exclude traces and memory by default.

## Richer experiment history queries

Ideas from the original MCP server design that could enhance the history the opening turn carries:

- Semantic search over experiment history (embedding-based, not just keyword).
- Context-budgeted composite queries for assembling the opening turn's history projection.
- Successful patterns tracking (beyond lessons and failed directions).
- Branch-level summaries with metric trajectories and "still promising" assessment.

## Evaluator utilities

- A `per_field` breakdown convention in `EvaluationResult.details`, alongside the existing per-case breakdown, so the evaluation feedback can say which fields fail.
- A `clo.eval_utils` module shipping `flatten_json` (dot-notation flattening with array index alignment and case-insensitive matching) and `field_level_f1`, lowering the bar for structured-output evaluators.

## Lean mode

A policy toggle that stops the conversation reading surface contents and forces it to work from metrics and the evaluation feedback. Trades generality for a smaller token budget.

## Auto-generated skills

The conversation uses only the SDK's built-in file tools. Deriving tool or skill definitions from interview transcripts through a knowledge graph is a longer-term direction, related to the other coding-agent endpoints above.

## Additional platform adapters

- Container-based adapter for arbitrary runtimes.
- Adapters for specific plugin frameworks (node-graph media generators, agent-pipeline frameworks, etc.).
