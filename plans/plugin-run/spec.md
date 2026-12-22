# Specification: plugin interface and `clo run`

- **Story:** [docs/stories/plugin-run/story.md](../../docs/stories/plugin-run/story.md), distilled from `plans/roadmap.html` ("Plugin interface and clo run") and PRD O4, M1, M2, C4, G2, G3 and F1. Taken 2026-12-22 from the project planning session. No Jira story exists.
- **Feature branch:** `feature/plugin-run/main`, base `6c0f883` on `main`. Worktree: `.claude/worktrees/feature-plugin-run`, created by this workflow.
- **Plan:** `plans/plugin-run/plan.md`, retained at completion in `docs/stories/plugin-run/`.
- **Authority:** the story's behavior and acceptance criteria, the plugin and caller contracts and their fixtures, and the PRD. Outcomes decided with the engineer on 2026-12-22:
  - `clo evaluate` and its adapter path are removed in this feature.
  - Contract gaps the merged types exposed (PR #274) are amended in the contract and fixtures here, with consumer review.

## Constraints

- Layer rules in `docs/architecture.md` and `tests/test_layer_boundaries.py` hold. Update them when the layers change.
- Tests name a fake plugin and make no LLM call. Only the engineer authorizes a full test run or a smoke run.
- No hand-written JSON Schema, no version fields, no compatibility shims for the old adapter.
- A contract amendment is shape and spelling only. Behavior stays in the PRD.
- An implementation that finds the contract wrong amends it and requests consumer review. A needed PRD change goes to the engineer.

## Done when

The story's acceptance criteria hold on the feature branch, whole-feature review is clean, and the feature PR into `main` is open.
