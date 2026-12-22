# PoC workflow

This primer owns repository-specific choices. Setup resolves values from repository evidence and the engineer's selections. Add a standing choice only when it is established and later assignments need it. Point to the script, target or CI job that owns validation. Keep flags, settings and fixture behavior with their executable owners. Raise proposed policy changes with the engineer. Fix tooling defects at their source and give temporary exceptions a removal condition.

| Choice | Value |
| --- | --- |
| GitHub repository (`host/owner/repo`) | `github.com/Rakurai/optimus` (public). The `bmw` remote (`bmw.ghe.com/TechOfficeUSA/BMW.TOUS.Agent.Optimizer`) is not part of this workflow. |
| Default branch for feature integration | `main` |
| Issue relationships | Native sub-issues and blocking relationships on github.com. Not yet exercised: verify on the first published issue and fall back to body links if the API refuses. |
| Feature branch convention | `feature/<slug>/main` |
| Slice branch convention | `feature/<slug>/slice-<issue-number>` |
| Feature planning directory | `plans/<feature>/` |
| Project roadmap surface | Repository HTML. |
| Project roadmap editable source and published view | `plans/roadmap.html`, assets in `plans/roadmap-assets/`. No separate published view. |
| Feature stories | Repository Markdown: `docs/stories/<slug>/story.md`. |
| Feature slice plan surface | Repository Markdown for new features: `plans/<feature>/plan.md`. A feature that already has `plans/<feature>/plan.html` keeps it. |
| Feature plan retention | At feature completion, retain `plan.md` (or `plan.html` with its relative assets) beside the story in `docs/stories/<slug>/`, check its links from there, then remove the planning directory. A story and plan that the PRD or a later decision supersedes are removed, and Git history keeps them. |
| Slice merge policy | Under a feature delivery request, a slice PR that has its independent review merges into its feature branch automatically (engineer, 2026-12-19). An explicit request to stop at slice PRs still holds, and without a delivery request the implementor stops at the ready slice PR for the lead. |
| Feature PR merge | Delegated to the project planner (engineer, 2026-12-16). The planner merges a feature PR into `main` when the PR records a clean independent whole-feature review of its current base and head, green CI and the results of the named tests on that head, and no open spec deviations. It routes to the engineer any PR that changes `docs/PRD.md`, a cross-repository contract (including the plugin contract), this primer, an override or the planner's authority. |
| Planning PR merge | Delegated to the project planner (engineer, 2026-12-16). Planning edits never go straight to `main`. The planner opens and merges PRs for agreed planning edits and routine reconciliation of already-approved facts. Authority follows the substance of the diff, not its paths: an edit that changes merge authority or a story's acceptance still needs the engineer. |
| Sprint documents parent | None. Sprint planning and review need Jira and Confluence and are unavailable in this project. |
| Sprint retrospective parent | None. |
| Confluence project root | None. This project does not use Confluence. |
| Jira project | None. The project runs without Jira. |
| Jira parent / issue-selection convention | Not applicable with repository Markdown stories. |
| Pause label | `poc:paused` |
| Validation command sources | `Makefile`: `make check-fast` runs ruff check and mypy. `make setup` installs and enables the `.githooks/pre-commit` hook, which runs it on every commit, and CI (`.github/workflows/ci.yml`) runs it on every PR. CI is advisory, so merge only on a green result read through the API. Tests run by name with `uv run pytest <path>::<test>`. e2e, smoke and live runs are manual. `ruff format` is not used in this repository. |
| Validation policy | Selected (engineer, 2026-12-19). A task runs `make check-fast` and only the tests its assignment names. Only the engineer can ask for a full test run; an assignment cannot. CI does not run tests. A reviewer reads the code and the existing results, and runs a single test only to confirm a suspected defect. After a failure, rerun only what failed. Documentation-only changes run no tests. |
| Validation environment/cost boundaries | Named tests make no LLM calls. `uv run pytest -m smoke` makes real LLM calls and needs the engineer's explicit authorization for each run. |

These branch defaults apply to new features; active work retains its actual branch names. Slice issues identify their actual feature and slice branches and planning directory. Native issue relationships are preferred; body links use the plugin's issue contract. A generic ready label is not proof of an approved breakdown or available dependency.

Credentials remain in existing credential stores and machine paths in personal settings. Personal preferences cannot override shared policy. `AGENTS.md` owns document responsibilities.
