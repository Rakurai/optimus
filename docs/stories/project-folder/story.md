# Project folder and iteration history

## Outcome

The operator can create, open and inspect an Optimus project and its recorded work. A project is one folder of ordinary records with an independent copy of each recorded artifact, and no Git repository. The folder alone is enough to read history, recover artifacts and open an editable export, with the plugin uninstalled and the execution environment gone (PRD G1, G2, N3, O1, O11, O15).

The feature replaces the Git-backed project model with the folder model that every later feature builds on. It delivers storage and inspection. It does not decide when work becomes an iteration.

## Behavior

1. **Start.** `clo start` creates a project in an empty destination from a folder, a name, an installed plugin and an optional initial artifact. It creates the default branch `main` with no iteration. A destination that already holds files is refused with an actionable error. Nothing of the old Git setup commit remains.
2. **Plugin identity.** Optimus finds installed plugins and reads each one's artifact description through `describe()` (artifact path, optional `import_paths`, surface, identity and revision). `start` records the identity, revision and the description's artifact declaration in the project, so later inspection needs no installed plugin. An unknown plugin name is `INVALID_REQUEST` naming the field.
3. **Initial artifact.** A file is copied unchanged. A directory with `import_paths` copies the declared contents recursively with their relative paths. A directory without `import_paths` copies the entire directory. The copy belongs to the project and creates no iteration. `current` stays null. `Project.initial_artifact` is the absolute path to an independent editable export of that copy, or null for an empty start. Editing or deleting the export or the original leaves the recorded copy unchanged. No compatibility bridge reads the old manifest.
4. **Status.** `clo status` returns the `Project` shape: project name, plugin, absolute `initial_artifact` export, a `watch` path, the default branch, `running` and the branch list with `from` and `current`. `watch` exists from `start`, and nothing writes to it yet. `running` is null. A branch's `actions` lists only operations that are implemented, so a project in this state advertises none. Any command outside a project returns `NOT_A_PROJECT`.
5. **Store writer.** The store provides the operations later features need to record work: accept an iteration with a stable sequential ID and its predecessor, record its checked candidate as an independent copy of the whole artifact, retain an edit that never passed Check, move `current`, and update a card's recorded results. It does not decide when a running iteration qualifies to become current, who may write concurrently, or when a card is accepted. Those belong to Directed change. IDs are opaque to callers, are never reused and keep their order.
6. **History and show.** `clo history` lists a branch's cards newest first, paged, with `next_page`. `clo show <id>` returns one iteration with its recorded facts, request, basis, `previous`, runs, results and errors as stored. `started_at` and `ended_at` come from the records, with `ended_at` null while the card is open. An unknown branch or item is `NOT_FOUND`. Exploration records and their history arrive with the exploration feature, so an exploration ID is `NOT_FOUND` here. The edit's `diff` is absent until the first feature that produces an edit needing one.
7. **Editable export.** Any recorded artifact, the initial one or an iteration's, can be exported to a separate editable location. Opening or editing it leaves recorded work and `current` unchanged. Writable links into the record are not used.
8. **Relocation and offline inspection.** Project-owned locations are stored relative to the project folder and resolved to absolute paths against its present location on every read. After the folder is moved or copied elsewhere, `status`, `history` and `show` return paths that exist at the new location. External references stay as supplied. A project remains inspectable when its plugin is not installed and its execution environment is unavailable. Records hold what inspection needs, and no credential enters them.
9. **Retired commands.** `optimize`, `evaluate` and `integrate` are removed when they cease to work, together with the Git, worktree and experiment-commit infrastructure and tests that served only them. Reusable, domain-independent code stays where it still has a purpose, and Git history keeps the rest. `scaffold`, `scaffold-check` and `init` stay while they are independent of the removed machinery, and go earlier if keeping them requires it. The resulting gap, that nothing optimizes until Directed change, is accepted.

## Acceptance

- Named tests write cards through the store writer and read them back through the CLI. They cover the first card, a second card whose predecessor skips a card that produced no output, a card whose edit failed Check, and a card still open with `ended_at` null.
- With a minimal test plugin, `start` produces each of the three initial-artifact cases (file, directory with `import_paths`, whole directory) and an empty start. Each leaves `current` null and the export independent of the copy and the original.
- Moving the project folder leaves `status`, `history` and `show` correct, with every project-owned path absolute and existing at the new location.
- With the plugin uninstalled, `status`, `history` and `show` still answer and artifact export still works.
- A non-empty destination, an unknown plugin and a command outside a project give the documented errors.
- No command reads a Git repository for project state. `optimize`, `evaluate` and `integrate` and their Git machinery are gone, with no code, test or document referring to them.
- `docs/architecture.md` documents the folder layout and the gap table row for G2, N3 and O15 reflects the result.

## Out of scope

- Execution lifecycle: when an iteration is accepted, becomes current, or runs, writer locking, stop handling and progress notifications (Directed change).
- Diff generation, `schema` forms, branching, additional runs, explorations, apply, discard and integration.
- Any command that creates a card for demonstration.
- The execution, guidance, check and observation parts of plugin discovery. Only the installed-plugin listing and the artifact description part of `describe()` belong here.
- A bridge between the retiring manifest and the new description.
