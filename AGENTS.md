# AGENTS.md

Agent-facing entry point for this repository. Works with any coding agent (Claude, Copilot, Codex, Cursor, etc.).

## What This Is

`clo` (Closed-Loop Plugin Optimizer) — a CLI that autonomously optimizes LLM-based plugins via a closed experiment loop. Git commits are the only state store.

## Commands

```bash
uv sync --dev                                # install (editable)
make check                                   # lint + test (single validation command)
uv run pytest                                # tests only (no LLM calls)
uv run pytest -m smoke                       # real LLM calls, not run in CI
uv run ruff check src/ tests/ examples/      # lint only
uv run clo --help                            # CLI entry point
```

## Architecture

Full diagrams and data flow: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Optimization loop

`src/clo/core/run_loop.py:optimize()` drives the main loop. Each iteration:

1. **Failure Analyst** agent examines the last evaluation
2. **Experiment Planner** proposes a hypothesis + target surfaces
3. **Patch Proposer** writes code changes in an isolated git worktree (`.clo-worktrees/`)
4. **Validator** checks surface compliance + syntax before evaluation
5. **CLIProcessAdapter** runs the plugin's evaluator subprocess, parses metrics
6. **Memory Summarizer** writes lessons/failed directions for future iterations

The same pipeline is modeled as an async workflow graph in `src/clo/workflow/` using Microsoft Agent Framework (`@executor` + `WorkflowBuilder`). Executors construct real LLM agents via `agents/factory.py:create_agent()`, with dynamic per-iteration context injected through `IterationContextProvider` (a `ContextProvider` subclass).

### Key design decisions

- **Git as state**: experiment history is reconstructed from commit messages via `get_experiment_log()` → `parse_commit_message()` in `git_ops.py`. No mutable promotion state — `derive_best_experiment()` queries history at read time.
- **`passed: bool`** on `ExperimentRecord`, not an enum. Commits use `CLO-Passed: true/false` trailers.
- **Surface boundary enforcement**: `Policy.surface_constraints` + `Manifest.surface` define which files agents may read/write. The validator and skills both enforce this.
- **Single agent factory**: `agents/factory.py:create_agent()` is the single entry point for agent construction. Each agent module (`failure_analyst.py`, `experiment_planner.py`, `patch_proposer.py`) is a thin wrapper that passes its name, system prompt, and optional `ContextProvider` instances. Tests mock at the LLM boundary (`clo.llm.get_openai_client`) and never make LLM calls.
- **Externalized prompts**: system prompts live in `src/clo/prompts/*.md`, loaded via `importlib.resources`. Dynamic per-iteration context (metrics, history, surface descriptions) is injected via `IterationContextProvider` using `str.format_map()` on `*_user.md` templates.
- **Skills** (`src/clo/skills/`) use `agent_framework.Skill` + `@skill.script()`. They provide structured tool access (history, memory, file read/write, validation) to agents via `SkillsProvider`.

### Layer boundaries (enforced by `tests/test_layer_boundaries.py`)

| Layer | May import from | Must NOT import from |
|-------|----------------|---------------------|
| `models/` | stdlib, third-party only | any `clo.*` |
| `core/` | `models/`, `workflow/` | `agents/`, `skills/`, `cli/` |
| `adapters/` | `models/` | `agents/`, `skills/`, `workflow/`, `cli/` |
| `skills/` | `models/`, `core/` | `agents/`, `workflow/`, `cli/` |
| `agents/` | `models/`, `core/`, `skills/`, `llm` | `workflow/`, `cli/` |
| `workflow/` | everything except `cli/` | `cli/` |
| `cli/` | anything | — |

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
- Tests never make LLM calls. Tests mock at `clo.llm.get_openai_client` (ADR-0003).
- Memory files are committed to the experiment branch, not the working tree.

## Further reading

- [Architecture & diagrams](docs/ARCHITECTURE.md)
- [Future work](docs/FUTURE.md)
- [ADRs](docs/adr/)
- [Best practices](docs/best-practices/)
