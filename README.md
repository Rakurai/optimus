# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI that autonomously optimizes LLM-based plugins by running a closed evaluation loop: **propose → check → run → evaluate → commit**. History lives in structured git commits on a branch you name — there is no database.

## How it works

`clo optimize --branch NAME` adds commits to an existing local branch. Each commit is one **try**. With `--instruction` the command makes one change. Without it, it runs an experiment: tries chained tip to tip until a stop condition in the policy is met. With `--instruction` and `--experiment`, the experiment's first try follows the instruction and the loop then continues. `clo` never switches a branch; you review the branch and integrate it with `clo integrate` or with Git. Each try is one conversation with a model, which edits a candidate copy of the plugin (an isolated git worktree at the branch tip) with file tools:

1. **Propose** — the model reads the plugin's surface and the latest recorded tries on the branch, edits the candidate, and replies with a hypothesis. In an experiment it can instead reply that no further change is worth trying.
2. **Check** — `clo` checks the candidate's diff: first the framework's own checks (surface compliance, syntax), then the adapter's `check`. Objections go back to the model for another attempt, within a bounded retry budget. In an experiment a candidate with no edits is also an objection. With an instruction it is not: an instruction can ask for no edit, and the try is a re-run that commits an unchanged tree with new output.
3. **Run** — the adapter runs the candidate. Only output the adapter reports as not comparable (a timeout or a nonzero exit, for example) goes back to the model as a repair turn, within a bounded budget. Each repair turn counts against the budget and passes through Check again. A repair that leaves the candidate identical to the execution that just failed does not run again. When no repair turns are left the try is abandoned with `repair_burnout`. Any other runner failure halts the run.
4. **Evaluate** — the adapter scores the run, and the model replies with a lesson.
5. **Commit** — `clo` commits the try with structured `CLO-*` git trailers.

