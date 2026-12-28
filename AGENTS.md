# Project guidance

`clo` (Closed-Loop Plugin Optimizer) is a domain-independent CLI that improves executable artifacts. It makes one directed change, or runs a bounded optimization toward a goal, on a named branch of a project's repository. Git commits are the only state store. `docs/PRD.md` describes the intended product. The code does not implement all of it yet, and `docs/architecture.md` says what it does today.

Read `docs/agents/workflow.md` for repository choices and validation sources. Read `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` for design, implementation, and review; read `docs/DOC_STANDARDS.md` before prose edits. Use these committed documents as the project's operative standards.

## Commands

```bash
make setup                                   # install (editable) and enable the pre-commit hook
make check-fast                              # lint + typecheck (pre-commit hook, every PR)
uv run pytest tests/test_x.py::test_y        # a named test; never the full suite
uv run clo --help                            # CLI entry point
```

Python 3.12+, Ruff lint with line length 100 (no `ruff format`), `mypy --strict`. Use `uv run`; do not use `pip`.

## Document owners

- `docs/PRD.md` owns intended product behavior: users, scope, terminology, operations, contracts and acceptance. A cleanup or simplification may not remove behavior it marks Essential.
- `docs/plugin-contract.md` owns what a domain plugin supplies and exchanges with Optimus. Role limits and failure semantics stay with the PRD. It keeps the plugin side of the exchange.
- `docs/caller-contract.md` owns the meaning of what a caller sends and reads.
- `src/clo/models/caller.py` and `src/clo/models/plugin.py` own contract shapes. Generate schemas from these types. `docs/fixtures/` illustrates one run across both interfaces.
- `docs/architecture.md` owns the actual implementation's structure and constraints: layers, the SDK conversation, permissions, bounds, commit mechanics and known gaps against the PRD. It does not define intended behavior. `docs/sdk-permissions.md` records observed tool permissions and visibility in the SDK builds studied.
- `docs/adapter-interface.md` describes the adapter API as implemented until the plugin contract replaces it.
- `docs/adr/` records consequential decisions and their reasons. Operative rules live in their owning documents; superseded decisions are history in Git.
- `docs/stories/<slug>/story.md` owns an active feature's outcome, behavior and acceptance criteria. This project keeps stories in the repository.
- `plans/roadmap.html` owns project outcomes, the feature sequence, and cross-feature route decisions. The file was replaced on 2026-12-21 by a route planned against the PRD.
- `plans/<feature>/spec.md` owns the feature's approved implementation requirements and changes to established behavior.
- `plans/<feature>/plan.md` (or `plan.html` for a feature that already has one) owns the feature's route through slices and spikes. Tentative later work is planning context.
- `plans/<feature>/notes.md` and `spike-results/` hold unresolved reasoning and supporting evidence.
- `docs/FUTURE.md` lists deferred capabilities and is input to roadmap planning, not an approved commitment.
- `docs/discussions/` holds the vision for the scientific workflow above Optimus. It is not canonical and approves nothing. Optimus neither implements it nor reserves interfaces for it.

The slice issue selects an increment and its acceptance criteria against the feature specification and applicable repository docs. Read those owners before design or implementation. Setup placeholders identify missing decisions, not approved requirements.

## Documentation and execution

Put temporary documents in the checkout's gitignored `.scratch/<scope>/<purpose>/`. Use the feature, issue, PR or sprint as the scope and name files for their contents. Reserve a meaningfully named purpose directory exclusively (`mkdir` without `-p`); add a random suffix when it already exists or concurrent writers are expected.

The session that settles a durable decision updates its owner. Approved intent may lead code on development branches; actual implementation and verification establish progress. Completed work merged into the default branch supports its documentation claims.

Feature completion preserves only still-relevant durable meaning in the PRD, architecture or plugin contract, retains the plan (`plan.md` or `plan.html`) beside the story in `docs/stories/<slug>/`, and removes that feature's spent planning directory. Slice completion retains it. When the PRD or a later decision supersedes a story or its plan, remove both after transferring what still matters. Keep one home per fact and use Git history for obsolete material.

Outcomes and tests provide evidence, not authority to redefine requirements. The repository primer records branch, tracker and validation choices. The implementor supplies workers with their assignment and applicable workflow guidance.

## Standards and authorization

When a capability change alters which coding or testing conventions apply, use `poc:standards-compilation` to reassess the affected guidance. If the skill is unavailable, return the evidence and affected standards to the engineer. Editing the standards requires engineer authorization for that correction.

Ordinary bounded maintenance may proceed under project standards and existing authorization. For active slice work, publish only what your assignment authorizes:

- The project planner publishes agreed planning edits through a PR into `main`, never by pushing to `main`, and merges it under the primer's planning PR delegation.
- A designer publishes the in-scope task breakdown.
- An implementor pushes the slice branch and opens the slice PR into the feature branch.
- A worker pushes its task branch only when the assignment says so.

A slice PR merges into its feature branch under the lead's authorization or the primer's slice merge policy. A feature PR merges into `main` under the lead's authorization or the primer's feature PR delegation to the project planner.

## Sibling repositories

optimus publishes the plugin and caller contracts its consumers build on. Do not edit a consumer's checkout. A contract gap a consumer reports arrives as an issue filed by the cross-repository coordinator.
