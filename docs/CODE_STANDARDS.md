# Coding standards

These standards govern engineering decisions in `clo`: module shape, contracts, failures, model calls and near-code prose. They do not decide product behavior or architecture. `make check` (ruff, mypy, pytest; `check-fast` and `check-full` split it) is the validation command; this document covers what it cannot check.

## Module shape and seams

Prefer one deep module to several shallow ones. Apply the deletion test: if removing a module would only make its complexity vanish, it was a pass-through; if the complexity would reappear in every caller, it earns its place. Merge modules that always change and are tested together. Extract a helper only when it hides something a caller could not write in a few lines.

Introduce a seam where behavior varies today or a boundary carries a guarantee. The existing seams are `RoleRunner`, `PlatformAdapter`, `IterationObserver` and the executor message types. A seam with one implementation and no foreseeable second one is premature. Commands in `cli/` stay thin: parse, delegate to `core/` or an adapter, print the declared output. They hold no business logic.

Declare dependencies in constructors or function parameters and wire them at the composition boundary (`run_loop`, `registry.load_adapter`). Do not instantiate adapters inside business logic, swap module globals, or select behavior through dynamic imports. Resolve adapters through `registry.load_adapter`, never by constructing `CLISubprocessAdapter` directly.

Package layering is enforced by `tests/test_layer_boundaries.py`. A layer violation is fixed by moving the code, never by relaxing the test.

Remove a superseded path in the same change unless a real consumer needs it. Do not leave migration shims, compatibility aliases, or comments that describe what code used to do. Version control holds history. Before adding a helper, type or constant, look for the existing one that owns the meaning.

## Contracts, types and validation

Every value that crosses a seam is a typed Pydantic v2 model, a `Protocol`, or a `Literal`/enum. Use v2 APIs only (`ConfigDict`, `field_validator`, `model_validator(mode="after")`, `model_validate`, `model_dump`); a v1 call is a defect. Import from the `pydantic` root.

Declare each schema once and derive dependent representations. Give each closed vocabulary one declaration (`Literal` or enum) that consumers import. `outcome: Literal["success", "revise", "abandoned"]` is the model. Use discriminated unions for results that take distinct shapes (`IterationTerminal`, `RunResult.halt`, `AbandonedEnvelope`) and handle them exhaustively. Optional fields that encode a hidden state machine become a discriminated state. Do not use sentinel values such as an empty string or `-1` for absence.

Constrain at the seam and trust downstream. Validate foreign input (manifest, policy, plugin output, model output) where it enters, then do not re-validate behind the seam. Validators normalize and enforce interface invariants. They contain no business rules or I/O. Model values crossing a seam as `frozen=True` and derive changes with `model_copy(update=...)`. Timestamps are timezone-aware (`datetime.now(timezone.utc)` with `default_factory`).

`mypy --strict` with the pydantic plugin is the checker posture. Avoid `Any`. Where an untyped third-party object (`agent_framework`) or an open callable signature forces it, keep it at that boundary, add `# noqa: ANN401` with the reason, and do not let it spread into signatures that product code calls. For intentionally open payloads prefer `dict[str, object]` with a field description over `dict[str, Any]`. Scope a type or lint suppression to the line and justify it. Do not loosen the checker or suppress a module to pass validation.

## Failures and configuration

Distinguish failure, absence and cancellation in the owning module's vocabulary. Handle an error only where this module owns the response or can add context the caller needs; otherwise let it propagate. Do not swallow an error, log and continue, catch `Exception` without re-raising, or turn a failed read into an empty result.

There is no generic fallback. The product defines exactly three degradations: a Role abandons the iteration, a Role halts the chain, or an Enrichment Role substitutes a deterministic projection. Do not add a fourth. A new recovery behavior needs an approved decision first.

Failure classification happens at the LLM boundary. Every `agent.run` site goes through `classified_run`. Transient errors (`TransientCallError`) retry with backoff under `policy.stop_conditions.transient_retry_cap`. Malformed output (`StructuredOutputError`) is re-raised for the Role's retry. The proposer critic's transient failure becomes Feedback prose and does not halt the chain.

Validate configuration at the entry point that consumes it (manifest and policy load, adapter resolution) and name the missing or malformed setting. Keep operational defaults in `Policy` or the manifest, where maintainers change them.

CLI output is bare typed JSON on stdout for exit 0 and a `CLIError` JSON object on stderr for a non-zero exit, with exit code 2 reserved for halts. Build error output through the shared `CLIError` path. Do not construct error shapes at the call site.

## Model integration

Prompts are product artifacts. Keep system prompts in `src/clo/prompts/*.md`, loaded through `importlib.resources`. Render dynamic content from typed inputs through `IterationContextProvider` with `str.format_map()` on the `*_user.md` templates. Derive requested output fields from the Pydantic model that validates the response.

Contain `agent_framework` and OpenAI client types in `role_runner.py`, `llm.py` and `agents/factory.py`. Roles go through `DefaultRoleRunner`. An adapter's internal non-Role LLM call uses `clo.role_runner.typed_call`, not a hand-built client. `create_agent()` is for `proposer_critic` only.

## Async work and resources

Every task has an owner that observes completion, failure and cancellation. Propagate `CancelledError`. Do not block the event loop with subprocess waits or file-heavy work; move them off the loop. Clean up worktrees, subprocesses and temporary files on success, failure and cancellation paths.

## Logging and output

`print` is banned in `src/` by ruff (`T20`); stdout and stderr carry the CLI contract, so a stray print corrupts it. No application logger is configured today. Add one only through an explicit decision, and then log an operation's start, failure and completion once, at the seam that owns it. Keep prompts, model answers and plugin content out of operational logs. Durable experiment content lives in commit envelopes by design.

## Comments and layout

Prefer names and types that express behavior. Keep a comment or docstring only where removing it would leave a competent reader with a wrong conclusion the code cannot correct: an invisible ordering guarantee, a framework quirk, a non-obvious invariant. Omit signature inventories, design history, section banners, commented-out code, speculative TODOs and comments narrating an edit. Prompt files and user-facing text are product content, not comments. One cohesive module per file.
