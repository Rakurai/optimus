# Specification: remove obsolete trust machinery

- **Story:** `docs/stories/strip-trust/story.md` (repository story; approved by the engineer 2026-12-28 in the planning session).
- **Roadmap entry:** `plans/roadmap.html#s-strip`.
- **Feature branch:** `feature/strip-trust/main`, worktree `.claude/worktrees/feature-strip-trust`, created by the workflow from `main` at `c0a6aad`.
- **Slice plan:** `plans/strip-trust/plan.md`, retained at `docs/stories/strip-trust/` on completion.
- **Coordinator source:** the `OPT-1` to `OPT-8` and `OPT-30` items in the coordinator's approval list.

## Scope and decisions (engineer, 2026-12-28)

| Item | Decision |
| --- | --- |
| OPT-6, OPT-30 | Remove `CLO_SCHEMA_VERSION`, the `CLO-Schema` trailer writers (`git_ops.py`), the reader (`experiment_history.py`) and the `schema_version` field (`models/experiment.py`) together. |
| OPT-1 | Pass exception messages and stderr through, bounded. Mask the known optimizer credential value before truncation. No pattern library. Covers `platform_call`, the evaluator subprocess failure, `_sdk_failure`, the log lines and the runner-failure text. |
| OPT-2 | Replace `release.py`'s `release()`/`Released` seam with a plain function rendering the turn. Persist evaluator feedback in the committed record using the simplest form the existing record format allows. Keep the `DIFF_LIMIT` and `FEEDBACK_LIMIT` prompt bounds independent of record size. |
| OPT-7 | Lift the 2000-character request cut. The abandoned marker records the request and the actual cause. Abandoned directed changes still leave no card. |
| OPT-4 | Remove the prohibition on audit content, with its test assertion and documentation. Keep current audit behavior. Collect nothing new. Folded into slice 3. |
| OPT-3 | One `required` list of names, checked once for presence. Remove `optional`, evaluator and scaffold lists, `standalone_run_id` and the recipient split. Keep name-syntax validation. Drop the optimizer-credential-name refusal. Keep the endpoint's provider-switch clearing. |
| OPT-5 | Remove read, glob and search scoping and the read symlink denies. Keep symlink denies for edits that resolve outside the editable surface. Proportionate implementation. |
| OPT-8 | Each leak assertion is deleted in the slice that removes its mechanism. The credential-in-child guard (`tests/test_platform_experiment.py`) stays. |

## Constraints

- Use the repository standards (`docs/CODE_STANDARDS.md`, `docs/TEST_STANDARDS.md`, `docs/DOC_STANDARDS.md`). `docs/CODE_STANDARDS.md` already requires the actual error message to reach whoever can act on it.
- PRD behavior marked Essential stays, including O7, F1, G1, N1 and N3. Removal conflicts with none, and the architecture statements that deny a fuller record change with the code.
- No compatibility machinery or older-format reading. No new abstraction in place of removed machinery.
- Do not edit the sibling `comfy-opt` checkout. The required-names slice reports its interface break to the coordinator.
- Documents describing a removed mechanism change in the slice that removes it, deleting stale claims rather than replacing field inventories.

## Acceptance

As in the story. Each slice's issue names its own criteria and tests.

## Open items

- The coordinator needs the `comfy-opt` interface break (`SecretsConfig` is narrowed to `required`, not removed; `DeclaredNames` and `standalone_run_id` are removed) before the required-names slice merges. Routed to the coordinator as a project-level handoff.
