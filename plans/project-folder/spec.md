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
