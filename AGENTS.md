# Project guidance

`clo` (Closed-Loop Plugin Optimizer) is a CLI that autonomously optimizes LLM-based plugins through a closed experiment loop. Git commits are the only state store.

Read `docs/agents/workflow.md` for repository choices and validation sources. Read `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` for design, implementation, and review; read `docs/DOC_STANDARDS.md` before prose edits. Use these committed documents as the project's operative standards.

At assignment start, apply published and local-only entries in `docs/agents/overrides/accepted/` for the role, skills and standards in use. Supervisors consult `docs/agents/overrides/proposed/` for their role before dispatch.

## Commands

```bash
make setup                                   # install (editable) and enable the pre-commit hook
make check-fast                              # lint + typecheck (pre-commit hook, every PR)
make check-full                              # offline tests (PRs into main)
make check                                   # both
uv run pytest                                # tests only (no LLM calls)
uv run pytest -m smoke                       # real LLM calls, not run in CI; needs explicit authorization
uv run ruff check src/ tests/ examples/      # lint only
uv run clo --help                            # CLI entry point
```

Python 3.12+, Ruff lint with line length 100 (no `ruff format`), `mypy --strict`. Use `uv run`; do not use `pip`.

## Document owners

- `docs/intent.md` owns durable product purpose, users, behavior, and boundaries across features.
- `docs/architecture.md` owns approved engineering structure and architectural constraints: the optimization loop, layer boundaries, the Role primitive, halt versus abandon semantics, the CLI output contract, and non-goals.
- `docs/GLOSSARY.md` owns the canonical terms (Role, Check stage, halt, abandon, Role runner, reserved meta-layer terms). Use them exactly in code, comments, ADRs and plans.
- `docs/adr/` records consequential decisions and rationale. Operative rules live in their owning documents; superseded decisions are history.
- `docs/stories/<slug>/story.md` owns a feature's outcome, behavior and acceptance criteria. This project keeps stories in the repository.
- `plans/roadmap.html` owns project outcomes, the feature sequence, and cross-feature route decisions.
- `plans/<feature>/spec.md` owns the feature's approved implementation requirements and changes to established behavior.
- `plans/<feature>/plan.md` (or `plan.html` for a feature that already has one) owns the feature's route through slices and spikes. Tentative later work is planning context.
- `plans/<feature>/notes.md` and `spike-results/` hold unresolved reasoning and supporting evidence.
- `docs/FUTURE.md` lists deferred capabilities and is input to roadmap planning, not an approved commitment.
- `docs/discussions/` holds working material for the planned meta-layer. It is not canonical and approves nothing.

The slice issue selects an increment and its acceptance criteria against the feature specification and applicable repository docs. Read those owners before design or implementation. Setup placeholders identify missing decisions, not approved requirements.

## Project conventions

- `surface_constraints` in `Policy` is `SurfaceConstraints` with `allowed_ids` and `allowed_kinds`.
- Tests use `tests/conftest.py` fixtures for manifest and policy data. End-to-end tests use `examples/invoice-extractor/` as a real plugin. Tests never make LLM calls; they mock at `clo.role_runner.get_openai_client` through the shared fixture.
- The proposer's Check stage runs inline in `patch_proposer_executor`. Do not introduce a peer validator executor or a `validator` agent role. `clo scaffold-check` is the adapter's static plugin-scaffold check and is distinct from the per-iteration Check stage.
- Resolve adapters through `registry.load_adapter`. Never instantiate `CLISubprocessAdapter` directly.
- Package layering is enforced by `tests/test_layer_boundaries.py`.

## Documentation and execution

Put temporary documents in the checkout's gitignored `.scratch/<scope>/<purpose>/`. Use the feature, issue, PR or sprint as the scope and name files for their contents. Reserve a meaningfully named purpose directory exclusively (`mkdir` without `-p`); add a random suffix when it already exists or concurrent writers are expected.

The session that settles a durable decision updates its owner. Approved intent may lead code on development branches; actual implementation and verification establish progress. Completed work merged into the default branch supports its documentation claims.

Feature completion preserves only still-relevant durable meaning, retains the plan (`plan.md` or `plan.html`) beside the story in `docs/stories/<slug>/`, and removes that feature's spent planning directory. Slice completion retains it. Keep one home per fact and use Git history for obsolete material.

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

optimus publishes the adapter contract its consumers build on. Do not edit a consumer's checkout. A contract gap a consumer reports arrives as an issue filed by the cross-repository coordinator.
