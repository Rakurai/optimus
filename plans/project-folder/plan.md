# Slice plan: project folder and iteration history

Story: [docs/stories/project-folder/story.md](../../docs/stories/project-folder/story.md). Spec: [spec.md](spec.md). Feature branch: `feature/project-folder/main`. Only the first slice is firm. Later slices are tentative and do not authorize implementation.

| # | Slice | State | Observable outcome |
| --- | --- | --- | --- |
| 1 | Start an empty project and inspect its status | Merged (#382, PR #389) | `clo start` creates a folder project with a root record, the default branch and a watch path through an installed minimal plugin. `clo status` reports it and `NOT_A_PROJECT` outside one. Both work with the plugin uninstalled afterwards. The Git-backed `start`, `optimize`, `evaluate`, `integrate` and their Git infrastructure are removed because they stop working here. |
| 2 | Start from an initial artifact | Merged (#390, PR #394) | A file, a directory with `import_paths` and a whole directory each become the initial artifact. The independent editable export is reported by `status`. `current` stays null. The project survives a move. |
| 3 | Record and read iterations | Built (#395, PR pending) | Tests write cards through the store writer, including a skipped predecessor, a failed-Check edit and an open card. `clo history` pages them and `clo show` reads one, offline and after a move, with an independent export of any recorded artifact. The architecture layout and gap table are updated. |

Slice 1 may split at design if removal proves large, with removal as its own slice. Feature completion preserves the durable meaning in the PRD and architecture and retains this plan beside the story.
