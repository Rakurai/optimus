# Slice plan: project folder and iteration history

Story: [story.md](story.md). Feature branch: `feature/project-folder/main`. The implementation specification was retired with the feature. Read it with `git show d41ff9b:plans/project-folder/spec.md`.

All slices merged into the feature branch. Slice 4 is the corrective slice from the whole-feature review. Slice 5 is the bounded corrective round the engineer required on the feature PR.

| # | Slice | State | Observable outcome |
| --- | --- | --- | --- |
| 1 | Start an empty project and inspect its status | Merged (#382, PR #389) | `clo start` creates a folder project with a root record, the default branch and a watch path through an installed minimal plugin. `clo status` reports it and `NOT_A_PROJECT` outside one. Both work with the plugin uninstalled afterwards. The Git-backed `start`, `optimize`, `evaluate`, `integrate`, `history`, `show` and their Git and conversation infrastructure are removed because they stop working here. |
| 2 | Start from an initial artifact | Merged (#390, PR #394) | A file, a directory with `import_paths` and a whole directory each become the initial artifact. The independent editable export is reported by `status`. `current` stays null. The project survives a move. |
| 3 | Record and read iterations | Merged (#395, PR #401) | Tests write cards through the store writer, including a skipped predecessor, a failed-Check edit and an open card. `clo history` pages them and `clo show` reads one, offline and after a move, with an independent export of any recorded artifact. |
| 4 | Correct the whole-feature review findings (corrective) | Merged (#402, PR #406) | Undecodable requests and OS-level start failures are caller errors that leave nothing behind. Concurrent `start` into one folder cannot destroy a finished project. Tampered root-record names are refused. The retired Git and experiment-commit leftovers are gone. |
| 5 | Bounded corrective round from the feature PR review (corrective) | Merged (#408, PR #413) | A failed start removes only what it created. A deleted export is restored on read without replacing an existing one. A regular file named `iterations` is a failed read. Symlinks follow one rule. `check_retry_cap` is gone. Project-local input relocation is recorded as a Directed change limit. |
