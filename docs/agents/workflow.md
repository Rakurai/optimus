# PoC workflow

This primer owns repository-specific choices. Setup resolves values from repository evidence and the engineer's selections. Add a standing choice only when it is established and later assignments need it. Point to the script, target or CI job that owns validation. Keep flags, settings and fixture behavior with their executable owners. Raise proposed policy changes with the engineer. Fix tooling defects at their source and give temporary exceptions a removal condition.

| Choice | Value |
| --- | --- |
| GitHub repository (`host/owner/repo`) | `github.com/Rakurai/optimus` (private). The `bmw` remote (`bmw.ghe.com/TechOfficeUSA/BMW.TOUS.Agent.Optimizer`) is not part of this workflow. |
| Default branch for feature integration | `main` |
| Issue relationships | Native sub-issues and blocking relationships on github.com. Not yet exercised: verify on the first published issue and fall back to body links if the API refuses. |
| Feature branch convention | `feature/<slug>/main` |
| Slice branch convention | `feature/<slug>/slice-<issue-number>` |
| Feature planning directory | `plans/<feature>/` |
| Project roadmap surface | Repository HTML. |
| Project roadmap editable source and published view | `plans/roadmap.html`, assets in `plans/roadmap-assets/`. No separate published view. |
| Feature stories | Repository Markdown: `docs/stories/<slug>/story.md`. |
| Feature slice plan surface | Repository HTML: `plans/<feature>/plan.html`, assets in `plans/<feature>/roadmap-assets/`. |
| Feature plan retention | At feature completion, archive `plan.html` and its relative assets beside the story in `docs/stories/<slug>/`, verify the archive, then remove the planning directory. |
| Slice merge policy | Stop at each ready slice PR for the lead. A feature delivery request may relax this for that feature. |
| Sprint documents parent | None. Sprint planning and review need Jira and Confluence and are unavailable in this project. |
| Sprint retrospective parent | None. |
| Confluence project root | None. This project does not use Confluence. |
| Jira project | None. The project runs without Jira. |
| Jira parent / issue-selection convention | Not applicable with repository Markdown stories. |
| Pause label | `poc:paused` (not yet created on the repository). |
| Validation command sources | `Makefile`: `make check` runs ruff check, mypy and pytest. CI runs from `.github/workflows/` and matches it. No formatter check runs: the engineer's agent setup forbids running `ruff format`, so layout is left as written. |
| Validation environment/cost boundaries | `make check` and `uv run pytest` make no LLM calls and may run freely. `uv run pytest -m smoke` makes real LLM calls and needs the engineer's explicit authorization for each run. |

These branch defaults apply to new features; active work retains its actual branch names. Slice issues identify their actual feature and slice branches and planning directory. Native issue relationships are preferred; body links use the plugin's issue contract. A generic ready label is not proof of an approved breakdown or available dependency.

Credentials remain in existing credential stores and machine paths in personal settings. Personal preferences cannot override shared policy. `AGENTS.md` owns document responsibilities.
