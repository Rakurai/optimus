# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI that optimizes LLM-based plugins by running a closed evaluation loop: **propose → check → run → evaluate → commit**. History lives in structured git commits on a branch you name — there is no database.

This README describes what the code does today. [`docs/PRD.md`](docs/PRD.md) describes where the product is going, and [`docs/architecture.md`](docs/architecture.md) lists the differences.

## How it works

`clo optimize --branch NAME` adds commits to an existing local branch. Each commit is one **try**. With `--instruction` the command makes one change. Without it, it runs an experiment: tries chained tip to tip until a stop condition in the policy is met. With `--instruction` and `--experiment`, the experiment's first try follows the instruction and the loop then continues. `clo` never switches a branch; you review the branch and integrate it with `clo integrate` or with Git. Each try is one conversation with a model, which edits a candidate copy of the plugin (an isolated git worktree at the branch tip) with file tools:

1. **Propose** — the model reads the plugin's surface and the latest recorded tries on the branch, edits the candidate, and replies with a hypothesis. In an experiment it can instead reply that no further change is worth trying.
2. **Check** — `clo` checks the candidate's diff: first its own checks (surface compliance, syntax), then the adapter's `check`. Objections go back to the model for another attempt, within a bounded retry budget. In an experiment a candidate with no edits is also an objection. With an instruction it is not: an instruction can ask for no edit, and the try is a re-run that commits an unchanged tree with new output.
3. **Run** — the adapter runs the candidate. Output the adapter reports as not comparable (a timeout or a nonzero exit, for example) goes back to the model as a repair turn, within a bounded budget, and passes through Check again. When no repair turns are left the try is abandoned. Any other runner failure halts the run.
4. **Evaluate** — the adapter scores the run, and the model replies with a lesson.
5. **Commit** — `clo` commits the try with structured `CLO-*` git trailers.

Output that exists is always committed, so a failed score or lesson never discards it. In an experiment, an abandoned try is committed as an empty marker when a retry budget runs out or a reply is malformed. A change that cannot produce output ends with exit 1 and no commit. A halt (exit 2) or an interrupt (exit 130) commits nothing for a try that has no usable output.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Git
- A `python` executable on the `PATH` of the shell that runs `clo`. The built-in adapter starts `clo/runner.py` and `clo/evaluator.py` with the first `python` it finds there, which can be a different interpreter from the one `clo` runs on
- A model endpoint for `clo optimize` only: an Anthropic-compatible API reachable with the credential in the environment variable named by `optimizer.api_key_env` (default `ANTHROPIC_API_KEY`). `clo evaluate` needs no optimizer credential, but a plugin can need its own credentials, which its manifest declares.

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

