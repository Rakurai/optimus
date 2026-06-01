# ADR-0008: Memory file format is an adapter concern

## Status

Accepted

## Context

The framework's `memory_summarizer` stage today forces every adapter into the
`MemoryUpdate(lessons: list[Lesson], failed_directions: list[FailedDirection])`
shape. The `Lesson(title, body)` and `FailedDirection(title, body)` types are
written as Markdown files (`lessons.md`, `failed_directions.md`) by the
framework's `write_memory_update()` helper. Adapters that need a different
memory structure — structured supersession metadata, lever-based insights,
compression, or `no_durable_lesson` markers — must encode structured data into
unstructured `title`/`body` strings. This is the same encoding anti-pattern
that motivated typed envelopes for commit messages (ADR-0007).

Three observations make the constraint unnecessary:

1. **The only framework consumer of memory files is `clo lessons`** — a CLI
   command that already dispatches through the adapter. An adapter shipping
   a different memory format also ships a reader that knows how to present it.

2. **The `memory_reader` skill is adapter-supplied.** It's part of the adapter's
   Skill set, not a framework-internal skill. The seams already align for
   format-specific reading.

3. **The `history_explorer` skill on the planner already reads commit messages
   (the structured source of truth for outcomes).** Memory files are a
   supplementary lens; the planner doesn't depend on a specific file format.

Separately, Q2 of the architecture review concluded that the `memory_summarizer`
is **transcription** (deterministic projection), not synthesis. The LLM call
does cosmetic reformatting whose deterministic fallback is equally good. This
means the default can be a non-LLM deterministic writer — but adapters with
synthesis needs (cross-iteration consolidation, supersession) should be free
to bring their own implementation.

## Decision

Memory file format is owned entirely by the adapter. The framework provides
a `write_memory` hook on the `PlatformAdapter` Protocol; the adapter writes
whatever files it wants into the reserved `memory_dir`.

### Hook signature

```python
class PlatformAdapter(Protocol):
    async def write_memory(
        self,
        terminal: IterationTerminal,
        ctx: IterationContext,
        memory_dir: Path,
    ) -> None: ...
```

The run loop passes `plugin_dir / "clo" / "memory"` as `memory_dir`. This
directory is reserved — not auto-destroyed by worktree teardown. The framework
does not inspect, validate, or parse what the adapter writes.

### Default implementation

`BasePlatformAdapter.write_memory` builds a `MemoryUpdate` internally using
the existing deterministic projection helper, then writes `lessons.md` +
`failed_directions.md` into `memory_dir`. This preserves today's behavior for
`CLISubprocessAdapter` and any adapter that subclasses `BasePlatformAdapter`
without overriding.

### `MemoryUpdate` scope

`MemoryUpdate` stays in `models/` (the deterministic projection helper returns
it) but is no longer a Protocol contract. External adapters never need to
import it.

### `memory_summarizer` removal

`memory_summarizer` is removed from `AgentRole`. The `memory_summarizer_executor`
workflow node, `_run_memory_summarizer_agent`, `_fallback_memory_update`, and
`_ensure_abandoned_marker` are deleted. Memory projection moves to the run
loop, between record construction and commit.

## Consequences

- Adapters with confidentiality, consolidation, or structured-memory needs
  override `write_memory` and call `classified_run` or their own `RoleRunner`
  inside. The framework provides retry/error-classification primitives; the
  adapter composes them.
- `clo lessons` behavior is unchanged for `CLISubprocessAdapter`-based plugins
  (reads same files from same path). Adapters with different formats ship
  their own `clo lessons` integration.
- `MemoryUpdate` becomes an implementation detail of `BasePlatformAdapter`.
  Tests that asserted `MemoryUpdate` as an output contract shift to asserting
  file content in `memory_dir`.
- The framework deliberately does **not** ship a `drive_transform` helper or
  a memory-summarizer Role slot. If the adapter wants LLM-mediated memory
  synthesis, it uses `classified_run` (for simple retry + structured output)
  or `RoleRunner` (if it also wants skills + schema retry) inside its
  `write_memory` override.
