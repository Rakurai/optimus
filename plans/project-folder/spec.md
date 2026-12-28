# Specification: project folder and iteration history

Story: [docs/stories/project-folder/story.md](../../docs/stories/project-folder/story.md), written by the lead's approved intake (engineer, 28 Dec 2026). Roadmap entry: `plans/roadmap.html#s-state`. Feature branch: `feature/project-folder/main`, worktree `.claude/worktrees/feature-project-folder`, created by the workflow from `main` at `fdd970f`. Slice plan: `plans/project-folder/plan.md`, retained at completion as `docs/stories/project-folder/plan.md`.

## Authority

The story owns outcome, behavior and acceptance. PRD O1, O11, O15, G1 to G3 and N3 own the product behavior. `docs/caller-contract.md` and `clo.models.caller` own what `start`, `status`, `history` and `show` return, including `NOT_A_PROJECT`. `docs/plugin-contract.md` and `clo.models.plugin` own `DomainDescription`, `import_paths` and the plugin's artifact declaration. `docs/architecture.md` owns the implemented layout and is updated with it.

## Implementation requirements

1. **Layout.** One project root record (a single file at the folder root) identifies a project and holds its name, plugin identity and revision, the recorded artifact declaration, the default branch and the next ID counters. Records and artifact copies live under the folder in a simple layout documented in `architecture.md` when built. The layout is a design detail of the first slice. No format version is written (strip-trust decision).
2. **Identity.** Iteration IDs are sequential per project (`i1`, `i2`), never reused, and opaque to callers. Exploration IDs use their own prefix and are reserved but not issued here.
3. **Plugin discovery.** Installed plugins are Python entry points in a `clo.plugins` group, named by plugin id, mirroring the existing `clo.platforms` mechanism. Loading calls `describe()` only. This mechanism is the one decision the contracts do not state. It is recorded for the lead's confirmation with this spec. The discovered description supplies the artifact declaration. The retiring manifest is neither read nor extended, and artifact membership is never inferred from the editable surface.
4. **Recorded description.** `start` stores what inspection needs from the description (identity, revision, artifact path, `import_paths`, surface). `status`, `history`, `show` and export never import the plugin.
5. **Artifact copies.** Copies are independent whole-artifact copies, not links. The editable export is a separate copy that can be edited or deleted without effect on the record. A clone-on-write copy may be used later as an optimization and is not required.
6. **Paths.** Stored locations are relative to the project root. Absolute paths are produced at read time. External input references are stored as supplied.
7. **Writer boundary.** The store exposes the operations in story behavior 5 as a typed module with its own tests and no caller-facing command. It takes an explicit request to change `current` and applies no policy about when.
8. **Removal.** The Git-backed project code, worktree handling, experiment-commit format and the three retired commands go with their tests and documents when they stop working. The prior implementation stays reachable through Git history and the tag `pre-roles-baseline`.
9. **Validation.** Per the primer: `make check-fast` per task and named tests only. Test plugins are minimal and live with the tests.

## Constraints

- No Git repository is created for a project, and no project code shells out to Git for state. `git diff --no-index` remains a later comparison utility.
- No compatibility with earlier project formats.
- No edits to sibling checkouts. The `comfy-opt` adapter and `clo.platforms` entry points break as their consumers retire. Any contract gap a consumer needs goes to the cross-repository coordinator.

## Deferred and unresolved

- Whether the folder layout needs an index file for fast paging is decided at design when a measured need exists.
- Copy cost for large artifacts is measured on a real program before any optimization (storage proposal).
- How Trellis learns a project-specific ComfyUI session is not this feature's decision.

## Slice 3 design (issue 395)

Settled at design for the record and reader work. Task workers read this section. `architecture.md` takes over the durable facts when the slice is built.

- **Layout.** One card per iteration at `iterations/<id>.json`, next to `project.json`. A card is the caller `Iteration` fields except `artifact` and `actions`, plus `artifact`, the base name of the recorded artifact or null, so the copy is `artifacts/<id>/<name>` and the export `exports/<id>/<name>`. Nothing in a card is an absolute path. No index file: `history` reads the cards, because no measured need exists yet.
- **Module.** `core/iteration_store.py` holds the writer and readers, and reuses the copy and atomic-write helpers of `core/project_store.py`. `models/project.py` gains the card record and `IterationUpdate`. The commands are `cli/history_cmd.py` and `cli/show_cmd.py`.
- **Writer operations** (each takes the project folder): `accept_iteration(folder, assignment, *, previous, plugin, started_at) -> id`, `record_artifact(folder, id, candidate) -> export path`, `update_iteration(folder, id, update)`, `set_current(folder, branch, id)` and `export_artifact(folder, "initial" | id) -> export path`. A new card is `running`, phase `proposing`, `ended_at` null and otherwise empty. `IterationUpdate` is a frozen model of optional fields (state, phase, ended_at, request, reason, change, repairs, runs, combined, assessments, usage, lesson, error); only the fields set on it change, so an explicit null clears one. Nothing but these changes a card, so the ID, `previous`, `started_at`, plugin identity and assignment stay fixed. An update that leaves a `running` card with an `ended_at`, or a card in any other state without one, is refused as `InvalidUpdateError` and changes nothing.
- **Errors** are exceptions in `iteration_store`: `UnknownBranchError`, `UnknownIterationError` (an unaccepted ID and every exploration ID), `ArtifactCopyError` (names the path), `ArtifactAlreadyRecordedError`, `InvalidUpdateError`, and `NotAProjectError` and `ProjectRecordError` from `project_store`. Reading raises `MalformedIdError` and `PageOutOfRangeError`. The writer validates before it writes, so a refused call changes nothing.
- **IDs.** `i<N>`, `N` from 1, never zero-padded. Exploration IDs are `e<N>` and are reserved. `show` rejects anything else as `INVALID_REQUEST` on `id`. An unaccepted `i<N>` and any `e<N>` are `NOT_FOUND`. `accept_iteration` advances `next_iteration` in the root record first and writes the card second, so a crash between them leaves a gap and an ID is never reused. IDs order by `N`.
- **Crash safety.** Every record is written to `<file>.tmp` in its folder, flushed to disk and renamed into place, so a record is whole or absent. A recorded artifact is copied to a staging directory, then the export is made from the copy, both are renamed into place, and the card names the artifact last. A failed copy removes its staging directory and leaves the card without an artifact, so the record can be retried. Readers ignore `.tmp` files and staging directories, so a crash leaves the project readable.
- **Copies.** `record_artifact` copies the whole candidate file or directory (symlinks dereferenced, content and modes kept), refuses a second artifact for the same card and never replaces a recorded copy. `export_artifact` makes an export only when none exists, so it restores a deleted export and leaves an edited one alone. The readers never write, so `show` can name an export that the operator has deleted.
- **Readers.** `history` pages of 20 (`PAGE_SIZE`), newest first, filtered to cards whose `branch` is the requested one. An empty branch has one empty page 1. A page beyond the last is `INVALID_REQUEST` on `page`. A branch absent from the root record is `NOT_FOUND`. `show` fills `artifact` with the absolute export path or null, `actions` with an empty list, and every other field from the card. A card or root record that is unreadable, invalid or names a different ID is `FAILED` with the file path in the message.
- **Not exercised.** A run's `output_dir` is an absolute path the caller reads. Recording run outputs under the project folder, with relative storage, belongs to the feature that produces runs. The store keeps `runs` as supplied.
