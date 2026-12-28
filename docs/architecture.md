# Architecture

The Typer CLI reads JSON requests and returns the caller types in `src/clo/models/caller.py`.
Installed plugins register factories through `clo.plugins`. The plugin supplies domain expertise
and role equipment. Optimus owns the SDK conversations and project records.

The project store keeps `project.json`, a watch file, and one record per iteration. Each card
records its actual predecessor independently of branch selection. Snapshots in `artifacts/`
are independent of both working copies and editable exports in `exports/`. Reads restore a
missing export from its snapshot. Project-owned paths are resolved at read time so projects
can move. External inputs keep their original paths.
