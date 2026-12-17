# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI that autonomously optimizes LLM-based plugins by running a closed evaluation loop of propose, check, run, evaluate and commit. Experiment history lives in structured git commits, so there is no database.

## How it works

An optimization run creates a dedicated branch (`clo/experiments/{run-id}`) and records one experiment per iteration. Each iteration is one conversation with a model, which edits a candidate copy of the plugin (an isolated git worktree) with file tools.

1. **Propose.** The model reads the plugin's surface and the results of earlier experiments, edits the candidate and replies with a hypothesis. It can instead reply that no further change is worth trying.
2. **Check.** `clo` checks the candidate's diff, first with its own surface and syntax checks and then with the adapter's `check`. Objections go back to the model for another attempt within a bounded retry budget.
3. **Run.** The adapter runs the candidate. Output that cannot be scored goes back to the model as a repair turn within a bounded budget.
4. **Evaluate.** The adapter scores the run and the model replies with a lesson.
5. **Commit.** `clo` commits the experiment with structured `CLO-*` git trailers.

An iteration that exhausts a retry budget or gets an unusable reply is recorded as an abandoned marker commit and the run continues. An infrastructure failure instead stops the run as a halt and records nothing for that iteration. The best experiment is derived from history when you ask for it. Nothing marks it as promoted.

See [docs/architecture.md](docs/architecture.md) for diagrams and the full contract.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git
- A model endpoint for the experimenter conversation of `clo optimize`. It must be an Anthropic-compatible API reachable with the credential in the environment variable named by `optimizer.api_key_env` (default `ANTHROPIC_API_KEY`).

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

This creates a `clo/` directory in your plugin repo with `manifest.json`, `policy.yaml` and an evaluator template. Use `clo scaffold` instead to generate a complete new example plugin.

### 2. Configure your plugin

Edit `clo/manifest.json` to declare your optimization surface, which is the set of files the optimizer may change.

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

Edit `clo/policy.yaml` to set the objective and the bounds.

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
clo scaffold-check    # static check of manifest, surface, evaluator and secrets
clo evaluate          # run the evaluator against the current plugin state
```

### 4. Optimize

Commit your surface edits first. A run starts from committed files and refuses to start while the surface has uncommitted changes.

```bash
export ANTHROPIC_API_KEY=...    # or the variable named by optimizer.api_key_env
clo optimize
```

The run measures a baseline, then iterates until a stop condition is met, the model decides to stop or something interrupts it. `--from <rev>` starts a new run from the surface at another revision, and `--policy <file>` starts it under a different policy file. Both apply only to a new run.

### 5. Review and apply

```bash
clo status            # latest run and its best metrics
clo history           # every experiment on the run, abandoned markers included
clo show exp-002      # one experiment with its diff
clo apply             # install the best experiment's surface into your working tree
```

`clo apply` changes only the declared surface in your working tree and leaves committing to you.

## Comparing against the baseline

The baseline is measured before the first iteration and recorded as the first commit on the run branch. `clo apply` installs the best experiment only when it strictly beats that baseline under the objective's direction, with no tolerance. A tie or a regression changes nothing, exits 0 and says so (`applied: false` with `--output json`).

An experiment counts only if it is feasible, meaning every constraint the adapter reports for it passed. An infeasible experiment is recorded with its metrics but is never installed, never becomes the starting point for the next iteration and never counts toward a stop condition. When the baseline itself is infeasible, the best feasible experiment is installed whatever its score. The `detail` line of a no-improvement result names the infeasible experiments that were withheld.

A run branch from before baseline records existed cannot be applied or continued. Start a new run instead.

## Optimizer settings

The `optimizer` section of `clo/policy.yaml` selects the endpoint and bounds each turn. Every key is optional.

```yaml
optimizer:
  base_url: null              # endpoint URL, falls back to ANTHROPIC_BASE_URL, then the provider default
  model: null                 # model name, null leaves the choice to the endpoint's default
  api_key_env: ANTHROPIC_API_KEY
  config_dir: null            # parent for each conversation's scratch directory, null uses the system temp dir
  endpoint_name: default      # label written to the audit log
  hosted: false
  turn_max_turns: 30
  turn_deadline_seconds: 900
