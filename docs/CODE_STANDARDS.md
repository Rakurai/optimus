# Coding standards

These standards govern engineering decisions in `clo`: module shape, contracts, failures, the experimenter conversation and near-code prose. They do not decide product behavior or architecture. `make check` (ruff, mypy, pytest; `check-fast` and `check-full` split it) is the validation command; this document covers what it cannot check.

## Module shape and seams

Prefer one deep module to several shallow ones. Apply the deletion test: if removing a module would only make its complexity vanish, it was a pass-through; if the complexity would reappear in every caller, it earns its place. Merge modules that always change and are tested together. Extract a helper only when it hides something a caller could not write in a few lines.

Introduce a seam where behavior varies today or a boundary carries a guarantee. Keep adapter behavior behind `PlatformAdapter`, observation behind `IterationObserver` and SDK calls inside the conversation. Commands in `cli/` parse, delegate to `core/` or an adapter and print the declared output. They hold no business logic.

Declare dependencies in constructors or function parameters and wire them at the composition boundary (`run_loop`, `registry.load_adapter`). Do not instantiate adapters inside business logic, swap module globals, or select behavior through dynamic imports. Resolve adapters through `registry.load_adapter`, never by constructing `CLISubprocessAdapter` directly.

Package layering is enforced by `tests/test_layer_boundaries.py`, which also rejects imports of the retired agent-framework, Azure and OpenAI client stack. A layer violation is fixed by moving the code, never by relaxing the test.

Remove a superseded path in the same change unless a real consumer needs it. Do not leave migration shims, compatibility aliases, or comments that describe what code used to do. Version control holds history. Before adding a helper, type or constant, look for the existing one that owns the meaning.

## Contracts, types and validation

Every value that crosses a seam is a typed Pydantic v2 model, a `Protocol`, or a `Literal`/enum. Use v2 APIs only (`ConfigDict`, `field_validator`, `model_validator(mode="after")`, `model_validate`, `model_dump`); a v1 call is a defect. Import from the `pydantic` root.

Declare each schema once and derive dependent representations. Give each closed vocabulary one declaration (`Literal` or enum) that consumers import. `outcome: Literal["success", "revise", "abandoned"]` is the model. Use discriminated unions for results that take distinct shapes (`IterationTerminal`, `RunResult.halt`, `AbandonedEnvelope`) and handle them exhaustively. Optional fields that encode a hidden state machine become a discriminated state. Do not use sentinel values such as an empty string or `-1` for absence.

Constrain at the seam and trust downstream. Validate foreign input (manifest, policy, plugin output, the conversation's structured reply) where it enters, then do not re-validate behind the seam. `TurnReply` is validated once, in the conversation. Validators normalize and enforce interface invariants. They contain no business rules or I/O. Model values crossing a seam as `frozen=True` and derive changes with `model_copy(update=...)`. Timestamps are timezone-aware (`datetime.now(timezone.utc)` with `default_factory`).

`mypy --strict` with the pydantic plugin is the checker posture. Avoid `Any`. Confine a cast or suppression to the boundary that needs it, such as an SDK option whose declared type is too narrow. Keep it out of signatures product code calls. Where an open callable requires `Any`, add `# noqa: ANN401` with the reason. For intentionally open payloads prefer `dict[str, object]` with a field description over `dict[str, Any]`. Scope a type or lint suppression to the line and justify it. Do not loosen the checker or suppress a module to pass validation.

When changing the SDK pin, recheck result classification, tool permissions and child cleanup against the new version.

## Failures and configuration

Distinguish failure, absence and cancellation in the owning module's vocabulary. Handle an error only where this module owns the response or can add context the caller needs; otherwise let it propagate. Do not swallow an error, log and continue, catch `Exception` without re-raising, or turn a failed read into an empty result.

Preserve the distinction between an abandoned iteration and a run halt. An abandon records a marker and consumes an abandoned slot. A conversation halt records no attempt and consumes no slot. Do not substitute a result or add a retry or recovery path without an approved decision.

Classify SDK failures in `core/conversation.py`. Use the result, assistant error and cancellation state together. A subtype alone cannot distinguish a malformed reply from a halt. Preserve the typed halt for a lost stream or deadline. Treat a tool denial within a turn separately from a Check objection.

For SDK failures, report the stage and exception class. Keep raw SDK exception text, stderr and decode payloads out of public errors and logs, including through exception chaining.

Validate configuration at the entry point that consumes it (manifest and policy load, adapter resolution, `choose_endpoint`). Name the missing or malformed setting without echoing credentials. Keep operational defaults in `Policy` or the manifest.

In JSON mode, reserve stdout for the typed result. Use the shared `CLIError` shape on stderr for errors and keep progress distinct. Use the common refusal path for exit 1. Preserve exit 2 for halts and 130 for interruption. Check the run status even on exit 0.

## Model integration

Prompts are product artifacts. Keep the system prompt and turn templates in `src/clo/prompts/*.md`, loaded through `importlib.resources`. Render typed feedback in `core/release.py` with `str.format_map()`. Derive the structured output schema from `TurnReply`.

Contain `claude_agent_sdk` in `core/conversation.py`. Send only `Released` turns constructed by `core/release.py`. To expose additional feedback, review what may cross that boundary and extend the typed input. Keep `EvaluationResult.details` and raw transcripts out. Choose the endpoint through `choose_endpoint` and give the child its environment through `Endpoint.environment`. Keep credentials out of object representations, errors and records.

Derive tool permissions from the worktree and effective surface through `core/permission_scope.py`. Keep plugin settings, hooks and instructions out of SDK configuration. Keep platform execution behind the adapter contract.

## Async work and resources

Every task has an owner that observes completion, failure and cancellation. Preserve cancellation and interruption through cleanup. Move blocking subprocess waits and file-heavy work off the event loop. Bound each turn by its policy deadline. Release worktrees, child processes and scratch directories on every exit. An audit or cleanup failure must not mask the original failure or cancellation.

## Logging, audit and output

Keep stdout and stderr usable by CLI consumers. Ruff T20 forbids `print` in `src/`. Log operational failures once at the owning boundary. Introducing application logging configuration requires an explicit decision. Record each attempted conversation turn through the audit hook, with identifiers, endpoint name, outcome and duration only. Never commit the audit log. Keep prompts, model answers, plugin content, SDK output and credentials out of logs and errors. Durable experiment content belongs in commit envelopes.

## Comments and layout

Prefer names and types that express behavior. Keep a comment or docstring only where removing it would leave a competent reader with a wrong conclusion the code cannot correct: an invisible ordering guarantee, a framework quirk, a non-obvious invariant. Omit signature inventories, design history, section banners, commented-out code, speculative TODOs and comments narrating an edit. Prompt files and user-facing text are product content, not comments. One cohesive module per file.
