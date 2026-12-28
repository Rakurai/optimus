# Architecture

This document describes the running CLI. The [PRD](PRD.md) owns intended behavior. See `clo --help` for flags, `models/` for record and caller shapes and `tests/test_layer_boundaries.py` for layering.

## Overview

A project is one folder with a root record and no Git repository. `clo start` creates it from an installed plugin and can copy an initial artifact into it. `clo status` reads it back. Nothing optimizes yet: the Git-backed commands that ran tries and recorded them were removed, and their replacement belongs to the Directed change feature. Until then the CLI starts and inspects projects and scaffolds the built-in plugin layout.

## Layers

| Layer | May import from | Role |
|---|---|---|
| `models/` | `models/`, stdlib, third-party | Pydantic v2 data shared by every layer. No behavior |
| `adapters/` | `adapters/`, `models/` | The adapter contract, its base class, the built-in subprocess adapter and the registry |
| `core/` | `core/`, `adapters/`, `models/` | Project folder storage, plugin discovery, plugin-file loading and the kept seams |
| `cli/` | anything | Thin Typer commands: parse, delegate, print the declared output |

No module imports `claude_agent_sdk`, because the conversation driver was removed with the loop.

## Commands

| Command | Behavior | PRD |
|---|---|---|
| `clo start --request FILE` | Reads a caller `StartRequest`, loads the named plugin's description, creates the project in the destination folder, copies the initial artifact if one is supplied and prints the resulting `Project`. | O1 |
| `clo status [--project DIR]` | Prints the caller `Project` of the folder (default: the current directory). | O1 |
| `clo history --request FILE [--project DIR]` | Reads a caller `HistoryRequest` and prints the caller `History`: one page of the branch's recorded iterations, newest first. | G1, O1 |
| `clo show --request FILE [--project DIR]` | Reads a caller `ShowRequest` and prints the caller `Iteration` recorded under the ID. | G1, O1 |
| `clo scaffold`, `clo init`, `clo scaffold-check` | Create and validate the built-in two-script plugin layout. They need only the manifest and policy files and no project folder. | Adapter setup only |

`--output json` prints the typed result on stdout. A failure is the caller-contract `Error` (`code`, `message`, `fields`) on stderr with exit 1. The codes the project commands return are:

- `INVALID_REQUEST` for a request file or stdin that cannot be read or is not valid UTF-8 (field `request`, with the cause in the message) and for a request that does not match its shape (the offending field paths), and from `start` for an unknown plugin (field `plugin`), a non-empty or busy destination (field `folder`) and an unusable `initial_artifact` (a path that does not exist or is neither a file nor a directory, an `import_paths` entry absent from the supplied directory or escaping it, or a source that contains or lies inside the project folder), the last on field `initial_artifact` with the cause in the message.
- `INVALID_REQUEST` on field `folder` from `start` for an OS failure at the destination, with the OS cause in the message and no traceback: a parent that is a regular file, a read-only parent, an unreadable or read-only destination, or a failing root-record write.
- `NOT_A_PROJECT` for any folder without a root record, from `status`, `history` and `show`.
- `NOT_FOUND` from `history` for a branch that is not in the root record, and from `show` for an iteration ID that has no card and for every exploration ID, because no exploration is recorded yet.
- `INVALID_REQUEST` from `history` for a page past the last one (field `page`), and from `show` for an ID that is neither an iteration ID nor an exploration ID (field `id`).
- `FAILED` for a root record or card that is present but unreadable (including binary or not UTF-8) or invalid, for a card that names a different ID or an artifact name that is not a single path component, for a root record whose `watch` or `initial_artifact` is not a single path component, and for an unreadable `iterations/` directory. The message names the file or directory, so a tampered root record names `project.json`.

## Project folder

```
<project>/
  project.json                   root record
  watch                          empty file; the caller's watch path
  iterations/<id>.json           one card per accepted iteration
  artifacts/<id>/<name>          recorded artifact copy, never edited
  exports/<id>/<name>            separate editable export of that copy
```