A platform that offers a bootstrap can start a project in an empty directory instead: `clo start --platform NAME --project TEXT`.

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
clo scaffold-check    # check the layout, the policy and the secrets declarations
clo evaluate          # run the plugin and score it once
clo run               # run the project's DomainPlugin on the committed HEAD and observe the outputs
clo status            # report the operation that holds the project, if any
```

`clo scaffold-check` exits 1 and lists the problems it found when the layout is invalid. It loads the manifest's adapter and calls the adapter's own scaffold check, which a platform adapter can use to probe its platform, so it may need that platform's endpoint access. The built-in adapter probes nothing. `clo evaluate` needs no optimizer credential or experiment commit, but it runs your plugin, which can need its own values and can produce media that `clo evaluate` reports with the score and leaves in place. The sample plugin and the invoice example run offline. A runner or evaluator that fails makes `clo evaluate` exit nonzero with the reason, and it never turns a failure into a score.

`clo run` needs a manifest `plugin` of the form `package.module:ClassName` that implements `DomainPlugin`. It executes the committed `HEAD` of a clean checkout once, writes its evidence under `clo/output/<run_id>/evidence/`, and creates no branch or commit. `clo run --request FILE` takes a JSON request. `clo status` reports whether a `clo run` is holding the project.

### 4. Optimize

Commit your plugin first, in its own Git repository, and name the branch to work on. A run reads the manifest and policy from the branch tip. It refuses when that branch is checked out here with uncommitted changes or checked out in another worktree. If the branch moves or you edit an overlapping file while a try runs, the try's commit cannot reach it: the command exits 1 with `BRANCH_MOVED`, names the created commit and keeps the output, so you can merge that commit.

```bash
export ANTHROPIC_API_KEY=...   # or the variable named by optimizer.api_key_env
clo optimize --branch try/prompt --instruction "Shorten the system prompt"   # one change
clo optimize --branch try/prompt --instruction "Render unchanged" --experiment   # experiment whose first try follows the instruction
clo optimize --branch try/prompt                                             # an experiment under the policy
```

`--file DEST=SOURCE` is repeatable. It writes SOURCE's bytes to the repository-relative DEST in every try's worktree and includes it in the try's commit, so an evaluator can read a goal description and a policy can be supplied for this run (`--file clo/policy.yaml=./policy.yaml`). The conversation cannot edit a supplied file unless the manifest surface contains it.

Read `status` and `stop_reason` in the result. `clo optimize --help` lists the exit codes.

### 5. Read the results

```bash
clo history --branch try/prompt   # every try and abandoned marker on the branch
clo show <sha>                    # one try's facts and its diff
```

Review the branch with Git. To keep it, squash it into another branch as one commit and delete it:

```bash
clo integrate --branch try/prompt --into main --message "Shorten the system prompt"
```

The new commit has the target's tip as its only parent and the branch tip's tree, and carries the metrics, evidence and output directory of the branch's latest result, so `clo history --branch main` lists it. The command refuses a branch whose tip is not the tree its latest result was rendered from.

## Reading results

- **Measured.** A try with a usable primary score is recorded as measured, including an unchanged score, a regression and a result that fails a constraint. An **unscored** try keeps its edit and output but has no score.
- **Eligibility.** A try is eligible when every constraint the platform reported is `passed`, and when it has none. A `failed` or `unverified` constraint makes it ineligible, and so does having no score. Eligibility is checked before any score comparison.
- **Starting point.** Every try starts from the branch tip, whatever the last try scored.
- **Best.** An experiment's best try is the best eligible measured one under the objective's direction. Stop conditions read only the experiment's own history.
- **Your choice.** `clo` never installs or merges a result. Inspect tries with `clo show` and take what you want with Git.

## Optimizer settings

The `optimizer` section of `clo/policy.yaml` selects the endpoint and bounds each turn. Every key is optional.

- **`api_key_env`.** The variable `clo optimize` reads the credential from. If it is unset or empty the command fails with `ENDPOINT_UNCONFIGURED` before any try starts. The key reaches only the conversation's child process; it is never written to the audit log or to a commit.
- **`base_url`.** Where the conversation's requests are sent. It falls back to `ANTHROPIC_BASE_URL`, then the provider default.
- **`model`.** The model the conversation requests. When it is `null` the endpoint's default applies.
- **`endpoint_name`.** A label written to the audit log. `clo` cannot verify the real destination, and it cannot count or cap requests: `turn_max_turns` bounds the model's steps within a turn, and one step can make more than one request. Run `clo optimize` only against an endpoint you trust with the plugin's files, and enforce destination and request volume at the endpoint or network.
- **`turn_max_turns` and `turn_deadline_seconds`.** Positive integers. A turn that has not ended when the deadline elapses is cut off, its CLI child is ended and the run halts with the halt kind `deadline_exceeded`.
- **`max_response_tokens`.** A positive integer, 8000 by default. A model response that reaches it is cut off and the try is abandoned with the reason `response_too_long`, so a model that cannot finish does not run until the deadline. Raise it when one response must hold a larger file.
- **`config_dir`.** The parent for each conversation's scratch configuration directory, which is fresh for each conversation and removed when it closes, so nothing from your own Claude configuration leaks in. `null` uses the system temp dir.

The model reads and searches files only inside the candidate worktree, and writes only inside the declared surface, narrowed by `surface_constraints` when the policy sets it. It has no shell or network tool, and it loads no settings, hooks, skills or MCP servers from the plugin or the environment. Each invocation appends one line per model call to `clo/output/<run-id>/audit.jsonl`: identifiers, outcome and timing, never prompt, response or file content. `clo/output/` is never committed.

## Running again

Run the same command again after any halt, interrupt, kill or refusal. The branch holds only what was committed. A killed run's orphaned worktrees and their output are removed at the next start; other directories under `.clo-worktrees` and `clo/output` are left alone. One run at a time per project: while another run holds the lock, `clo optimize` exits 1 with `RUN_IN_PROGRESS`.

An experiment's history is the unbroken run of tries at the branch tip made under the same goal, which is the policy and every `--file` input. A re-run continues it: the tries already committed count toward `max_iterations` and the other limits. A different goal or policy starts a new experiment with a full budget, and so does any commit that is not a try with the same goal, such as an operator merge: the history ends there.

## Writing an adapter

An adapter connects `clo` to a platform: it runs the plugin, scores a run, and can object to a candidate diff. Subclass `BasePlatformAdapter` and name the class in `manifest.platform`. The built-in `CLISubprocessAdapter` serves plugins with a `clo/runner.py` and a `clo/evaluator.py`. [`docs/adapter-interface.md`](docs/adapter-interface.md) describes the current API, and [`docs/plugin-contract.md`](docs/plugin-contract.md) the contract that will replace it.

## Development

```bash
uv sync --dev                                    # install in editable mode
make setup                                       # install and enable the pre-commit hook
make check-fast                                  # lint + types
uv run pytest tests/test_x.py::test_y            # a named test, no LLM calls
```

`AGENTS.md` maps the design documents in `docs/`.

## Example plugin

See [`examples/invoice-extractor/`](examples/invoice-extractor/) for a complete plugin with manifest, policy, runner, evaluator and plugin code.
