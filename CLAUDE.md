# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

`clo` (Closed-Loop Plugin Optimizer) is a CLI tool that autonomously optimizes LLM-based plugins by running an experiment loop: evaluate baseline → analyze failures → hypothesize improvements → patch code → validate → commit. Experiment history is stored as structured git commits (with `CLO-*` trailers) on dedicated branches (`clo/experiments/{run-id}`) — there is no database.

## Commands

```bash
uv sync --dev                                # install (editable)
uv run pytest                                # run tests (fast, no LLM calls)
uv run pytest tests/test_run_loop.py::TestOptimizeLoop::test_full_loop_with_mock_agents
uv run pytest -m smoke                       # real LLM calls, not run in CI
uv run ruff check src/ tests/ examples/      # lint
uv run ruff format --check src/ tests/ examples/
uv run clo --help                            # CLI entry point
```

## Architecture

### Optimization loop

`src/clo/core/run_loop.py:optimize()` drives the main loop. Each iteration:

1. **Failure Analyst** agent examines the last evaluation
2. **Experiment Planner** proposes a hypothesis + target surfaces
3. **Patch Proposer** writes code changes in an isolated git worktree (`.clo-worktrees/`)
4. **Validator** checks surface compliance + syntax before evaluation
5. **CLIProcessAdapter** runs the plugin's evaluator subprocess, parses metrics
6. **Memory Summarizer** writes lessons/failed directions for future iterations

The same pipeline is also modeled as an async workflow graph in `src/clo/workflow/` using Microsoft Agent Framework (`@executor` + `WorkflowBuilder`). Currently the workflow executors wire mock agents; real LLM agents are constructed in each agent module's `create_*_agent()` function.

### Key design decisions

- **Git as state**: experiment history is reconstructed from commit messages via `get_experiment_log()` → `parse_commit_message()` in `git_ops.py`. No mutable promotion state — `derive_best_experiment()` queries history at read time.
- **`passed: bool`** on `ExperimentRecord`, not an enum. Commits use `CLO-Passed: true/false` trailers.
- **Surface boundary enforcement**: `Policy.surface_constraints` + `Manifest.surface` define which files agents may read/write. The validator and skills both enforce this.
- **Dual agent API**: each agent module has `create_*_agent(deployment)` (real Azure OpenAI with Skills) and `mock_*()` (deterministic, used in tests and the current run loop). Tests never make LLM calls.
- **Skills** (`src/clo/skills/`) use `agent_framework.Skill` + `@skill.script()`. They provide structured tool access (history, memory, file read/write, validation) to agents via `SkillsProvider`.

### Layer boundaries

- **Models** (`src/clo/models/`) — Pydantic v2. `Manifest` describes the plugin; `Policy` defines objective/constraints/stop conditions.
- **Core** (`src/clo/core/`) — git operations, worktree isolation, validation, memory persistence, secrets. No LLM dependency.
- **Agents** (`src/clo/agents/`) — LLM call wrappers. Each has a system prompt, skills wiring, and a mock function.
- **Skills** (`src/clo/skills/`) — tool implementations agents use. Pure functions over git history and the filesystem.
- **Workflow** (`src/clo/workflow/`) — Agent Framework graph: `WorkflowBuilder` + `@executor` nodes + dataclass messages.
- **Adapters** (`src/clo/adapters/`) — `RuntimeAdapter` protocol abstracts plugin execution. Only `CLIProcessAdapter` (subprocess) exists.
- **CLI** (`src/clo/cli/`) — Typer commands, thin wrappers. All support `--output json`.
- **LLM** (`src/clo/llm.py`) — Azure OpenAI client via `DefaultAzureCredential` + `AZURE_AI_PROJECT_ENDPOINT`. `one_shot_structured_call()` for single LLM calls (memory summarizer). `CostTracker` for budget enforcement.

### Plugin directory layout

```
plugin-root/
├── clo/
│   ├── manifest.json    # Manifest schema
│   ├── policy.yaml      # Policy schema
│   ├── evaluator.py     # evaluation script
│   └── memory/          # lessons.md, failed_directions.md
└── plugin/              # the actual plugin code
```

## Conventions

- Python 3.12+, Ruff lint/format, line-length 100.
- `constraints` in Policy is `dict[str, float]` — keys are metric names, values are upper-bound thresholds.
- Tests use `tests/conftest.py` fixtures for manifest/policy data. E2E tests use `examples/invoice-extractor/` as a real plugin.
- Memory files are committed to the experiment branch, not the working tree. Check memory on the branch, not after checkout.