```

- **Credential.** Export the variable named by `api_key_env` before running `clo optimize`. If it is unset or empty the command refuses to start with `ENDPOINT_UNCONFIGURED`. The key reaches only the conversation's child process and is never written to the audit log or to a commit.
- **Hosted configuration.** `hosted: true` is not supported in this release and is refused with `ENDPOINT_UNSUPPORTED`. Leave it `false`.
- **Turn bounds.** `turn_max_turns` caps the model's steps within one turn. `turn_deadline_seconds` is a wall-clock limit, and a turn still running when it elapses is cut off and halts the run. Both must be positive integers.
- **Scratch configuration.** Each conversation gets a fresh configuration directory so nothing from your own Claude configuration leaks in. `clo` creates `config_dir` when it is missing and removes only the directory it made inside it when the conversation closes.
- **What the conversation can touch.** The model reads and searches files only inside the candidate worktree and writes only inside the effective surface, which is the manifest's surface narrowed by `surface_constraints` when the policy sets it. It has no shell or network tool and loads no settings, hooks, skills or MCP servers from the plugin or the environment. A call outside these limits is refused and returned to the model as a tool error, and it does not count against `proposer_check_retry_cap`. After each turn `clo` also checks the diff against the manifest's surface, so a change outside the manifest surface is rejected whatever the tools allowed. One gap remains. `Glob` can list the names, never the contents, of paths outside the worktree.

## Continuing and stopping

Every run has an id, which `clo optimize` generates when `--run-id` is not given. A run stopped by a halt or an interrupt continues from its last recorded experiment.

```bash
clo optimize --run-id run-20260511-143022
```

Pressing Ctrl-C discards the iteration in progress, records nothing for it and prints the exact command above with your run id filled in. An abandoned iteration is different. It is recorded, the run carries on, and it counts toward `max_abandoned_iterations`. Halts and interrupts never count toward it.

`clo optimize` ends with one of four typed exits.

- **0.** The run ended. A stop condition was met, the model chose to stop, or the run stopped early with the reason in `stop_reason`.
- **1.** The command refused to start, for example with `DIRTY_SURFACE`, `RUN_EXISTS`, `INVALID_REV` or `ENDPOINT_UNCONFIGURED`. Nothing was measured or recorded.
- **2.** A halt. The run stopped on an infrastructure failure such as a failed model call, a rejected credential or a turn that outlived its deadline. The error's `details.halt_kind` names the cause and nothing was recorded for that iteration.
- **130.** You interrupted the run.

With `--output json`, success is the bare result on stdout and any error is a JSON object with `code`, `message` and optional `details` on stderr. The [CLI Run Outcomes](docs/architecture.md#cli-run-outcomes) table is the full contract.

## Reading run outcomes

`clo history` and `clo show` read the latest run unless `--run <run-id>` names another, including one still in progress. An unknown run is `RUN_NOT_FOUND`. `clo status` reports the latest run.

An abandoned iteration shows the stage it stopped at, the reason, the measured parent that stays in effect and counts of attempts and objections. It never shows the rejected edit, objection text or model output. `clo show <experiment>` adds the diff for a completed experiment.

## The audit log

Each run appends one JSON line per conversation turn to `clo/output/<run-id>/audit.jsonl`. A turn is one message sent to the model and the model's reply, and it may involve several lower-level model requests and tool steps that the log does not record separately. A line holds the run and experiment identifiers, the role, the `endpoint_name` setting, the outcome (`completed`, `failed` or `cancelled`) and the duration in seconds. It never holds prompt, response or file content, and it records no token counts or cost. The file lives under `clo/output/`, which is never committed.

## Getting help

`clo --help` lists the commands and `clo <command> --help` shows the options of one command, for example `clo optimize --help`.

## Writing an adapter

An adapter connects `clo` to a platform. It runs the plugin, scores a run and can object to a candidate diff. The contract is the `PlatformAdapter` protocol. Subclass `BasePlatformAdapter` for defaults of the optional members, name the class in `manifest.platform` and let `clo` load it through the registry. The members and what the loop does with each result are in [Adapters](docs/architecture.md#adapters). The built-in `CLISubprocessAdapter` serves plugins with a `clo/runner.py` and a `clo/evaluator.py`.

## Development

```bash
make setup      # install in editable mode and enable the pre-commit hook
make check      # lint, types and offline tests
```

Unit and integration tests make no model calls and run in CI. Tests marked `smoke` (`uv run pytest -m smoke`) make real model calls and are never run in CI.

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

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, evaluator and plugin code.
