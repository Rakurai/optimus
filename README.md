# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI tool that autonomously optimizes LLM-based plugins by running a closed evaluation loop: **evaluate baseline → analyze failures → hypothesize improvements → patch code → validate → commit**. Experiment history is stored as structured git commits — there is no database.

## How it works

An optimization run creates a dedicated branch (`clo/experiments/{run-id}`) and iterates through a branching workflow per experiment:

1. **Experiment Planner** — proposes a hypothesis and target surfaces to change
2. **Patch Proposer** — edits files directly in an isolated git worktree, validated by an adversarial agent
3. **Runner** — executes the plugin’s runner script, collects `RunnerOutput`
4. **Result Router** — branches on whether the output is comparable
5. **Success path** — plugin evaluator extracts metrics → success evaluator agent produces learnings → commit
6. **Failure path** — failure evaluator agent decides: repair (loop back to proposer) or revise (commit as negative result)
7. **Memory Summarizer** — extracts lessons for future iterations on all outcomes

Every evaluated experiment is committed with structured `CLO-*` git trailers. The "best" experiment is derived from history at query time — no mutable state.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for diagrams and detailed layer descriptions.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git
- Azure OpenAI endpoint (via `AZURE_AI_PROJECT_ENDPOINT` + `az login`)

## Installation

```bash
git clone <repo-url>
cd optimus
uv sync --dev
```

## Quick start

### 1. Initialize a plugin

```bash
clo init --runtime cli
```

This creates a `clo/` directory in your plugin repo with `manifest.json`, `policy.yaml`, and an evaluator template.

### 2. Configure your plugin

Edit `clo/manifest.json` to declare your optimization surface — the files the optimizer is allowed to change:

```json
{
  "id": "my-plugin",
  "runtime": { "type": "cli", "entrypoint": "python plugin/run.py" },
  "surface": [
    { "id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md" },
    { "id": "config.runtime", "kind": "json_config", "path": "plugin/config/runtime.json" }
  ]
}
```

Edit `clo/policy.yaml` to set your optimization objective:

```yaml
objective:
  primary_metric: field_f1
  direction: maximize
stop_conditions:
  max_iterations: 20
```

### 3. Validate and baseline

```bash
clo validate          # check manifest, surface, evaluator, secrets
clo evaluate          # run evaluator against current plugin state
```

### 4. Optimize

```bash
clo optimize          # run the optimization loop
```

### 5. Apply the best result

```bash
clo status            # see best experiment and metrics
clo apply             # cherry-pick best experiment's changes to your working tree
```

## CLI reference

| Command | Purpose |
|---------|---------|
| `clo init` | Initialize `clo/` directory for an existing plugin |
| `clo scaffold` | Scaffold a complete example plugin with `clo/` metadata |
| `clo validate` | Pre-flight checks: manifest, surface, evaluator, secrets |
| `clo evaluate` | Run evaluator against current plugin state |
| `clo optimize` | Run the optimization loop |
| `clo apply` | Apply best experiment's changes to working tree |
| `clo status` | Current run state, best metrics, experiment count |
| `clo history` | List all experiments on a run's branch |
| `clo show` | Full details + diff for one experiment |
| `clo lessons` | Display accumulated lessons and failed directions |

All commands support `--output json`.

## Development

```bash
uv sync --dev                                    # install in editable mode
make check                                       # lint + test (single command)
uv run pytest                                    # run tests (no LLM calls)
uv run ruff check src/ tests/ examples/          # lint
uv run ruff format --check src/ tests/ examples/ # format check
```

### Test layers

- **Unit tests** — deterministic logic, no LLM, no subprocess. Run in CI.
- **Integration tests** — full loop with mocked agents, real git, real adapter.
- **Smoke tests** (`pytest -m smoke`) — real LLM calls, not run in CI.

## Project structure

```
src/clo/
├── cli/          # Typer commands
├── core/         # Outer loop, git ops, validation, secrets
├── workflow/     # Agent Framework graph (executors + messages)
├── agents/       # LLM agent setup (system prompts + skill wiring)
├── skills/       # Agent tools (history, file read/write, validation)
├── adapters/     # PlatformAdapter protocol + generic adapter + registry
├── models/       # Pydantic v2 data models
└── llm.py        # Azure OpenAI client + cost tracking
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md) — system diagrams, layer responsibilities, data flow
- [Future work](docs/FUTURE.md) — planned enhancements beyond v1
- [ADRs](docs/adr/) — architecture decision records
- [Best practices](docs/best-practices/) — coding conventions

## Example plugin

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, evaluator, and plugin code.
