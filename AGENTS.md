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

`src/clo/core/run_loop.py:optimize()` drives the main loop. Each iteration follows a branching workflow:

1. **Experiment Planner** proposes a hypothesis + target surfaces (runs at iteration start)
2. **Patch Proposer** edits files directly in an isolated git worktree (`.clo-worktrees/`)
3. **Validator** runs a mechanical pre-check (surface compliance, syntax) then an adversarial LLM agent with severity rubric
4. **Runner** executes the plugin via `adapter.run()`, produces `RunnerOutput`
5. **Result Router** calls `adapter.has_comparable_output()` to branch:
   - **Success path** → plugin evaluator (`adapter.evaluate()`) → **Success Evaluator** agent → commit with `CLO-Outcome: success`
   - **Failure path** → **Failure Evaluator** agent decides:
     - `repair` → back to proposer (≤3 attempts, same worktree)
     - `revise` → commit as negative result with `CLO-Outcome: revise`
6. **Memory Summarizer** runs after commit on all outcomes (success/revise/abandoned), with outcome-specific context providers

Iterations that burn out on validator retries or repair attempts emit `Abandoned` marker commits (with `CLO-Abandoned: <reason>` trailer) and do not consume `max_iterations` slots.

The pipeline is modeled as an async workflow graph in `src/clo/workflow/` using Microsoft Agent Framework (`@executor` + `WorkflowBuilder`). Executors construct real LLM agents via `agents/factory.py:create_agent()`, with dynamic per-iteration context injected through `IterationContextProvider` (a `ContextProvider` subclass). Platform adapters contribute prompt addenda and per-role context providers via the `PlatformAdapter` protocol.

### Key design decisions

- **Git as state**: experiment history is reconstructed from commit messages via `get_experiment_log()` → `parse_commit_message()` in `git_ops.py`. No mutable promotion state — `derive_best_experiment()` queries history at read time.
- **`outcome: Literal["success", "revise", "abandoned"]`** on `ExperimentRecord`. Commits use `CLO-Outcome` trailers. Abandoned iterations also carry `CLO-Abandoned: <reason>`.
- **Surface boundary enforcement**: `Policy.surface_constraints` + `Manifest.surface` define which files agents may read/write. The validator and skills both enforce this.
- **Single agent factory**: `agents/factory.py:create_agent()` is the single entry point for agent construction. Each agent module (`failure_analyst.py`, `failure_evaluator.py`, `success_evaluator.py`, `experiment_planner.py`, `patch_proposer.py`, `validator.py`, `memory_summarizer.py`) is a thin wrapper that passes its name, system prompt, and optional `ContextProvider` instances. Tests mock at the LLM boundary (`clo.llm.get_openai_client`) and never make LLM calls.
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
│   ├── runner.py        # executes the plugin, emits RunnerOutput
│   ├── evaluator.py     # reads traces, emits EvaluationResult
│   └── memory/          # lessons.md, failed_directions.md
└── plugin/              # the actual plugin code
```

## Conventions

- Python 3.12+, Ruff lint/format, line-length 100.
- `surface_constraints` in Policy is `SurfaceConstraints` — with `allowed_ids` and `allowed_kinds`. The old `constraints` field is deprecated and ignored.
- Tests use `tests/conftest.py` fixtures for manifest/policy data. E2E tests use `examples/invoice-extractor/` as a real plugin.
- Tests never make LLM calls. Tests mock at `clo.llm.get_openai_client` (ADR-0003).
- Memory files are committed to the experiment branch, not the working tree.

## Further reading

- [Architecture & diagrams](docs/ARCHITECTURE.md)
- [Future work](docs/FUTURE.md)
- [ADRs](docs/adr/)
- [Best practices](docs/best-practices/)