`<id>` names what was recorded: `initial` for the project's initial artifact, and an iteration ID for an iteration's artifact. `<name>` is the base name of the file or directory that was supplied, so `artifacts/` and `exports/` hold the same shape for every recorded artifact and an export is always made from the recorded copy, never from the original. The root record keeps `<name>` for the initial artifact, and `Project.initial_artifact` is `exports/initial/<name>` resolved against the folder's present location, or null for an empty start.

Starting from an initial artifact writes the recorded copy first and then makes the export from that copy. A file is copied unchanged. A directory is copied whole, or, when the plugin's recorded `import_paths` exist, only the declared files and subdirectories with their relative paths preserved. Content, modes and the executable bit are kept. Nothing is linked: every symlink (the supplied path, an `import_paths` entry or a nested entry) is copied as a regular file or directory with its target's content, even when the target lies outside the source. A supplied symlink is recorded under its given name. An `import_paths` entry of `.` or an empty string names the directory itself, so the whole directory is copied. The copy creates no iteration, so `current` stays null.

`core/project_store.py` creates the layout and reads the root record, `core/iteration_store.py` holds the iteration writer and readers, and `models/project.py` owns the record shapes.

- **Root record.** `project.json` holds the project name, the plugin's identity (id and revision), its artifact path, `import_paths` and surface as `describe()` reported them at start, the default branch, the `watch` path, the branch list and the next iteration and exploration counters. It also holds the base name of the initial artifact, or null. `watch` and `initial_artifact` are validated on read by the same plain-name rule as a card's artifact name (`is_plain_name` in `clo.models.project`): one path component, not empty, `.` or `..`, with no separator and not absolute. A tampered name is refused as an invalid record, so no path outside the folder is built from it. A new project has one branch, `main`, with `from` null and `current` null, so no iteration exists, with or without an initial artifact.
- **Atomic creation.** The artifact copy and export are written first. The record is then written to a temporary file and renamed into place, so a project folder with a root record is complete. A failure removes exactly the files and directories that call created, including the copies and every parent directory `start` made, and registers a copy or export location for removal only after it has created that location exclusively (a location that already exists is someone else's and is left in place, and the start fails), and leaves any other file in the destination, a pre-existing empty destination and pre-existing parents untouched. A copy that fails after validation (an unreadable file, for example) is reported as `INVALID_REQUEST` on `initial_artifact` with the cause in the message.
- **Validation before write.** The initial artifact is checked before the destination is touched: it exists, is a file or directory, and each `import_paths` entry is present in the directory and stays inside it by lexical form. Every symlink is copied as a regular file or directory, external targets included, so an entry is not refused for what a symlink resolves to. A symlink cycle or a dangling symlink in the initial artifact is `INVALID_REQUEST` on `initial_artifact`. A refusal writes nothing.
- **Empty destination.** A missing folder is created, one directory level at a time so `start` knows which directories it made. An existing folder must be empty, and anything else is refused before any write.
- **Exclusive claim.** The exclusive creation (`O_CREAT | O_EXCL`) of the `watch` file is the claim on the destination, taken before any other write; the file is part of the finished project. A start that loses the claim, or that finds anything else in the folder once it holds it, is refused as a non-empty destination (field `folder`) and removes nothing it did not create, so it cannot touch the winner's files. Only the claim holder cleans up, and its cleanup removes exactly the files it wrote and the directories it made, leaving any other file in the destination, innermost first and only while empty. Two concurrent starts into one folder therefore leave exactly one complete project. This guards `start` against another `start` only: the iteration writer takes no lock, and concurrent writers to a started project remain unsupported.
- **Relative storage.** Project-owned paths in the record (today `watch`) are stored relative to the project folder. `status` resolves them against the folder's present location, so a moved or renamed project still reports correct absolute paths. Paths that name the plugin's own artifact (`artifact`, `import_paths`) are recorded as the plugin described them and are not project-owned.
- **No Git.** The folder is not a repository and `start` does not run Git. Comparing recorded artifacts is meant to use `git diff --no-index` as an external utility.
- **No format version.** The record carries none yet.

## Iteration records

An iteration's `<id>` is `i<N>`, with `N` counting from 1 and never zero-padded. Exploration IDs are `e<N>` and are reserved: no exploration is recorded yet, so every one is unknown. IDs order by `N`. No index file exists, because `history` reads the cards and no measured need for an index has appeared.

- **Card.** `iterations/<id>.json` holds the caller `Iteration` fields except `actions`, with `artifact` stored as the base name of the recorded artifact or null. The card also holds the assignment fields the iteration was accepted with, and the plugin identity and revision it ran under, so a read never consults an installed plugin. Nothing in a card is an absolute path: `show` resolves `artifact` to the export `exports/<id>/<name>` against the folder's present location.
- **Writer.** `core/iteration_store.py` provides operations that take the project folder and decide no lifecycle. The caller decides when an iteration is accepted and when it becomes current. The writer takes no lock, so one writer at a time is the caller's responsibility.
  - `accept_iteration` assigns the next ID and writes a card that is `running`, in phase `proposing`, with `ended_at` null and every other fact empty. The supplied `previous` (an existing card or null) and `started_at` are fixed from then on.
  - `record_artifact` records an independent copy of the whole candidate file or directory and its export, and names the artifact on the card. A second artifact for the same card is refused, and a recorded copy is never replaced.
  - `update_iteration` applies an `IterationUpdate` and changes only the fields set on it, so an explicit null clears a field. The ID, `previous`, start time, plugin identity and assignment cannot change. An update that would leave a `running` card with an `ended_at`, or a card in any other state without one, is refused and changes nothing.
  - `set_current` moves a branch's `current` to a named existing iteration. Until a request names one, `current` is null and the initial artifact remains the basis.
  - `export_artifact` makes the export of `initial` or of an iteration's artifact only when none exists, so it restores a deleted export and leaves an edited one alone.
- **Refusals.** The writer validates before it writes, so a refused call changes nothing. It raises `UnknownBranchError`, `UnknownIterationError`, `ArtifactCopyError` (the message names the path), `ArtifactAlreadyRecordedError` and `InvalidUpdateError`, and `NotAProjectError` and `ProjectRecordError` from the project store.
- **Crash safety.** Every record is written to a temporary file beside it, flushed to disk and renamed into place, so it is whole or absent. `accept_iteration` advances the root record's iteration counter before it writes the card, so a crash between the two leaves a gap and an ID is never reused. `record_artifact` copies into a staging directory, makes the export from that copy, renames both into place and names the artifact on the card last. A failed copy removes the staging directory and leaves the card without an artifact, so recording can be retried. Readers ignore temporary files and staging directories.
- **Independent copies.** The recorded copy is the whole candidate with every symlink copied as a regular file or directory, external targets included, and content and modes kept, as for the initial artifact, and the export is made from the recorded copy. Editing or deleting an export leaves the record and `current` unchanged, and no writable link into the record exists.
- **Readers.** `history` pages of 20 cards, newest first, filtered to the cards whose `branch` is the requested one. A card whose basis was skipped keeps its recorded `previous`, and a failed card appears. An empty branch has one empty first page, `next_page` is null on the last page and a page past it is an error. `show` returns every recorded fact as stored, with `artifact` the absolute path of the export or null. A read re-creates a missing export from the recorded copy through `restore_export`, never replaces an existing one, and reports a missing recorded copy as `FAILED`. `actions` is empty, since no action's operation is implemented. `status`, `history` and `show` read only the folder, so they answer with the plugin uninstalled and after the folder has moved.
- **Runs not recorded.** A run's `output_dir` is an absolute path the caller reads. Recording run outputs inside the project folder, with relative storage, belongs to the feature that produces runs. The store keeps `runs` as supplied.

## Known limits

- A deleted editable export is re-created on read. `status`, `show` and `history` restore a missing export from the recorded copy through `restore_export`, never replace an existing one, and report a missing recorded copy as `FAILED`.
- `Run.output_dir` and sample paths are stored as supplied, as absolute paths, until the feature that produces runs resolves relocation. Project-local input references (supplied input paths that live inside the project folder) are likewise stored as supplied and are not relocated when the project moves. Directed change must distinguish project-owned paths (stored relative to the project and resolved on read) from external input references (kept as supplied) under PRD O7 and G2. Both limits belong to Directed change.

## Plugin discovery

Installed plugins are Python entry points in the `clo.plugins` group, named by plugin id (`core/plugin_discovery.py`). Discovery loads the entry point, instantiates the plugin and calls `describe()` only; it calls no other plugin operation. `start` copies the identity, artifact path, `import_paths` and surface into the root record. An unregistered id raises `UnknownPluginError`, which the CLI reports as `INVALID_REQUEST` on the `plugin` field.

`status`, `history` and `show` never import a plugin, because everything they return is in the root record and the cards. A project therefore stays inspectable after its plugin is uninstalled. The retiring `clo/manifest.json` is neither read nor extended by project commands.

## Seams kept

Two domain-independent modules survived the removal of the loop. They have no caller in a command today and serve the Directed change feature.

- **Endpoint** (`core/endpoint.py`) chooses the base URL, model and credential for a model conversation from the policy's `optimizer` settings and decides the child's environment. It clears inherited switches that would redirect the child (cloud-provider modes, other credentials, model overrides) and gives each conversation a fresh scratch configuration directory. A missing credential is refused before anything runs. It cannot verify where requests go. Destination and volume are enforced outside `clo`.
- **Permission scope** (`core/permission_scope.py`) derives the permission rule strings that confine a conversation's writes to the declared surface, including the denial of a symlink whose target leaves it. It is a pure derivation plus one filesystem scan and does not import the SDK. [SDK permission findings](sdk-permissions.md) record the observed behavior of the file tools and permission rules that these rules depend on.

## Plugin files

`clo/manifest.json` and `clo/policy.yaml` are read only by `scaffold-check` and the built-in adapter path. [The adapter interface](adapter-interface.md) describes the adapter API as implemented until the plugin contract replaces it.

## Gaps against the PRD

The [caller contract](caller-contract.md) and [plugin contract](plugin-contract.md) describe the target interfaces. The Python models and [schema export](caller-contract.md#schemas) support development against those interfaces.

| PRD | Current behavior |
|---|---|
| G1, G2, G3, N3, O15 | Implemented as far as recording and reading go: a project is one folder with a root record, no Git repository, relative project-owned paths resolved on read, and offline `status`, `history` and `show`. The initial artifact and every recorded iteration artifact are independent copies with separate editable exports. The store writer exists, and its operations are exercised only by tests. Remaining: no command accepts a card, so no iteration exists in a real project, and `current` moves only by a store request. |
| O1 | `start`, `status`, `history` and `show` exist. `start` accepts an initial artifact and creates no iteration. The store writer and iteration copies exist, and only tests exercise them. The `Project` returned has `running` null and empty branch `actions`, and `Iteration.actions` is empty, because no operation that appears there is implemented. Remaining: `running` and the actions wait on the runs and operations that produce them. |
| O2–O6, O9, O11–O14 | Nothing optimizes. Directed change, runs, choosing, branching from a card, stopping and discarding are not implemented, and no iteration, card or in-progress record exists. |
| R1–R3, P1–P3 | An adapter supplies a prompt fragment, runs the artifact and scores it, and no command invokes it. Role equipment and the common execution report are defined in the contract types only. |
| M1–M2, S1–S4, F2–F3 | No search loop, stop condition or card recording exists. The policy models for metrics, constraints and bounds are read only by scaffolding and validation. |
| C1–C5 | `start`, `status`, `history` and `show` return caller-contract results and errors. Contextual forms, branch actions, combined run summaries and notifications are pending. |
| N1–N2 | The built-in adapter has a fixed 300 s timeout. No run records duration, token counts, cost or model. |
