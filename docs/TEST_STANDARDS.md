# Test standards

These standards govern what to test, at which boundary, and how much evidence a change needs. The repository primer's validation policy selects the checks that run. `uv run pytest -m smoke` makes real LLM calls and needs the engineer's explicit authorization each time because it has cost and external dependencies. Report which checks ran and which evidence was unavailable.

## What a test must protect

Judge a new or retained test by the invariant it protects, the consequence of failure, the credible regression and the protection already present. Unique coverage alone does not earn a test its lifetime cost. Later contributors copy the nearest test, so a weak oracle or needless mock spreads. A test that pins behavior no requirement intends becomes an unintended specification and a bad example. When in doubt, prefer missing coverage to an extra test.

State expected results independently of the implementation. A round trip can hide symmetrical mistakes, and a test of a Pydantic-derived relation only proves the library derived it. Assert observable outcomes: terminal types, commit trailers, exit codes, `CLIError` output, written files. Keep values central to the claim visible at the assertion.

When a test and the code disagree, diagnose across code, expectation and environment. Do not skip, quarantine or loosen a failing test. When an expectation was wrong, say why and how the requirement stays protected. A worker who disputes a designer's behavioral expectation preserves the failing test and takes the plugin's disputed-expectation route instead of editing it. Workers may add regression coverage and repair fixtures within their scope.

## Boundary and substitution

Tests cross the same seam callers do. Drive the loop through `optimize` or the CLI for iteration claims. Substitute only at an established seam. For `clo run` that seam is `DomainPlugin`: drive the CLI in process against the fake plugin of `tests/plugin_support.py` (`RecordingPlugin`, `make_project`).

Tests never make LLM calls. Script the model of the optimize loop with `tests/scripted_run.py`, which answers the real Claude CLI over a loopback stub gateway. Do not mock internal functions or assert on private state.

Use fixtures for deliberate scenario data and manifest/policy construction. `examples/invoice-extractor/` is the real adapter for end-to-end tests of the baseline optimize loop. It implements no `DomainPlugin`, so `clo run` tests use the fake plugin, and the reference plugin replaces the example when the baseline loop goes. Use a real git repository in a temporary directory for history, commit-trailer and worktree behavior. Do not mock git for those claims.

Test pure policy through the cheapest interface that establishes the claim. Reserve the full workflow for claims about routing, message passing and persistence.

## Failure paths

This product defines its failure behavior, so those paths are specified and are tested: conversation halt, malformed-reply abandon, Check burnout in the conversation, repair-cap exhaustion, abandoned-marker round trips and exit code 2. Test each documented category once at its owning boundary. Do not build speculative edge-case matrices for failures the system is not designed to handle.

## Mechanical invariants

`tests/test_layer_boundaries.py` enforces package layering. Treat it as a check that happens to run under pytest. Do not edit its rules without an approved architecture decision.

## Incremental protection

When deepening or merging modules, reconsider the old tests at the new interface. Delete tests whose only purpose was reaching past the new interface, and keep assertions that establish a distinct guarantee. For disputed protection, name a plausible broken implementation and trace whether the assertions would still fail.

Mark any test that needs real model calls `@pytest.mark.smoke`. Smoke tests are never part of CI.
