# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI that autonomously optimizes LLM-based plugins by running a closed evaluation loop: **plan → propose → check → run → evaluate → commit**. Experiment history lives in structured git commits — there is no database.

## How it works

An optimization run creates a dedicated branch (`clo/experiments/{run-id}`) and iterates through a branching workflow per experiment:

1. **Experiment Planner** — proposes a hypothesis and target surfaces to change. Its recall is the `history_explorer` skill (full committed lineage) plus the previous iteration's terminal, threaded in as `IterationInput.prior_terminal` and rendered inline in its dynamic prompt — research context arrives through tools and the prompt, not a memory file (ADR-0008).
2. **Patch Proposer Role** — edits files directly in an isolated git worktree, then runs the Role's inline Check stage (framework-floor mechanical pre-check + adapter `proposer_precheck` + adapter `proposer_check`, the umbrella hook that typically wraps an adversarial critic LLM). Mechanical and critic objections share one bounded retry budget.
3. **Runner** — executes the plugin's runner, collects `RunnerOutput`.
4. **Result Router** — branches on whether the output is comparable.
5. **Success path** — plugin evaluator extracts metrics → success evaluator agent produces learnings.
6. **Failure path** — failure evaluator agent decides: `repair` (loop back to proposer with `FailureAnalysis` on the typed edge) or `revise` (commit as a negative result).
7. **Workflow yields a typed `IterationTerminal`** (`SuccessEvalOutput | FailureEvalOutput | AbandonSignal`) to the run loop, which builds an `ExperimentRecord`, commits it with the right `CLO-Outcome` trailer (or writes an abandoned envelope), and threads the terminal into the next iteration's `IterationInput.prior_terminal`. ADR-0010 covers this contract.

Every committed experiment carries structured `CLO-*` git trailers. Iterations that exhaust the proposer's Check budget, any role's schema-retry budget, or the repair cap end as **abandoned** marker commits — their bodies carry a typed discriminated-union envelope (fenced JSON) keyed on `reason`, alongside a `CLO-Abandoned: <reason>` trailer for cheap routing. The "best" experiment is derived from history at query time and ignores abandoned commits — no mutable promotion state.

Transient infrastructure failures (network, 5xx, auth, content-filter) are classified at the LLM boundary in `clo/llm.py:classified_run` and bounded with retry-with-backoff under `policy.stop_conditions.transient_retry_cap`. On burnout the chain halts with exit code 2 and structured stderr — distinct from an abandoned-iteration commit. `max_abandoned_iterations` therefore bounds genuine model-output quality failures only.

See [docs/architecture.md](docs/architecture.md) for diagrams and detailed layer descriptions.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git
- A model endpoint for `clo optimize`'s experimenter conversation: an Anthropic-compatible API reachable with the credential in the environment variable named by `optimizer.api_key_env` (default `ANTHROPIC_API_KEY`). See [Optimizer settings](#optimizer-settings).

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
  "name": "My Plugin",
  "runtime": { "type": "cli", "entrypoint": "python plugin/run.py" },
  "evaluation": { "evaluator": "clo/evaluator.py" },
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
  max_abandoned_iterations: 5
  proposer_check_retry_cap: 2
  repair_attempts_cap: 3
  transient_retry_cap: 3
```

### 3. Pre-flight and baseline

```bash
clo scaffold-check    # adapter-driven static check: manifest, surface, evaluator, secrets
clo evaluate          # run evaluator against current plugin state
```

### 4. Optimize

```bash
clo optimize          # run the optimization loop
```

### 5. Apply the best result

```bash
clo status            # see best experiment and metrics
clo apply             # install the best experiment's surface, only if it strictly beats the baseline
```

## Optimizer settings

`clo optimize` runs each iteration as one conversation with a model, which edits the candidate worktree with file tools. The `optimizer` section of `clo/policy.yaml` selects the endpoint and bounds each turn. Every key is optional:

```yaml
optimizer:
  base_url: null              # endpoint URL; falls back to ANTHROPIC_BASE_URL, then the provider default
  model: null                 # model name; null leaves the choice to the endpoint's default
  api_key_env: ANTHROPIC_API_KEY
  config_dir: null            # parent for each conversation's scratch directory; null uses the system temp dir
  endpoint_name: default      # label written to the audit log
  hosted: false
  turn_max_turns: 30
  turn_deadline_seconds: 900
