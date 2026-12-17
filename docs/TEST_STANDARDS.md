# Test standards

These standards govern what to test, at which boundary, and how much evidence a change needs. `make check` runs everything routine; the primer's validation policy (`docs/agents/workflow.md`) selects which checks a task, a slice and a feature PR need. `uv run pytest -m smoke` selects tests that call a real model endpoint and needs the engineer's explicit authorization each time because it has cost and external dependencies. Report which checks ran and which evidence was unavailable.

## What a test must protect

Judge a new or retained test by the invariant it protects, the consequence of failure, the credible regression and the protection already present. Unique coverage alone does not earn a test its lifetime cost. Later contributors copy the nearest test, so a weak oracle or needless mock spreads.

State expected results independently of the implementation. A round trip can hide symmetrical mistakes, and a test of a Pydantic-derived relation only proves the library derived it. Assert observable outcomes: terminal types, commit trailers, exit codes, `CLIError` output, written files, the information each turn releases. Keep values central to the claim visible at the assertion.

When a test and the code disagree, diagnose across code, expectation and environment. Do not skip, quarantine or loosen a failing test. When an expectation was wrong, say why and how the requirement stays protected. A worker who disputes a designer's behavioral expectation preserves the failing test and takes the plugin's disputed-expectation route instead of editing it. Workers may add regression coverage and repair fixtures within their scope.

## Boundary and substitution

Test through the interface that owns the claim. Exercise the loop through `clo optimize` or `optimize()`. Test endpoint selection, release and audit rules at their own boundaries. Substitute only at an established seam.

Routine tests stay offline. Exercise the SDK and its file tools through `tests/scripted_run.py` with the loopback gateway in `tests/stub_gateway.py`, synthetic credentials and the egress trap. For an SDK failure the gateway cannot produce, substitute the client at the SDK boundary and raise the appropriate SDK error. Do not mock internal functions or assert on private state.

Use fixtures for deliberate scenario data and manifest/policy construction. `examples/invoice-extractor/` is the real plugin for end-to-end tests. Use a real git repository in a temporary directory for history, commit-trailer and worktree behavior. Do not mock git for those claims.

Test pure policy through the cheapest interface that establishes the claim. Reserve a scripted full run for claims about turn order, what the conversation received, the permission rules and what is recorded.

## Failure paths

Test each documented failure category at its owning boundary. Distinguish malformed replies and exhausted Check or repair budgets from conversation halts, observer halts and interruption. Verify the recorded marker or absence of a new attempt, budget effect and CLI outcome where applicable. Check permission denials separately from Check objections. Exercise cleanup and content-free audit on failed and cancelled turns. A connection failure before the first turn creates no turn record. Use independent sentinels to detect disclosure, including evaluation details in feedback. Avoid speculative failure matrices.

## Mechanical invariants

`tests/test_layer_boundaries.py` checks package layering and retired imports. `tests/test_conversation_driver.py` checks the SDK import boundary in production code. `tests/test_release_guard.py` scans for construction of `Released` outside `core/release.py`. Treat these as checks that happen to run under pytest. Do not edit their rules without an approved architecture decision. Add a similar check when a new invariant is enforceable by scanning source.

## Incremental protection

When deepening or merging modules, reconsider the old tests at the new interface. Delete tests whose only purpose was reaching past the new interface, and keep assertions that establish a distinct guarantee. For disputed protection, name a plausible broken implementation and trace whether the assertions would still fail.

Mark any test that needs a real model endpoint `@pytest.mark.smoke`. Smoke tests are never part of CI.
