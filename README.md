# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI that autonomously optimizes LLM-based plugins by running a closed evaluation loop: **propose → check → run → evaluate → commit**. Experiment history lives in structured git commits — there is no database.

## How it works

An optimization run creates a dedicated branch (`clo/experiments/{run-id}`) and records one experiment per iteration. Each iteration is one conversation with a model, which edits a candidate copy of the plugin (an isolated git worktree) with file tools:

1. **Propose** — the model reads the plugin's surface and the results of earlier experiments, edits the candidate, and replies with a hypothesis. It can instead reply that no further change is worth trying.
2. **Check** — `clo` checks the candidate's diff: first the framework's own checks (surface compliance, syntax), then the adapter's `check`. Objections go back to the model for another attempt, within a bounded retry budget.
3. **Run** — the adapter runs the candidate. Output that cannot be scored goes back to the model as a repair turn, within a bounded budget.
4. **Evaluate** — the adapter scores the run, and the model replies with a lesson.
5. **Commit** — `clo` commits the experiment with structured `CLO-*` git trailers.

Iterations that exhaust a retry budget or get a malformed reply end as **abandoned** marker commits, with a `CLO-Abandoned: <reason>` trailer. The "best" experiment is derived from history at query time and ignores abandoned commits — no mutable promotion state. Infrastructure failures end the run as a **halt** instead; see [Ending a run from the conversation](#ending-a-run-from-the-conversation).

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
- **Turn bounds.** `turn_max_turns` caps the model's steps within one turn (default 30). `turn_deadline_seconds` (default 900) is enforced: a turn that has not ended when it elapses is cut off, its CLI child is ended and the run halts with the halt kind `deadline_exceeded`. Both must be positive integers.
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
- **A turn that ends badly.** A turn ends in one of two ways other than a valid reply. A **halt** stops the run with exit code 2 and error code `conversation_halt`; the JSON error's `details.halt_kind` and the text message name the kind: `api_error` (the model call failed after the CLI's own retries), `authentication_failed`, `deadline_exceeded` (the turn outlived `turn_deadline_seconds`), `interrupted_stream` (the response stream was cut) or `unclassified` (an ending that is not understood). A halt records nothing for that iteration and does not consume a `max_abandoned_iterations` slot; continue with `clo optimize --run-id <id>`. An **abandon** records a marker commit and consumes a slot: `proposer_malformed` (the proposal turn, a Check turn or a repair turn ended at the turn limit or at the CLI's structured-output retry limit, or returned a reply that fails validation or is empty), `lesson_malformed` (the same for the evaluation turn that writes the lesson), `proposer_check_burnout` (the proposer's Check retries ran out) and `repair_burnout` (the repair cap was reached). An interrupt (Ctrl-C) exits 130, records nothing and frees the slot.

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

All commands support `--output json`. Exit 0 = success with bare typed JSON on stdout; non-zero exit = `CLIError` JSON on stderr.

### Exit codes of `clo optimize`

| Exit | Meaning |
|------|---------|
| 0 | The run ended: a stop condition was met, the model chose to stop, or the run stopped early with the reason in `stop_reason` |
| 1 | The command refused to start (for example `DIRTY_SURFACE`, `RUN_EXISTS` or `ENDPOINT_UNCONFIGURED`); nothing was measured or recorded |
| 2 | A halt: the run stopped on an infrastructure failure, with no experiment recorded for that iteration. Continue with `--run-id` |
| 130 | Interrupted with Ctrl-C; nothing recorded for the iteration in progress |

See [Ending a run from the conversation](#ending-a-run-from-the-conversation) for halts and abandons, and [CLI Run Outcomes](docs/architecture.md#cli-run-outcomes) for the full table.

## Writing an adapter

An adapter connects `clo` to a platform: it runs the plugin, scores a run, and can object to a candidate diff. The adapter contract is the `PlatformAdapter` protocol. Subclass `BasePlatformAdapter` for defaults of the optional members, name the class in `manifest.platform`, and let `clo` load it through the registry. The members, their meaning and what the loop does with each result are in [Adapters](docs/architecture.md#adapters). The built-in `CLISubprocessAdapter` serves plugins with a `clo/runner.py` and a `clo/evaluator.py`.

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
- **Integration tests** — full loop against a stub model endpoint, real git, real adapter.
- **Smoke tests** (`pytest -m smoke`) — real LLM calls, not run in CI.

## Project structure

```
src/clo/
├── cli/          # Typer commands
├── core/         # Run loop, iteration and conversation, Check stage, endpoint, release and audit seams, git ops, abandon envelope codec
├── adapters/     # PlatformAdapter protocol + BasePlatformAdapter (abstract) + CLISubprocessAdapter (built-in) + registry
├── models/       # Pydantic v2 data models (incl. abandon-envelope discriminated union)
├── prompts/      # Externalized prompt templates for the conversation's turns
└── messages.py   # Iteration input, terminal types and the observer seam
```

## Documentation

- [Intent](docs/intent.md) — who `clo` is for and what it guarantees
- [Architecture](docs/architecture.md) — system diagrams, layer responsibilities, data flow
- [Glossary](docs/GLOSSARY.md) — canonical terms
- [Code standards](docs/CODE_STANDARDS.md) and [test standards](docs/TEST_STANDARDS.md) — engineering conventions
- [Future work](docs/FUTURE.md) — deferred capabilities, not commitments
- [ADRs](docs/adr/) — architecture decision records, which preserve rationale and history
- [Feature stories](docs/stories/) — each delivered feature's outcome, acceptance criteria and archived slice plan
- Background, not canonical: [best practices](docs/best-practices/), [meta-layer discussions](docs/discussions/) and the [hackathon comparison](docs/hackathon.md)
- [Delivery primer](docs/agents/workflow.md) — branch, planning and validation choices for delivery

## Example plugin

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, evaluator, and plugin code.
