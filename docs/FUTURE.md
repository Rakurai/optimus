# Future Work

Ideas and planned enhancements beyond the current implementation. Items are not committed to a timeline.

## Multi-branch experiment exploration

Currently each optimization run uses a single linear branch. Future work:

- Each new hypothesis creates a branch from any prior experiment state.
- Within a hypothesis branch, experiments remain linear.
- `max_active_branches` and `max_branch_depth` bound exploration.
- Cherry-pick combines ideas from separate branches. Conflicts abandon the combination (not agent-resolved).
- Experiment graph visualization showing branch structure, metric trajectories, and best experiments per branch.

## Docker container isolation

v1 uses git worktrees for candidate isolation. For untrusted plugins or strict sandboxing:

- Policy declares `isolation: container`.
- Each experiment candidate runs in a Docker container instead of a worktree.
- Network access, filesystem mounts, and resource limits configurable per policy.

## Coding-agent role runners

The `RoleRunner` seam (ADR-0006) ships in `src/clo/role_runner.py`; `DefaultRoleRunner` wraps `agent_framework.Agent` and is the default for every Role. Pending integrations layered on top of the seam:

- `ClaudeCLIRoleRunner` — shells out to `claude -p`, declares `claude-code:*` harness aliases as supported, bridges Shape-1 `SkillSpec` callables as harness tools.
- `OllamaRoleRunner` — local-model runner mapping `instructions` / `dynamic_prompt` to `messages[system]` / `messages[user]`.
- Thin adapter wrappers for Codex, VS Code, Cursor.
- Agent Skills wrapping CLI subcommands for use inside coding agents.

## In-process runner/evaluator interface

Runner and evaluator scripts are subprocess-only (two-script contract: `runner.py` + `evaluator.py`). Future:

- Python callable interface for faster iteration.
- Direct function call instead of subprocess invocation for both runner and evaluator.

## History compaction

Experiment lineage is append-only on the experiment branch. Future:

- Commit squashing on experiment branches.
- Branch pruning for abandoned exploration paths.

## Staleness detection

Detect when cached evaluation results may be invalid:

- Track evaluator file hash and dataset hash per experiment.
- Flag experiments whose evaluator or dataset changed since evaluation.
- Recommend re-evaluation for stale experiments.

## Multi-provider LLM support

v1 uses Azure OpenAI exclusively. Future:

- Support for other LLM providers (OpenAI direct, Anthropic, local models).
- Provider-agnostic client interface in `llm.py`.

## `clo package` command

Packaging a plugin after optimization:

- Bundle optimized plugin files for deployment.
- Include benchmark summary and optimization metadata.
- Exclude traces and memory by default.

## Richer experiment history queries

Ideas from the original MCP server design that could enhance skills:

- Semantic search over experiment history (embedding-based, not just keyword).
- Context-budgeted composite queries for planner context assembly.
- Successful patterns tracking (beyond lessons and failed directions).
- Branch-level summaries with metric trajectories and "still promising" assessment.

## Evaluator utilities

- A `per_field` breakdown convention in `EvaluationResult.details`, alongside the existing per-case breakdown, so the failure evaluator can reason about which fields fail.
- A `clo.eval_utils` module shipping `flatten_json` (dot-notation flattening with array index alignment and case-insensitive matching) and `field_level_f1`, lowering the bar for structured-output evaluators.

## Lean mode

A policy toggle that stops agents reading surface contents and forces them to work from metrics and the failure diagnosis. Trades generality for a smaller token budget.

## Auto-generated skills

Skills are hand-written factories closing over iteration context. Deriving skill definitions from interview transcripts through a knowledge graph is a longer-term direction, related to the coding-agent role runners above.

## Additional platform adapters

- Microsoft Agent Framework native adapter.
- Container-based adapter for arbitrary runtimes.
- Adapters for specific plugin frameworks (node-graph media generators, agent-pipeline frameworks, etc.).
