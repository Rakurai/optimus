# ADR-0008: Memory is planner-internal state

## Status

Accepted (supersedes the `write_memory` adapter-hook design from the
initial architecture review Q9; that hook was never implemented)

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

The architecture review (Q2) concluded that `memory_summarizer` is
**transcription** (deterministic projection), not synthesis, and demoted it
from a Role to an adapter hook (`write_memory`). Working through how the
comfy-opt adapter would override that hook surfaced a deeper insight:
**memory is planner-internal state, and giving it any framework-level
lifecycle seam is over-reach.**

### The agent abstraction argument

In every common framing of "agent with memory," memory is a component the
agent owns — the agent reads it before acting; the agent writes it as part
of acting. Memory is not a separate stage in a pipeline.

The optimus chain's primary stateful actor is the planner: it strategizes
over chain history, decides what to try next, and is the only role that
needs cross-iteration recall. The other roles operate on a single
iteration's context. If memory is the planner's recall surface:

- **Reads** of memory are planner work (already true: only the planner
  reads `clo/memory/*`).
- **Writes** of memory are also planner work — specifically, the planner's
  iteration-start step "ingest what just happened" before producing the
  next plan.

### Why not a `write_memory` adapter hook

The intermediate design proposed `write_memory(terminal, ctx, memory_dir)`
on the adapter Protocol, called by the run loop after each terminal. This
formalizes a lifecycle position ("post-terminal") that the framework doesn't
need to own:

1. **The post-terminal position is one valid place; the planner's
   iteration-start is equally valid and more natural** per the agent
   abstraction. The framework picking post-terminal constrains adapters
   that prefer iteration-start.

2. **Outcome-specific dispatch** (success / failure / abandoned) is the
   same dispatch logic the planner already performs when reading history.
   Relocating it into the planner's internal state-update is natural.

3. **Persistence side-effects** don't fit the Role contract (`drive_role`
   returns typed output). A `write_memory` hook is one way to handle the
   side-effect; letting the planner own its own filesystem state as part
   of its tool/runner surface is another — and matches the agent
   abstraction.

4. **Cross-Role memory consumers** is an empty argument: only the planner
   reads memory files.

## Decision

Memory is planner-internal state. The framework has no memory lifecycle
hook, no memory-specific Protocol method, and no opinion on memory format.

### Prior terminal threading

The run loop threads the prior iteration's terminal to the next iteration
via `IterationInput.prior_terminal: IterationTerminal | None`. The
planner's adapter-controlled `RoleRunner` (or a pre-step in the executor)
reads this field and does whatever memory work it needs — deterministic
file writes, LLM synthesis, nothing at all.

```python
prior_terminal = None
for iteration in range(max_iterations):
    terminal = await workflow.run(
        IterationInput(..., prior_terminal=prior_terminal)
    )
    record = build_record(terminal, ...)
    commit(record, ...)
    prior_terminal = terminal
```

### Memory directory convention

`plugin_dir / "clo" / "memory"` is a **convention**, not a framework
contract. Adapters that want persistent memory write there; the framework
neither creates, inspects, nor destroys it. The directory is documented
alongside `output_dir` as a reserved path the adapter may use.

### `memory_summarizer` removal

`memory_summarizer` is removed from `AgentRole`. The
`memory_summarizer_executor` workflow node, `_run_memory_summarizer_agent`,
`_fallback_memory_update`, and `_ensure_abandoned_marker` are deleted.
There is no replacement hook — memory work moves inside the adapter's
planner implementation.

### Default adapter behavior

The framework's default adapter (`CLISubprocessAdapter`, via
`BasePlatformAdapter`) handles memory in its planner's `RoleRunner`:

1. Read `prior_terminal` from input.
2. Deterministically project lessons / failed directions.
3. Write `lessons.md` + `failed_directions.md` into the memory directory.
4. Run the planner LLM call.

`MemoryUpdate` stays in `models/` as an implementation detail of this
default path. External adapters never need to import it.

### Adapter freedom

- **comfy-opt**: deterministic append of pre-distilled fields from
  evaluator envelopes into structured `memory/*.yaml` at planner-start.
  Cross-iteration synthesis happens inside the planner LLM call.
- **Adapters with no memory**: don't read or write state between iterations.
  Nothing in the framework asks them to.
- **Adapters with LLM-mediated memory**: use `classified_run` or their own
  `RoleRunner` inside the planner's pre-step.

### Last-iteration edge case

After the final iteration, there is no planner run, so the last terminal's
memory is never processed. This is correct: memory is a working cache for
future planning, not a permanent record. The commit message is the
permanent record. `clo lessons` can read from commit history for the
complete picture.

## Consequences

- No `write_memory` on the adapter Protocol. One fewer hook to implement,
  override, or no-op.
- The planner's `RoleRunner` is the natural extension point for
  adapter-specific memory behavior.
- `clo lessons` behavior is unchanged for `CLISubprocessAdapter`-based
  plugins (reads same files from same path). Adapters with different
  formats ship their own `clo lessons` integration.
- The framework deliberately does **not** ship a `drive_transform` helper,
  a memory-summarizer Role slot, or a `write_memory` hook (ADR-0011).
- The pattern is consistent: when a "stage" turns out to be a Role's
  internal step, name it that way and let the Role own it. Memory is the
  planner's internal step — the same move as folding validation into the
  proposer's retry loop (ADR-0005) and deleting `IterationOutput`
  (ADR-0010).