```

- **Credential.** Export the variable named by `api_key_env` before running `clo optimize`. If it is unset or empty the command fails with `ENDPOINT_UNCONFIGURED` before any iteration starts. The key reaches only the conversation's child process; it is never written to the audit log or to a commit.
- **Hosted configuration.** `hosted: true` is not supported in this release; `clo optimize` refuses it with `ENDPOINT_UNSUPPORTED`. Leave it `false`.
- **Turn bounds.** `turn_max_turns` caps the model's agentic steps within one turn (default 30). `turn_deadline_seconds` (default 900) is enforced: a turn that has not ended when it elapses is cut off, its CLI child is ended and the run halts with the halt kind `deadline_exceeded`. Both must be positive integers.
- **Scratch configuration.** Each conversation gets a fresh scratch configuration directory (under `config_dir` when set) that is removed when the conversation closes, so nothing from your own Claude configuration leaks in.
- **What the conversation can touch.** The model reads and searches files only inside the candidate worktree, and writes only inside the declared surface, narrowed by `surface_constraints` when the policy sets it. It has no shell or network tool, and it loads no settings, hooks, skills or MCP servers from the plugin or the environment. A call outside these limits is refused and returns to the model as a tool error; a refusal does not count against `proposer_check_retry_cap`. The diff check after each turn is the backstop: a change outside the permitted surface is rejected whatever the tools allowed. One gap remains: `Glob` can list the names, never the contents, of paths outside the worktree.

### The audit log

Each run appends one JSON line per model call (one conversation turn) to `clo/output/<run-id>/audit.jsonl`:

| Field | Meaning |
|-------|---------|
| `run_id` | the run |
| `experiment_id` | the iteration's experiment |
| `role` | `experimenter` |
| `endpoint` | the `endpoint_name` setting |
| `outcome` | `completed`, `failed` or `cancelled` |
| `duration_seconds` | wall-clock time of the call |

The log holds identifiers, outcome and timing only, never prompt, response or file content. It lives under `clo/output/`, which is never committed.

### Ending a run from the conversation

- **`agent_stop`.** When the model replies that no further change is worth trying, the run ends cleanly with stop reason `agent_stop`. That iteration records nothing and does not count as abandoned.
- **A turn that ends badly.** A turn ends in one of two ways other than a valid reply. A **halt** stops the run with exit code 2 and error code `conversation_halt`; the JSON error's `details.halt_kind` and the text message name the kind: `api_error` (the model call failed after the CLI's own retries), `authentication_failed`, `deadline_exceeded` (the turn outlived `turn_deadline_seconds`), `interrupted_stream` (the response stream was cut) or `unclassified` (an ending that is not understood). A halt records nothing for that iteration and does not consume a `max_abandoned_iterations` slot; continue with `clo optimize --run-id <id>`. An **abandon** records a marker commit and consumes a slot: `proposer_malformed` (the proposal turn, a Check turn or a repair turn ended at the turn limit or returned a reply that fails validation or is empty), `lesson_malformed` (the same for the evaluation turn that writes the lesson), `proposer_check_burnout` (the proposer's Check retries ran out) and `repair_burnout` (the repair cap was reached). An interrupt (Ctrl-C) exits 130, records nothing and frees the slot.

## CLI reference

| Command | Purpose |
|---------|---------|
| `clo init` | Add `clo/` metadata to an **existing** plugin repo |
| `clo scaffold` | Generate a **new** complete example plugin (code + `clo/` metadata) from scratch |
| `clo scaffold-check` | Static plugin-scaffold check: manifest, surface, evaluator, secrets |
| `clo evaluate` | Run evaluator against current plugin state |
| `clo optimize` | Run the optimization loop. Refuses to start while the surface has uncommitted changes (`DIRTY_SURFACE`). `--run-id <id>` names or continues a run; `--from <rev>` starts a new run from the surface at that revision (default `HEAD`); `--policy <file>` starts a new run under that policy file instead of `clo/policy.yaml`. `--from` and `--policy` on an existing run id fail with `RUN_EXISTS` |
| `clo apply` | Install the best experiment's surface into the working tree when it strictly improves on the baseline; otherwise report that nothing improved and change nothing. Refuses a run branch that has no baseline record |
| `clo status` | Current run state, best metrics, experiment count |
| `clo history` | List all experiments on a run's branch; `--run <id>` selects a run (default: the latest), including one still in progress |
| `clo show` | Full details + diff for one experiment; `--run <id>` selects the run (default: the latest). An unknown run is `RUN_NOT_FOUND` |

All commands support `--output json`. Exit 0 = success with bare typed JSON on stdout; non-zero exit = `CLIError` JSON on stderr; exit code 2 is reserved for halts. See [docs/architecture.md](docs/architecture.md) for the full contract.

## Development

```bash
uv sync --dev                                    # install in editable mode
make setup                                       # install and enable the pre-commit hook
make check                                       # lint + types + tests
uv run pytest                                    # run tests (no LLM calls)
uv run ruff check src/ tests/ examples/          # lint
```

### Test layers

- **Unit tests** — deterministic logic, no LLM, no subprocess. Run in CI.
- **Integration tests** — full loop with mocked agents, real git, real adapter.
- **Smoke tests** (`pytest -m smoke`) — real LLM calls, not run in CI.

## Project structure

```
src/clo/
├── cli/          # Typer commands
├── core/         # Outer loop, git ops, role loop, proposer Role + Check, abandon envelope codec
├── workflow/     # Agent Framework graph (executors + edges)
├── agents/       # Non-Role agent factory (proposer_critic) + per-role dynamic-prompt builders + context providers
├── skills/       # Agent tools (history, surface read/write, patch validation, diff reading)
├── adapters/     # PlatformAdapter protocol + BasePlatformAdapter (abstract) + CLISubprocessAdapter (built-in) + registry
├── models/       # Pydantic v2 data models (incl. abandon-envelope discriminated union)
├── prompts/      # Externalized system + per-role user prompt templates
├── role_runner.py # RoleRunner / SkillSpec seam + DefaultRoleRunner (owns schema retry)
├── llm.py        # Azure OpenAI client + classified_run / TransientCallError / StructuredOutputError
└── messages.py   # Workflow message dataclasses (typed edges) + IterationContext state bag
```

## Documentation

- [Intent](docs/intent.md) — who `clo` is for and what it guarantees
- [Architecture](docs/architecture.md) — system diagrams, layer responsibilities, data flow
- [Glossary](docs/GLOSSARY.md) — canonical terms
- [Code standards](docs/CODE_STANDARDS.md) and [test standards](docs/TEST_STANDARDS.md) — engineering conventions
- [Future work](docs/FUTURE.md) — planned enhancements beyond v1
- [ADRs](docs/adr/) — architecture decision records
- [Workflow primer](docs/agents/workflow.md) — branch, planning and validation choices for agent-driven delivery

## Example plugin

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, evaluator, and plugin code.