A try is **measured** when it has a usable primary score, which can be unchanged, lower, or zero. It is **unscored** when its output exists but has no usable score. Output that exists is always committed, so a failed score or lesson never discards it. In an experiment, an **abandoned** try is committed as an empty marker with a `CLO-Abandoned: <reason>` trailer when a retry budget runs out or a reply is malformed. A change that cannot produce output ends with exit 1 and no commit. A **halt** or an **interrupt** commits nothing for the try in flight. See [Ending a run from the conversation](#ending-a-run-from-the-conversation).

The best try is derived from history at query time. No mutable promotion state exists. See [Reading results](#reading-results).

See [docs/architecture.md](docs/architecture.md) for diagrams and detailed layer descriptions.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git
- A `python` executable on the `PATH` of the shell that runs `clo`. The built-in adapter starts `clo/runner.py` and `clo/evaluator.py` with the first `python` it finds there, which can be a different interpreter from the one `clo` runs on
- A model endpoint for `clo optimize` only: an Anthropic-compatible API reachable with the credential in the environment variable named by `optimizer.api_key_env` (default `ANTHROPIC_API_KEY`). See [Optimizer settings](#optimizer-settings). `clo evaluate` needs no optimizer credential, but a plugin can need its own credentials, which its manifest declares.

## Installation

Install `clo` from a local checkout so the `clo` command is on your `PATH`:

```bash
git clone <repo-url>
cd optimus
uv tool install .
```

If `clo` is not found afterwards, run `uv tool update-shell` and open a new shell. To work on `clo` itself, run `uv sync --dev` instead and call `uv run clo` from the checkout.

## Quick start

### 1. Create a project

Work outside the `clo` source checkout, in a directory of your own. Start a new plugin with the built-in runner and evaluator layout, then make it its own Git repository:

```bash
clo scaffold my-plugin
cd my-plugin                  # run every later command from the plugin root
git init
printf 'clo/output/\n' > .gitignore
git add .
git commit -m "Initial plugin"
```

Or add `clo/` to an existing plugin repo, from its root:

```bash
clo init
```

`clo scaffold` writes a sample plugin, its prompt and config as the surface, and `clo/manifest.json`, `clo/policy.yaml`, `clo/runner.py` and `clo/evaluator.py`. It refuses and writes nothing when any of those paths exists. `clo init` writes the same `clo/` files with an empty surface and keeps any file that exists. `--runtime` only sets the `runtime.type` label in the manifest. The command that runs your plugin is `runtime.entrypoint`.

### 2. Configure your plugin

Edit `clo/manifest.json` to declare your optimization surface, the files the optimizer is allowed to change:

```json
{
  "id": "my-plugin",
  "name": "My Plugin",
  "runtime": { "type": "cli", "entrypoint": "python plugin/run.py" },
  "surface": [
    { "id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md" },
    { "id": "config.runtime", "kind": "json_config", "path": "plugin/config/runtime.json" }
  ]
}
```

Each surface entry's `id`, `kind`, `path` and `description` are shown to the model, and `surface_constraints` select entries by `id` and `kind`. The plugin's `id` and `name` and `runtime.type` are labels that do not change behavior.

Edit `clo/policy.yaml` to set your optimization objective:

```yaml
objective:
  primary_metric: field_f1
  direction: maximize
stop_conditions:
  max_iterations: 20
  max_abandoned_iterations: 5
  check_retry_cap: 2
  repair_attempts_cap: 3
```

`objective.primary_metric` is the name of a metric the evaluator reports. Its value must be a finite number, and zero is a valid score. The generated policy names `accuracy`, so rename it to match your evaluator.

**Adapt the generated plugin before you optimize.** A generated plugin only echoes its sample input. Its prompt and config are not read, so editing the surface changes nothing and the model has nothing useful to try. Replace `plugin/run.py` with your plugin, the sample input in `clo/runner.py` with representative input, and the placeholder score in `clo/evaluator.py` (1.0 when the plugin prints back the sample, 0.0 otherwise) with a score for what your plugin should produce. Then commit the changes.

### 3. Check the layout and measure once

```bash
clo scaffold-check    # check manifest, surface, runner, evaluator and secrets declarations
clo evaluate          # run the plugin and score it once
```

`clo scaffold-check` exits 1 and lists the problems it found when the layout is invalid, in text and in JSON. It loads the manifest's adapter and calls the adapter's own scaffold check, which a platform adapter can use to probe its platform, so it may need that platform's endpoint access. The built-in adapter probes nothing. `clo evaluate` needs no optimizer credential or experiment commit, but it runs your plugin, which can need its own values and can produce media that `clo evaluate` reports with the score and leaves in place. The sample plugin and the invoice example run offline. A runner or evaluator that fails makes `clo evaluate` exit nonzero with the reason, and it never turns a failure into a score. Relative and absolute `--plugin-dir` values name the same plugin.

### 4. Optimize

Commit your plugin first, in its own Git repository, and name the branch to work on. A run reads the manifest and policy from the branch tip. It refuses with `DIRTY_CHECKOUT` when that branch is checked out here with uncommitted changes, and with `BRANCH_IN_USE` when it is checked out in another worktree. If the branch moves or the operator edits an overlapping file while a try runs, the try's commit cannot reach it: the command exits 1 with `BRANCH_MOVED`, names the created commit and keeps the output, so you can merge that commit.

```bash
export ANTHROPIC_API_KEY=...   # or the variable named by optimizer.api_key_env
clo optimize --branch try/prompt --instruction "Shorten the system prompt"   # one change
clo optimize --branch try/prompt --instruction "Render unchanged" --experiment   # experiment whose first try follows the instruction
clo optimize --branch try/prompt                                             # an experiment under the policy
```

`--file DEST=SOURCE` is repeatable. It writes SOURCE's bytes to the repository-relative DEST in every try's worktree and includes it in the try's commit, so an evaluator can read a goal description and a policy can be supplied for this run (`--file clo/policy.yaml=./policy.yaml`). The conversation cannot edit a supplied file unless the manifest surface contains it. A DEST that is absolute, leaves the repository, or lies in `.git`, `clo/output` or `.clo-worktrees` is refused.

Read `status` and `stop_reason` in the result. See [Exit codes of `clo optimize`](#exit-codes-of-clo-optimize).

### 5. Read the results

```bash
clo history --branch try/prompt   # every try and abandoned marker on the branch
clo show <sha>                    # one try's facts and its diff
```

Review the branch with Git. To keep it, squash it into another branch as one commit and delete it:

```bash
clo integrate --branch try/prompt --into main --message "Shorten the system prompt"
```

The new commit has the target's tip as its only parent and the branch tip's tree, and carries the metrics, evidence and output directory of the branch's latest result, so `clo history --branch main` lists it. The command refuses a branch whose tip is not the tree its latest result was rendered from (`NOT_RENDERED`). A new project starts with `clo start --platform NAME --project TEXT` in an empty directory, when the platform offers a bootstrap.

## Reading results

- **Measured.** A try with a usable primary score is recorded as measured, including an unchanged score, a regression and a result that fails a constraint. `clo history` and `clo show` list it either way. An **unscored** try keeps its edit and output but has no score.
- **Eligibility.** A try is eligible when every constraint the platform reported is `passed`, and when it has none. A `failed` or `unverified` constraint makes it ineligible, and so does having no score. Eligibility is checked before any score comparison.
- **Starting point.** Every try starts from the branch tip, whatever the last try scored.
- **Best.** An experiment's best try is the best eligible measured one under the objective's direction. An experiment's history is the unbroken run of tries at the tip made under the same goal, which is the policy and every `--file`. A re-run continues it, and a changed goal or policy, or a change in between, starts a new one. Stop conditions read only that history.
- **Your choice.** `clo` never installs or merges a result. Inspect tries with `clo show` and take what you want with Git.

## Optimizer settings

`clo optimize` runs each try as one conversation with a model, which edits the candidate worktree with file tools. The `optimizer` section of `clo/policy.yaml` selects the endpoint and bounds each turn. Every key is optional:

```yaml
optimizer:
  base_url: null              # endpoint URL; falls back to ANTHROPIC_BASE_URL, then the provider default
  model: null                 # model name; null leaves the choice to the endpoint's default
  api_key_env: ANTHROPIC_API_KEY
  config_dir: null            # parent for each conversation's scratch directory; null uses the system temp dir
  endpoint_name: default      # label written to the audit log, not checked against the real endpoint
  turn_max_turns: 30
  turn_deadline_seconds: 900
```

- **Credential.** Export the variable named by `api_key_env` before running `clo optimize`. If it is unset or empty the command fails with `ENDPOINT_UNCONFIGURED` before any try starts. The key reaches only the conversation's child process; it is never written to the audit log or to a commit.
- **Model.** `model` names the model the conversation requests. When it is `null` the endpoint's default applies.
- **Endpoint limits.** `base_url` (or `ANTHROPIC_BASE_URL`) chooses where the conversation's requests are sent, and `clo` asks the Claude CLI child to skip nonessential traffic. `clo` cannot verify the destination, so `endpoint_name` is only a label. It also cannot count or cap requests. `turn_max_turns` bounds the model's steps within a turn, and one step can make more than one request. Run `clo optimize` only against an endpoint you trust with the plugin's files, and enforce destination and request volume at the endpoint or network.
- **Turn bounds.** `turn_max_turns` caps the model's steps within one turn (default 30). `turn_deadline_seconds` (default 900) is enforced: a turn that has not ended when it elapses is cut off, its CLI child is ended and the run halts with the halt kind `deadline_exceeded`. Both must be positive integers.
- **Scratch configuration.** Each conversation gets a fresh scratch configuration directory (under `config_dir` when set) that is removed when the conversation closes, so nothing from your own Claude configuration leaks in.
- **What the conversation can touch.** The model reads and searches files only inside the candidate worktree, and writes only inside the declared surface, narrowed by `surface_constraints` when the policy sets it. It has no shell or network tool, and it loads no settings, hooks, skills or MCP servers from the plugin or the environment. A call outside these limits is refused and returns to the model as a tool error; a refusal does not count against `check_retry_cap`. The diff check after each turn is the backstop: a change outside the permitted surface is rejected whatever the tools allowed. One gap remains: `Glob` can list the names, never the contents, of paths outside the worktree.

### The audit log

Each invocation appends one JSON line per model call (one conversation turn) to `clo/output/<run-id>/audit.jsonl`:

| Field | Meaning |
|-------|---------|
| `run_id` | the run |
| `experiment_id` | the try's experiment id |
| `role` | always `experimenter`, the label of the one conversation that calls the model |
| `endpoint` | the `endpoint_name` setting, a label you choose |
| `outcome` | `completed`, `failed` or `cancelled` |
| `duration_seconds` | wall-clock time of the call |

The log holds identifiers, outcome and timing only, never prompt, response or file content. It lives under `clo/output/`, which is never committed.

### Ending a run from the conversation

- **`agent_stop`.** When the model replies that no further change is worth trying, an experiment ends cleanly with stop reason `agent_stop` and records nothing for that try. A change that ends this way exits 1 with `change_abandoned` and no commit.
- **A turn that ends badly.** A turn that has no valid reply ends in one of two ways. A **halt** stops the run with exit code 2 and error code `conversation_halt`. The JSON error's `details.halt_kind` and the text message name the kind: `api_error` (the model call failed after the CLI's own retries), `authentication_failed`, `deadline_exceeded` (the turn outlived `turn_deadline_seconds`), `interrupted_stream` (the response stream was cut) or `unclassified` (an ending that is not understood, including a failed SDK disconnect after a good reply). A halt before the try has usable output commits nothing. A halt or failed disconnect after output exists commits the try first, then stops the run. A halt does not use a `max_abandoned_iterations` slot.
- **Abandoned tries.** In an experiment an **abandon** records a marker commit and uses a slot. The reason says what happened and the stage says where. `proposal_malformed` (stage `propose`) covers an opening, Check or repair turn that ended at the turn limit or the CLI's structured-output retry limit, or returned a reply that fails validation or is empty. `check_burnout` (stage `check`) means the Check retries ran out. `repair_burnout` (stage `repair`) means the repair cap was reached. A change has no marker: it ends `change_abandoned` with no commit.
- **After the output exists.** A missing or unusable score commits the try as unscored. A failed lesson turn commits it with no lesson. If the evaluator itself is broken, an experiment commits that try and halts (exit 2), and a change commits and reports the scoring error in its JSON with exit 0.
- **Interrupt.** Ctrl-C exits 130, commits nothing for the try in flight, removes its output, including the run's audit log when no try of the run left output, and uses no slot.

### Running again

Run the same command again after any halt, interrupt, kill or refusal. The branch holds only what was committed. A killed run's orphaned worktrees and their output are removed at the next start; other directories under `.clo-worktrees` and `clo/output` are left alone. One run at a time per project: while another run holds the lock, `clo optimize` exits 1 with `RUN_IN_PROGRESS`.

An experiment continues where its history left off. The same branch, policy and `--file` inputs count the tries already committed toward `max_iterations` and the other limits. A different goal or policy starts a new experiment with a full budget, and so does any commit that is not a try with the same goal, such as an operator merge: the history ends there.

## CLI reference

| Command | Purpose |
|---------|---------|
| `clo init` | Add `clo/` metadata to an **existing** plugin repo. Keeps files that exist |
| `clo scaffold` | Generate a **new** complete example plugin (code + `clo/` metadata) from scratch. Refuses to overwrite |
| `clo scaffold-check` | Plugin-scaffold check: manifest, surface, runner, evaluator, secrets. Loads the adapter and calls its scaffold check, which may probe its platform. Exits 1 when invalid |
| `clo evaluate` | Run the plugin and score it once. Needs no optimizer credential or experiment commit. Exits nonzero on a failed runner or evaluator |
| `clo optimize` | Add commits to the branch named by `--branch`: one change with `--instruction`, otherwise an experiment (with `--experiment`, an instruction directs the first try). Refuses a missing branch (`BRANCH_NOT_FOUND`), a checked-out branch with uncommitted changes (`DIRTY_CHECKOUT`), a branch checked out in another worktree (`BRANCH_IN_USE`) and a second concurrent run (`RUN_IN_PROGRESS`). `--file DEST=SOURCE` (repeatable) supplies files; `clo/policy.yaml` supplied this way is the policy for the run |
| `clo start` | Create the Git repository of an empty directory with one setup commit on `main` holding only the manifest the `--platform` supplies for `--project`. Refuses an existing `.git` or `clo`, and a platform that offers no bootstrap (`START_REFUSED`) |
| `clo integrate` | Squash `--branch` into `--into` as one `clo-integrate:` commit with `--message`, then delete the branch. Refuses a blank message (`MESSAGE_REQUIRED`), a missing branch (`BRANCH_NOT_FOUND`), a branch that adds nothing (`NOTHING_TO_INTEGRATE`), a moved target (`TARGET_MOVED`), a dirty or in-use checkout (`DIRTY_CHECKOUT`, `BRANCH_IN_USE`) and a result that was never rendered (`NOT_RENDERED`) |
| `clo history` | List the tries on `--branch` |
| `clo show` | Full details and diff for the try at a commit SHA |

All commands support `--output json`. Exit 0 = success with bare typed JSON on stdout; non-zero exit = `CLIError` JSON on stderr.

### Exit codes of `clo optimize`

| Exit | Meaning |
|------|---------|
| 0 | A change was committed, or an experiment stopped on a stop condition or the model chose to stop |
| 1 | The command refused to start (`BRANCH_NOT_FOUND`, `DIRTY_CHECKOUT`, `BRANCH_IN_USE`, `RUN_IN_PROGRESS`, `missing_inputs` for a required value that is unset or empty, `DECLARATION_CONFLICT` or `ENDPOINT_UNCONFIGURED`), an adapter refused an output leaf that exists (`OUTPUT_CLAIMED`), a try's commit could not reach the branch (`BRANCH_MOVED`), or a change ended with no commit (`change_abandoned`) |
| 2 | **Halted**: the run stopped on a conversation or infrastructure failure. Fix the cause and run the command again |
| 130 | **Interrupted** with Ctrl-C. Nothing is committed for the try in progress |

See [Ending a run from the conversation](#ending-a-run-from-the-conversation) for halts and abandons, and [CLI Run Outcomes](docs/architecture.md#cli-run-outcomes) for the full table.

## Writing an adapter

An adapter connects `clo` to a platform: it runs the plugin, scores a run, and can object to a candidate diff. The adapter contract is the `PlatformAdapter` protocol. Subclass `BasePlatformAdapter` for defaults of the optional members, name the class in `manifest.platform`, and let `clo` load it through the registry. The hooks, a working example, environment scoping, run and output identity, and failure behavior are in the [adapter interface](docs/adapter-interface.md); the loop that calls them is in [Adapters](docs/architecture.md#adapters). The built-in `CLISubprocessAdapter` serves plugins with a `clo/runner.py` and a `clo/evaluator.py`.

## Development

```bash
uv sync --dev                                    # install in editable mode
make setup                                       # install and enable the pre-commit hook
make check-fast                                  # lint + types
uv run pytest tests/test_x.py                    # run selected tests (no LLM calls)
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
├── core/         # Run loop, iteration and conversation, Check stage, endpoint, release and audit seams, git ops
├── adapters/     # PlatformAdapter protocol + BasePlatformAdapter (abstract) + CLISubprocessAdapter (built-in) + registry
├── models/       # Pydantic v2 data models 
└── prompts/      # Externalized prompt templates for the conversation's turns
```

## Documentation

- [Intent](docs/intent.md) — who `clo` is for and what it guarantees
- [Architecture](docs/architecture.md) — system diagrams, layer responsibilities, data flow
- [Glossary](docs/GLOSSARY.md) — canonical terms
- [Code standards](docs/CODE_STANDARDS.md) and [test standards](docs/TEST_STANDARDS.md) — engineering conventions
- [Future work](docs/FUTURE.md) — planned enhancements beyond v1
- [ADRs](docs/adr/) — architecture decision records
- [Delivery primer](docs/agents/workflow.md) — branch, planning and validation choices for delivery

## Example plugin

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, runner, evaluator and plugin code. Its README explains what the deterministic example can and cannot demonstrate.
