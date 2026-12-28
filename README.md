# clo — Closed-Loop Plugin Optimizer

`clo` is a CLI for improving executable artifacts. This README describes what the code does today. [`docs/PRD.md`](docs/PRD.md) describes where the product is going, and [`docs/architecture.md`](docs/architecture.md) lists the differences.

**Nothing optimizes yet.** The earlier Git-backed optimization loop has been removed, and optimization returns with the next feature. The previous implementation remains reachable in Git history and at commit `b89afe8`. The tag `pre-roles-baseline` predates the trust cleanup, so `b89afe8` is the reference for useful implementation knowledge.

## What exists

- `clo scaffold` and `clo init` create the `clo/` layout of a plugin.
- `clo scaffold-check` validates that layout.
- `clo start` creates a project: one folder with a root record and no Git repository. It needs an installed plugin.
- `clo status` reports a project. It never imports the plugin, so it still answers after the plugin is uninstalled.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- A `python` executable on the `PATH` of the shell that runs `clo`. The built-in adapter starts `clo/runner.py` and `clo/evaluator.py` with the first `python` it finds there, which can be a different interpreter from the one `clo` runs on.

## Installation

Install `clo` from a local checkout so the `clo` command is on your `PATH`:

```bash
git clone <repo-url>
cd optimus
uv tool install .
```

If `clo` is not found afterwards, run `uv tool update-shell` and open a new shell. To work on `clo` itself, run `uv sync --dev` instead and call `uv run clo` from the checkout.

## Quick start

### 1. Create a plugin layout

Work outside the `clo` source checkout, in a directory of your own. Start a new plugin with the built-in runner and evaluator layout:

```bash
clo scaffold my-plugin
cd my-plugin                  # run every later command from the plugin root
```

Or add `clo/` to an existing plugin, from its root:

```bash
clo init
```

`clo scaffold` writes a sample plugin, its prompt and config as the surface, and `clo/manifest.json`, `clo/policy.yaml`, `clo/runner.py` and `clo/evaluator.py`. It refuses and writes nothing when any of those paths exists. `clo init` writes the same `clo/` files with an empty surface and keeps any file that exists. `--runtime` only sets the `runtime.type` label in the manifest. The command that runs your plugin is `runtime.entrypoint`.

### 2. Declare the surface

Edit `clo/manifest.json` to declare the files an optimizer will be allowed to change:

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

Each surface entry has an `id`, a `kind`, a `path` and an optional `description`, and `surface_constraints` in the policy select entries by `id` and `kind`. The plugin's `id` and `name` and `runtime.type` are labels that do not change behavior. `clo/policy.yaml` holds the objective and limits that the optimizer will read:

```yaml
objective:
  primary_metric: field_f1
  direction: maximize
stop_conditions:
  max_iterations: 20
```

`objective.primary_metric` names a metric the evaluator reports. The generated policy names `accuracy`, so rename it to match your evaluator. A generated plugin only echoes its sample input; replace `plugin/run.py`, the sample input in `clo/runner.py` and the placeholder score in `clo/evaluator.py` with your own.

### 3. Check the layout

```bash
clo scaffold-check    # check the layout and the policy
```

`clo scaffold-check` exits 1 and lists the problems it found when the layout is invalid. It loads the manifest's adapter and calls the adapter's own scaffold check, which a platform adapter can use to probe its platform, so it may need that platform's endpoint access. The built-in adapter probes nothing.

### 4. Start a project and read its status

A project is one folder with a root record and no Git repository. `clo start` creates it in an empty destination through an installed plugin. The plugin must be a Python entry point in the `clo.plugins` group, named by the plugin id. Starting loads the plugin's description only and records its identity, revision, artifact path, import paths and surface in the project.

```bash
echo '{"folder": "./poster-project", "name": "poster", "plugin": "my-plugin"}' > start.json
clo start --request start.json --output json
clo status --project ./poster-project --output json
```

`clo start` refuses a destination that already holds files and an unknown plugin with an `INVALID_REQUEST` error that names the field. `clo status` prints the project: its name, plugin, the absolute `watch` path, the default branch `main` and the branch list. A new project has no iteration, so `main` has a null `current` and `actions` is empty. Any command run outside a project fails with `NOT_A_PROJECT`. The project stores its own paths relative to its folder, so moving the folder does not break it. [`docs/caller-contract.md`](docs/caller-contract.md) describes the request and result shapes.

To start from existing work, add `initial_artifact`, a path to a file or directory in the plugin's artifact format:

```bash
echo '{"folder": "./poster-project", "name": "poster", "plugin": "my-plugin", "initial_artifact": "./poster"}' > start.json
```

A file is copied unchanged. A directory is copied whole, unless the plugin declares `import_paths`, in which case only those files and subdirectories are copied and anything else, such as a sibling virtual environment, is left out. The project keeps its own independent copy, so changing or deleting the original afterwards does not affect it. `status` reports `initial_artifact` as the absolute path to a separate editable export of that copy. Editing or deleting the export does not change the recorded copy. The path is null for an empty start. The initial artifact creates no iteration, so `current` stays null. `clo start` refuses a path that does not exist, a path that is neither a file nor a directory, and an `import_paths` entry that is missing from the directory or escapes it. It reports `INVALID_REQUEST` naming `initial_artifact` and writes nothing.

`clo history --request FILE` takes a `branch` and an optional `page` and lists the branch's recorded iterations, newest first, 20 to a page, with `next_page` null on the last page. `clo show --request FILE` takes an `id` and prints that iteration with every recorded fact, including the absolute path of its editable export. Both read only the project folder, so they work with the plugin uninstalled and after the folder has moved. An unknown branch, an unknown iteration and any exploration ID fail with `NOT_FOUND`, a page past the end and a malformed ID fail with `INVALID_REQUEST` naming `page` or `id`, and a damaged record fails with `FAILED` naming the file. No command records an iteration yet, so a project's history is empty until optimization returns.

Optimization and the other commands in the contract are not implemented yet.

## Writing an adapter

An adapter connects `clo` to a platform: it runs the plugin, scores a run, and can object to a candidate diff. Subclass `BasePlatformAdapter` and name the class in `manifest.platform`. The built-in `CLISubprocessAdapter` serves plugins with a `clo/runner.py` and a `clo/evaluator.py`. [`docs/adapter-interface.md`](docs/adapter-interface.md) describes the current API, and [`docs/plugin-contract.md`](docs/plugin-contract.md) the contract that will replace it. Only `clo scaffold-check` loads an adapter today.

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
