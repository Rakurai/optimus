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
| Feature slice plan surface | Repository Markdown for new features: `plans/<feature>/plan.md`. A feature that already has `plans/<feature>/plan.html` keeps it. |
| Feature plan retention | At feature completion, retain `plan.md` (or `plan.html` with its relative assets) beside the story in `docs/stories/<slug>/`, check its links from there, then remove the planning directory. |
| Slice merge policy | Stop at each ready slice PR for the lead. A feature delivery request may relax this for that feature. Removal condition: once the SDK-native loop's adapter contract is published, switch to automatic merge under a feature delivery request, as in the consumer repositories. |
| Feature PR merge | Delegated to the project planner (engineer, 2026-12-16). The planner merges a feature PR into `main` when the PR records a clean independent whole-feature review of its current base and head, a green full validation result on that head, and no open spec deviations. It routes to the engineer any PR that changes `docs/intent.md`, a cross-repository contract (including the adapter contract), this primer, an override or the planner's authority. |
| Planning PR merge | Delegated to the project planner (engineer, 2026-12-16). Planning edits never go straight to `main`. The planner opens and merges PRs for agreed planning edits and routine reconciliation of already-approved facts. Authority follows the substance of the diff, not its paths: an edit that changes merge authority or a story's acceptance still needs the engineer. |
| Sprint documents parent | None. Sprint planning and review need Jira and Confluence and are unavailable in this project. |
| Sprint retrospective parent | None. |
| Confluence project root | None. This project does not use Confluence. |
| Jira project | None. The project runs without Jira. |
| Jira parent / issue-selection convention | Not applicable with repository Markdown stories. |
| Pause label | `poc:paused` |
| Validation command sources | `Makefile`: `make check-fast` runs ruff check and mypy, `make check-full` runs the offline pytest suite, and `make check` runs both. `make setup` installs and enables the `.githooks/pre-commit` hook, which runs `make check-fast` on every commit. CI (`.github/workflows/ci.yml`) runs `check-fast` on every PR and adds `check-full` on PRs into `main`, which is the feature-PR full run. The GitHub plan cannot require checks on this private repository, so CI is advisory; merge only on a green result read through the API. e2e, smoke and live runs are manual. `ruff format` is not used in this repository. |
| Validation policy | Selected (engineer, 2026-12-16). A task runs lint, types and the tests that could have broken: its own tests and the direct test importers of the modules it changed (`uv run ruff analyze graph --direction dependents`; a spec may also list the test files it can affect). An integrated slice runs lint, types and the union of its tasks' affected tests, widened for interactions between tasks. A change to a hub module (`policy`, `agents`, `abandon_envelope`, `experiment`) widens to the full suite. The feature PR runs the full offline suite on its head. At each boundary, rerun what could have broken since the last applicable result and reuse evidence otherwise. There are no fixed retry counts, and reviewers may rerun any check an investigation needs. |
| Validation environment/cost boundaries | `make check` and `uv run pytest` make no LLM calls and may run freely. `uv run pytest -m smoke` makes real LLM calls and needs the engineer's explicit authorization for each run. |

These branch defaults apply to new features; active work retains its actual branch names. Slice issues identify their actual feature and slice branches and planning directory. Native issue relationships are preferred; body links use the plugin's issue contract. A generic ready label is not proof of an approved breakdown or available dependency.

Credentials remain in existing credential stores and machine paths in personal settings. Personal preferences cannot override shared policy. `AGENTS.md` owns document responsibilities.
